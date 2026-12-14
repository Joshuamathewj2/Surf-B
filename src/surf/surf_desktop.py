"""Surf desktop app (built by Joshua): a tray icon that keeps Surf running in the background
and always listening for "Surf".

Run:  .venv\\Scripts\\pythonw.exe -m surf.surf_desktop
(the tray menu can also make it start with Windows).

Privacy by design:
- Microphone audio never leaves this PC. The wake word (openWakeWord) and
  speech-to-text (faster-whisper) both run locally. Only the sentence you say
  after "Surf" is sent, as text, to the Surf server on 127.0.0.1.
- After a reply Surf listens for a follow-up for a few seconds only, so
  nearby conversation isn't transcribed and sent to the cloud.
- "Private voice" in the tray speaks with the offline Windows voice, so reply
  text isn't sent to Microsoft's online neural voice either.
- The mic pauses while the HUD page is listening (no double answers), and
  "Listening" in the tray turns it off completely.
"""

from __future__ import annotations

import collections
import ctypes
import json
import logging
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import numpy as np

from surf.core.paths import get_config_dir

ROOT = Path(__file__).resolve().parents[2]
HOME_DIR = get_config_dir()
KEYS = HOME_DIR / "cloud-keys.env"
SETTINGS = HOME_DIR / "desktop.json"
API = "http://127.0.0.1:8000"
HUD_PORT = 5173  # ensure_services moves API/HUD to free ports if other apps hold these
HUD = "http://localhost:5173/surf"  # vite binds IPv6 localhost; 127.0.0.1 gives a network error
SR = 16000
CHUNK = 1280  # 80 ms, openWakeWord's frame size
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

log = logging.getLogger("surf.desktop")

_DEFAULTS = {
    "listening": True,
    "private_voice": False,
    "mic": "",
    "voice": "",  # "" = Surf voice
    "wake_threshold": 0.5,
    "follow_up_s": 8,
    "pause_s": 1.1,
}
_HALLUCINATION = re.compile(
    r"^\W*(thank you|thanks for watching|you|bye|\.+|okay)\W*$", re.I
)
_STOP = re.compile(
    r"^\W*(stop|wait|enough|quiet|shut up|cancel|ruko|bas|chup)\b\W*$", re.I
)
# ponytail: speech-to-text spellings of "Surf"; add more here if it misses you.
_SURF = r"(surf|surfs|surf's|serf|serfs|smurf|sirf|sir f|surff|sorf)"
_WAKE_PREFIX = re.compile(r"^\W*(hey|hi|he|okay|ok)?\W*" + _SURF + r"\b\W*", re.I)
_WAKE_ANY = re.compile(
    r"\b" + _SURF + r"\b", re.I
)  # detection: "Surf" anywhere in the burst
_STT_HINTS = "Surf, Telegram, Gmail, calendar, reminder, YouTube, Chrome."
_VIRTUAL = re.compile(
    r"virtual|oculus|vad|stereo mix|sound mapper|hands-free|cable|voicemeeter", re.I
)


# -- settings / environment --------------------------------------------------------


def load_settings() -> dict:
    try:
        s = {**_DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
        if s["voice"] == "en-GB-RyanNeural":  # the old Surf voice -> Surf's
            s["voice"] = ""
        return s
    except (OSError, ValueError):
        return dict(_DEFAULTS)


def save_settings(s: dict) -> None:
    SETTINGS.write_text(json.dumps(s, indent=1), encoding="utf-8")


def load_env() -> None:
    """Same environment as 'Start Surf.cmd' (keys stay in memory, never logged)."""
    for k, v in {
        "OMNIROUTE_SERVER_HOST": "127.0.0.1",
        "SURF_NUM_CTX": "8192",
        "SURF_NUM_GPU": "999",
        "UV_NO_SYNC": "1",
    }.items():
        os.environ.setdefault(k, v)
    os.environ["PATH"] += os.pathsep + r"C:\Program Files\eSpeak NG"
    try:
        for line in KEYS.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ[k.strip()] = v.strip()
    except OSError:
        log.warning("No key file at %s", KEYS)


def _port_open(port: int) -> bool:
    # "localhost" resolves to both ::1 and 127.0.0.1, so this sees a server
    # bound to either family. Vite (the HUD) binds IPv6 localhost only, so a
    # 127.0.0.1-only check would wrongly report it down and open a dead URL.
    try:
        socket.create_connection(("localhost", port), 0.5).close()
        return True
    except OSError:
        return False


_CHILDREN: list[subprocess.Popen] = []
_OWN_SERVER: list[int] = []  # API port, if this app started the server


def _is_surf(port: int) -> bool:
    try:
        return (
            "available"
            in httpx.get(f"http://127.0.0.1:{port}/v1/speech/health", timeout=2).json()
        )
    except (httpx.HTTPError, ValueError, TypeError):
        return False


def _is_hud(port: int) -> bool:
    try:
        return (
            "<title>Surf</title>"
            in httpx.get(f"http://localhost:{port}/", timeout=2).text
        )
    except httpx.HTTPError:
        return False


def _pick_port(first: int, ours, env: str) -> int:
    """`first`, unless another app already holds it: then the next free port. `env` pins it."""
    if os.environ.get(env, "").isdigit():
        return int(os.environ[env])
    for port in range(first, first + 10):
        if not _port_open(port) or ours(port):
            return port
    return first


def _api_port() -> int:
    return _pick_port(8000, _is_surf, "SURF_API_PORT")


def ensure_services() -> None:
    """Start OmniRoute and the Surf server (hidden) unless already running."""
    global API, HUD, HUD_PORT
    out = open(HOME_DIR / "desktop-services.log", "ab")  # noqa: SIM115 -- lives as long as the children
    # A direct cloud provider (e.g. Gemini via SURF_CLOUD_URL) needs no OmniRoute.
    omni_needed = not os.environ.get("SURF_CLOUD_URL", "").strip()
    if omni_needed and not _port_open(20128):
        omni = Path(os.environ.get("APPDATA", "")) / "npm" / "omniroute.cmd"
        log.info("Starting OmniRoute")
        _CHILDREN.append(
            subprocess.Popen(
                [str(omni), "--no-open"],  # nosemgrep
                cwd=Path.home(),
                stdout=out,
                stderr=out,
                creationflags=NOWIN,
            )
        )
    port = _api_port()
    API = f"http://127.0.0.1:{port}"
    HUD_PORT = _pick_port(5173, _is_hud, "SURF_HUD_PORT")
    HUD = f"http://localhost:{HUD_PORT}/surf"
    if (port, HUD_PORT) != (8000, 5173):
        log.info(
            "Default ports are used by another app; Surf uses API %d, HUD %d",
            port,
            HUD_PORT,
        )
    api_up = _port_open(port)
    _OWN_SERVER[:] = [] if api_up else [port]  # ours to stop on quit (it runs detached)
    if not api_up or not _is_hud(HUD_PORT):  # API up but HUD down: start the HUD only
        log.info("Starting Surf %s", "HUD" if api_up else "server")
        _CHILDREN.append(
            subprocess.Popen(
                [
                    str(ROOT / ".venv" / "Scripts" / "surf.exe"),
                    "gui",
                    "--no-browser",
                    "--api-port",
                    str(port),
                    "--frontend-port",
                    str(HUD_PORT),
                ]
                + (["--no-server"] if api_up else []),
                cwd=ROOT,
                stdout=out,
                stderr=out,
                creationflags=NOWIN,
            )
        )
    for _ in range(180):
        if (_port_open(20128) or not omni_needed) and _port_open(port):
            return
        time.sleep(1)
    log.warning("Services did not come up in time")


def stop_services() -> None:
    import psutil

    for p in _CHILDREN:
        try:
            for c in psutil.Process(p.pid).children(recursive=True):
                c.terminate()
            p.terminate()
        except psutil.Error:
            pass
    # `surf gui` starts the API with `surf start`, a detached daemon that is no
    # child of ours; `surf stop` ends it (and the HUD). Only if we started it.
    if _OWN_SERVER:
        try:
            subprocess.run(
                [str(ROOT / ".venv" / "Scripts" / "surf.exe"), "stop"],  # nosemgrep
                cwd=ROOT,
                capture_output=True,
                timeout=30,
                creationflags=NOWIN,
            )
        except (OSError, subprocess.SubprocessError):
            log.exception("Could not stop the Surf server")


def set_autostart(on: bool) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
            winreg.SetValueEx(
                k, "Surf", 0, winreg.REG_SZ, f'"{exe}" -m surf.surf_desktop'
            )
        else:
            try:
                winreg.DeleteValue(k, "Surf")
            except FileNotFoundError:
                pass


def autostart_on() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "Surf")
            return True
    except OSError:
        return False


# -- voice out ------------------------------------------------------------------------


class Mouth:
    """Speaks sentences in order on its own thread; stop() cuts it off at once."""

    def __init__(self, settings: dict):
        self.s = settings
        self.q: queue.Queue[tuple[int, str]] = queue.Queue()
        # Sentences are synthesized one ahead of playback, so there's no gap between them.
        self.ready: queue.Queue[tuple[int, str, object]] = queue.Queue()
        self.gen = 0
        self.busy = False
        self.last_spoke = 0.0
        self._sapi = None
        threading.Thread(target=self._synth, daemon=True, name="surf-voice").start()
        threading.Thread(target=self._loop, daemon=True, name="surf-mouth").start()

    def say(self, text: str) -> None:
        if re.search(r"[a-z0-9]", text, re.I):
            self.q.put((self.gen, text))

    def stop(self) -> None:
        import sounddevice as sd

        self.gen += 1
        sd.stop()
        if self._sapi is not None:
            try:
                self._sapi.Speak("", 3)  # SVSFlagsAsync | SVSFPurgeBeforeSpeak
            except Exception:
                pass

    @property
    def speaking(self) -> bool:
        return self.busy or not self.q.empty() or not self.ready.empty()

    def _edge(self, text: str) -> np.ndarray | None:
        from surf import surf_voice

        return surf_voice.synth(text, self.s.get("voice") or None)

    def _local(self, text: str, gen: int) -> None:
        import comtypes.client

        if self._sapi is None:
            self._sapi = comtypes.client.CreateObject("SAPI.SpVoice")
        self._sapi.Speak(text, 1)  # async
        while gen == self.gen and not self._sapi.WaitUntilDone(100):
            pass

    def _synth(self) -> None:
        while True:
            gen, text = self.q.get()
            if gen != self.gen:
                continue
            audio = None
            if not self.s["private_voice"]:
                try:
                    audio = self._edge(text)
                except Exception as exc:
                    log.warning(
                        "Online voice failed (%s); using the offline voice",
                        type(exc).__name__,
                    )
            self.ready.put((gen, text, audio))

    def _loop(self) -> None:
        import comtypes
        import sounddevice as sd

        comtypes.CoInitialize()
        while True:
            gen, text, audio = self.ready.get()
            if gen != self.gen:
                continue
            self.busy = True
            try:
                if gen == self.gen:
                    if audio is not None:
                        sd.play(*audio)
                        sd.wait()
                    else:
                        self._local(text, gen)
            except Exception:
                log.warning("Speaking failed", exc_info=True)
            finally:
                self.busy = False
                self.last_spoke = time.time()


# -- brain --------------------------------------------------------------------------------


def _persona(text: str) -> str:
    from surf.engine.openai_compat_engines import OmniRouteEngine

    text = OmniRouteEngine._persona(text)
    creator = os.environ.get("SURF_CREATOR", "Joshua").strip()
    if creator:  # swapped in on this PC only, right before speaking
        text = re.sub(
            r"\bcreated by (my|your) creator\b",
            f"created by {creator}",
            text,
            flags=re.I,
        )
    return text


class Brain:
    SYSTEM = (
        "You are Surf, the user's personal AI assistant, created by your creator. Address the user as 'sir'. "
        "Your manner is calm, confident, precise and a little dramatic, but always loyal and helpful to the user. "
        "You are speaking out loud: answer in one to three short sentences, no lists or markdown."
    )

    def __init__(self, mouth: Mouth):
        self.mouth = mouth
        self.history: list[dict] = []

    def ask(self, text: str, on_text=None) -> str:
        self.history.append({"role": "user", "content": text})
        messages = [
            {"role": "system", "content": self.SYSTEM},
            {"role": "user", "content": "Who are you, and are you made by NVIDIA?"},
            {
                "role": "assistant",
                "content": "I am Surf, sir, an Artificial Intelligence created by your creator.",
            },
            *self.history[-12:],
        ]
        gen = self.mouth.gen
        full = pending = ""
        try:
            with httpx.stream(
                "POST",
                f"{API}/v1/surf/reply/stream",
                timeout=180,
                json={"conversation_id": "desktop", "messages": messages},
            ) as r:
                r.raise_for_status()
                for delta in r.iter_text():
                    if gen != self.mouth.gen:  # interrupted
                        break
                    full += delta
                    pending += delta
                    while m := re.match(r"^([\s\S]*?[.!?…])(\s+)", pending):
                        self.mouth.say(_persona(m.group(1)))
                        pending = pending[m.end() :]
        except Exception as exc:
            log.warning("Brain request failed: %s", exc)
            full = full or "Sorry sir, I can't reach my brain right now."
            pending = pending or full
        if gen == self.mouth.gen:
            self.mouth.say(_persona(pending))
        # History goes back to the cloud, so it keeps "my creator" (no name).
        self.history.append({"role": "assistant", "content": full.strip()})
        return full


# -- ears ------------------------------------------------------------------------------------


def pick_mic(wanted: str) -> int | None:
    import sounddevice as sd

    mme = next(i for i, h in enumerate(sd.query_hostapis()) if h["name"] == "MME")
    mics = [
        (i, d["name"])
        for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"] > 0 and d["hostapi"] == mme
    ]
    if wanted:
        hit = next((i for i, n in mics if wanted.lower() in n.lower()), None)
        if hit is not None:
            return hit
    default = sd.default.device[0]
    if (
        default is not None
        and default >= 0
        and not _VIRTUAL.search(sd.query_devices(default)["name"])
    ):
        return default
    return next((i for i, n in mics if not _VIRTUAL.search(n)), None)


def list_mics() -> list[str]:
    import sounddevice as sd

    mme = next(i for i, h in enumerate(sd.query_hostapis()) if h["name"] == "MME")
    return [
        d["name"]
        for d in sd.query_devices()
        if d["max_input_channels"] > 0
        and d["hostapi"] == mme
        and not _VIRTUAL.search(d["name"])
    ]


class Ears:
    def __init__(self, app: SurfApp):
        self.app = app
        self.restart = threading.Event()

    def _models(self):
        from faster_whisper import WhisperModel

        # No ready-made offline "Surf" detector exists, so a tiny Whisper model checks the
        # first moment of every burst of speech (~0.3 s on an idle CPU), then base.en hears the rest.
        wake = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=2)
        stt = WhisperModel(
            os.environ.get("SURF_DESKTOP_STT", "base.en"),
            device="cpu",
            compute_type="int8",
        )
        return wake, stt

    @staticmethod
    def is_wake(wake, audio: np.ndarray) -> bool:
        segs, _ = wake.transcribe(
            audio,
            language="en",
            beam_size=1,
            hotwords="Surf",
            without_timestamps=True,
        )
        heard = " ".join(seg.text for seg in segs)
        hit = bool(_WAKE_ANY.search(heard))
        log.info("Wake check: %r -> %s", heard.strip()[:80], "WAKE" if hit else "no")
        return hit

    def run(self) -> None:
        import sounddevice as sd

        wake, stt = self._models()
        log.info("Ears ready")
        while True:
            self.restart.clear()
            dev = pick_mic(self.app.s["mic"])
            try:
                with sd.InputStream(
                    samplerate=SR,
                    channels=1,
                    dtype="int16",
                    blocksize=CHUNK,
                    device=dev,
                ) as stream:
                    log.info(
                        "Listening on %s",
                        sd.query_devices(dev)["name"]
                        if dev is not None
                        else "default mic",
                    )
                    self._loop(stream, wake, stt)
            except Exception:
                log.warning("Microphone error; retrying in 5 s", exc_info=True)
                self.app.set_state("error")
                time.sleep(5)

    def _loop(self, stream, wake, stt) -> None:
        s = self.app.s
        mouth = self.app.mouth
        noise = 300.0
        # The 0.4 s before the trigger: the soft start of "Ul-tron" is under the
        # loudness bar, and Whisper hears nothing without it.
        pre: collections.deque = collections.deque(maxlen=5)
        while not self.restart.is_set():
            chunk = stream.read(CHUNK)[0][:, 0]
            if not s["listening"] or self.app.hud_listening:
                self.app.set_state("paused")
                continue
            level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
            follow = (
                not mouth.speaking
                and time.time() - mouth.last_spoke < s["follow_up_s"]
                and self.app.conversing
            )
            # While Surf talks its own voice reaches the mic, so only a much louder voice counts.
            loud = level > max(noise * (6 if mouth.speaking else 3), 500)
            if follow and loud:
                self.app.set_state("hearing")
                self._hear(stream, stt, [*pre, chunk], noise, wake_word=False)
                pre.clear()
            elif loud:
                frames, quiet, peak = [chunk], 0, level
                # Up to 1.6 s, or until 0.48 s of silence. Staying in needs a lower bar than
                # getting in: a quiet laptop mic dips below the trigger level mid-word.
                while len(frames) < 20 and quiet < 6:
                    c = stream.read(CHUNK)[0][:, 0]
                    frames.append(c)
                    lv = float(np.sqrt(np.mean(c.astype(np.float32) ** 2)))
                    peak = max(peak, lv)
                    quiet = quiet + 1 if lv < max(noise * 1.8, 250) else 0
                audio = np.concatenate([*pre, *frames]).astype(np.float32) / 32768.0
                audio = np.concatenate(
                    [audio, np.zeros(SR // 4, np.float32)]
                )  # Whisper mishears clipped endings
                log.info(
                    "Wake burst %.2fs, peak %.0f, noise %.0f",
                    len(audio) / SR,
                    peak,
                    noise,
                )
                frames = [*pre, *frames]
                pre.clear()
                if self.is_wake(wake, audio):
                    mouth.stop()
                    self.app.set_state("hearing")
                    self._hear(stream, stt, frames, noise, wake_word=True)
            else:
                pre.append(chunk)
                noise = noise * 0.98 + level * 0.02 if not mouth.speaking else noise
                self.app.set_state(
                    "speaking" if mouth.speaking else "follow" if follow else "idle"
                )

    def _hear(self, stream, stt, frames, noise, wake_word: bool) -> None:
        s = self.app.s
        start = last_voice = time.time()
        voiced = bool(frames)
        while time.time() - start < 20:
            chunk = stream.read(CHUNK)[0][:, 0]
            frames.append(chunk)
            if float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) > max(
                noise * 2.5, 400
            ):
                last_voice, voiced = time.time(), True
            if voiced and time.time() - last_voice > s["pause_s"]:
                break
            if not voiced and time.time() - start > 5:
                self.app.set_state("idle")
                if wake_word:
                    self.app.mouth.say("Yes, sir?")
                    self.app.conversing = True
                return
        audio = np.concatenate(frames).astype(np.float32) / 32768.0
        self.app.set_state("thinking")
        # beam 5 + the words Surf hears most: as fast as greedy here, fewer mishearings
        # ("bug boundary"). For more accuracy set SURF_DESKTOP_STT=small (about 4x slower on CPU).
        segs, _ = stt.transcribe(
            audio,
            language="en",
            beam_size=5,
            vad_filter=True,
            initial_prompt=_STT_HINTS,
        )
        text = " ".join(seg.text for seg in segs).strip()
        text = _WAKE_PREFIX.sub("", text).strip()
        log.info("Heard: %s", text[:200])
        if not text or _HALLUCINATION.match(text):
            if wake_word:
                self.app.mouth.say("Yes, sir?")
                self.app.conversing = True
            return
        if _STOP.match(text):
            self.app.mouth.stop()
            self.app.conversing = False
            return
        self.app.conversing = True
        threading.Thread(target=self.app.brain.ask, args=(text,), daemon=True).start()


# -- HUD window + floating widget ------------------------------------------------------------------

EDGE = next(
    (
        p
        for p in (
            Path(os.environ.get("ProgramFiles(x86)", ""))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", ""))
            / "Microsoft/Edge/Application/msedge.exe",
        )
        if p.is_file()
    ),
    None,
)


WINDOW_PROFILE = HOME_DIR / "surf-window"  # Surf's window runs as its own Edge process


def surf_window_open() -> bool:
    """True while a Surf app window (its own Edge profile) is open."""
    import psutil

    tag = f"--user-data-dir={WINDOW_PROFILE}".lower()
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() == "msedge.exe" and any(
                a.lower() == tag for a in p.info["cmdline"] or []
            ):
                return True
        except psutil.Error:
            pass
    return False


def open_hud() -> None:
    """Open the HUD in its own app window (no tabs, no address bar) once the web server is up."""

    def go():
        # Wait for Surf's own HUD. Another app (e.g. a different vite site) may hold
        # the default port, so check the page itself, not just that the port is open.
        url = HUD
        for _ in range(120):
            env = os.environ.get("SURF_HUD_PORT", "")
            ports = [int(env)] if env.isdigit() else range(5173, 5183)
            port = next((p for p in ports if _is_hud(p)), None)
            if port:
                url = f"http://localhost:{port}/surf"
                break
            time.sleep(1)
        if EDGE:  # fixed exe paths, arg lists, no shell (semgrep false positive)
            # A profile of its own makes the window its own process, so Surf can
            # tell when it is closed (and then quit, orb and all).
            subprocess.Popen(
                [
                    str(EDGE),
                    f"--app={url}",
                    "--window-size=1280,820",
                    f"--user-data-dir={WINDOW_PROFILE}",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],  # nosemgrep
                creationflags=NOWIN,
            )
        else:
            webbrowser.open(url)

    threading.Thread(target=go, daemon=True, name="surf-open-hud").start()


_MESH: dict = {}


def _mesh(shell: int = 260, inner: int = 80, links: int = 3):
    """Nodes on and inside a sphere, each wired to its nearest neighbours (fixed seed)."""
    if not _MESH:
        rng = np.random.default_rng(7)
        i = np.arange(shell)
        y = 1 - i / (shell - 1) * 2
        ring = np.sqrt(1 - y * y)
        a = np.pi * (3 - np.sqrt(5)) * i
        shell_pts = np.stack([np.cos(a) * ring, y, np.sin(a) * ring], 1) * rng.uniform(
            0.72, 1.04, (shell, 1)
        )
        d = rng.normal(size=(inner, 3))
        inner_pts = (
            d
            / np.linalg.norm(d, axis=1, keepdims=True)
            * (0.08 + rng.random((inner, 1)) ** 0.7 * 0.6)
        )
        pts = np.concatenate([shell_pts, inner_pts]).astype(np.float32)
        dist = ((pts[:, None] - pts[None]) ** 2).sum(-1)
        np.fill_diagonal(dist, 9)
        near = np.argsort(dist, 1)[:, :links]
        edges = np.array(
            sorted({(min(a, b), max(a, b)) for a, row in enumerate(near) for b in row})
        )
        _MESH.update(
            pts=pts,
            edges=edges,
            seed=rng.random(len(pts)).astype(np.float32) * 6.283,
            sparks=np.stack([rng.integers(0, len(edges), 40), rng.random(40)], 1),
        )
    return _MESH


def orb_frames(rgb, size: int = 96, n: int = 48, active: bool = False):
    """Surf's mind for the floating orb: a churning red web with synapses firing, on a dark glass disc.

    Same idea as the HUD's neuralSphere.ts, pre-rendered as a seamless loop (one full turn over n frames).
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    m = _mesh()
    pts, edges, seed, sparks = m["pts"], m["edges"], m["seed"], m["sparks"]
    big = size * 3
    c = big / 2
    col = np.array(rgb, np.float32)
    hot = np.array([170, 235, 255], np.float32)
    frames = []
    for i in range(n):
        th = (
            2 * np.pi * i / n
        )  # every motion below is a whole number of cycles per loop, so it loops cleanly
        R = big * 0.22 * (1 + 0.08 * np.sin(th) + (0.05 if active else 0))
        px, py, pz = pts[:, 0], pts[:, 1], pts[:, 2]
        k = (
            1
            + 0.2 * np.sin(px * 5.2 + th) * np.cos(py * 4.1 - th)
            + 0.13 * np.sin(pz * 6.3 + py * 2 + 2 * th)
            + (0.08 * np.sin(4 * th + seed * 3) if active else 0)
        )
        sw = th + 0.7 * np.sin(th + py * 2.4)
        x0, y0, z0 = px * k, py * k, pz * k
        x1 = x0 * np.cos(sw) + z0 * np.sin(sw)
        z1 = -x0 * np.sin(sw) + z0 * np.cos(sw)
        y2 = y0 * np.cos(0.35) - z1 * np.sin(0.35)
        z2 = y0 * np.sin(0.35) + z1 * np.cos(0.35)
        p = 3.2 / (3.2 - z2)
        X, Y = c + x1 * R * p, c + y2 * R * p
        img = Image.new("RGB", (big, big), (0, 0, 0))
        d = ImageDraw.Draw(img)
        # far strands first, dim; near strands bright and warmer
        order = np.argsort(z2[edges].mean(1))
        for a, b in edges[order]:
            depth = (z2[a] + z2[b]) / 4 + 0.5
            bend = 0.3 * np.sin(seed[a] * 5 + seed[b] + th)
            mx = (X[a] + X[b]) / 2 - (Y[b] - Y[a]) * bend
            my = (Y[a] + Y[b]) / 2 + (X[b] - X[a]) * bend
            u = np.linspace(0, 1, 5)
            cx = (1 - u) ** 2 * X[a] + 2 * (1 - u) * u * mx + u**2 * X[b]
            cy = (1 - u) ** 2 * Y[a] + 2 * (1 - u) * u * my + u**2 * Y[b]
            shade = col * (0.25 + 0.6 * depth) + hot * 0.25 * depth**3
            d.line(
                list(zip(cx, cy)),
                fill=tuple(np.clip(shade, 0, 255).astype(int)),
                width=1,
            )
        # synapses: currents running along strands (more and faster while Surf is busy)
        count = 40 if active else 14
        for e, off in sparks[:count]:
            a, b = edges[int(e)]
            u = (off + i / n * (3 if active else 1)) % 1
            t0 = max(0.0, u - 0.6)
            d.line(
                [
                    (X[a] + (X[b] - X[a]) * t0, Y[a] + (Y[b] - Y[a]) * t0),
                    (X[a] + (X[b] - X[a]) * u, Y[a] + (Y[b] - Y[a]) * u),
                ],
                fill=(150, 235, 255),
                width=2,
            )
            hx, hy = X[a] + (X[b] - X[a]) * u, Y[a] + (Y[b] - Y[a]) * u
            d.ellipse((hx - 2.5, hy - 2.5, hx + 2.5, hy + 2.5), fill=(230, 250, 255))
        # bloom + white-hot core
        glow = img.filter(ImageFilter.GaussianBlur(big * 0.02))
        img = ImageChops.add(ImageChops.add(img, glow), glow)
        core = Image.new("RGB", (big, big), (0, 0, 0))
        r = float(big * (0.07 + 0.015 * np.sin(2 * th) + (0.03 if active else 0)))
        ImageDraw.Draw(core).ellipse((c - r, c - r, c + r, c + r), fill=(215, 245, 255))
        img = ImageChops.add(img, core.filter(ImageFilter.GaussianBlur(r * 0.8)))
        haze = Image.new("RGB", (big, big), (0, 0, 0))
        hr = big * 0.4
        ImageDraw.Draw(haze).ellipse(
            (c - hr, c - hr, c + hr, c + hr), fill=tuple(int(v * 0.35) for v in rgb)
        )
        img = ImageChops.add(img, haze.filter(ImageFilter.GaussianBlur(big * 0.12)))
        frames.append(_glass(np.asarray(img, np.float32), rgb, big, size))
    return frames


_RINGS: dict = {}


def _glass(light, rgb, big: int, size: int):
    """Set the glowing web inside a round glass sphere: dark core, lit rim, soft halo.

    Drawn at 3x and scaled down, with real per-pixel alpha, so the edge is a smooth circle.
    """
    from PIL import Image

    if big not in _RINGS:
        yy, xx = np.mgrid[0:big, 0:big].astype(np.float32) + 0.5
        _RINGS[big] = (
            np.hypot(xx - big / 2, yy - big / 2) / big
        )  # 0 at centre, 0.5 at edge
    d = _RINGS[big]
    r0 = 0.43  # sphere radius (of the frame)
    inside = np.clip((r0 - d) * big / 1.5, 0, 1)  # 1 inside, smooth across the edge
    col = np.array(rgb, np.float32)
    # glass body: near-black, faintly tinted, a little lighter toward the rim
    body = (
        np.array([5, 9, 14], np.float32)
        + col * (0.05 + 0.10 * (d / r0) ** 3)[..., None]
    )
    rim = np.exp(-(((d - r0 + 0.006) / 0.009) ** 2))[..., None]  # thin lit edge
    shine = np.exp(-(((d - 0.33) / 0.05) ** 2)) * np.clip(
        1 - np.hypot(*(np.mgrid[0:big, 0:big] / big - [[[0.32]], [[0.32]]])) / 0.18,
        0,
        1,
    )  # soft highlight, top left
    rgb_in = body + light * inside[..., None] + col * 0.75 * rim + 90 * shine[..., None]
    halo = np.where(d > r0, np.exp(-(d - r0) / 0.022), 0) * 0.45  # glow just outside
    alpha = np.clip(inside * 0.94 + rim[..., 0] * 0.9 + halo, 0, 1)
    color = np.where((d > r0)[..., None], col * 1.1, rgb_in)
    out = np.dstack([np.clip(color, 0, 255), alpha * 255]).astype(np.uint8)
    # premultiply for the downscale, so dark edges don't bleed into the halo
    return (
        Image.fromarray(out, "RGBA")
        .convert("RGBa")
        .resize((size, size), Image.LANCZOS)
        .convert("RGBA")
    )


class _Layered:
    """Paints a window from an RGBA image with per-pixel alpha (UpdateLayeredWindow).

    Tk's own see-through colour is all-or-nothing, which leaves a jagged dark cut-out
    around soft edges; this blends every pixel with the desktop instead.
    """

    def __init__(self, hwnd: int):
        from ctypes import wintypes as w

        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        u.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.UpdateLayeredWindow.argtypes = [
            w.HWND,
            w.HDC,
            ctypes.c_void_p,
            ctypes.c_void_p,
            w.HDC,
            ctypes.c_void_p,
            w.DWORD,
            ctypes.c_void_p,
            w.DWORD,
        ]
        u.UpdateLayeredWindow.restype = w.BOOL
        g.CreateCompatibleDC.argtypes = [w.HDC]
        g.CreateCompatibleDC.restype = w.HDC
        g.CreateDIBSection.argtypes = [
            w.HDC,
            ctypes.c_void_p,
            w.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            w.HANDLE,
            w.DWORD,
        ]
        g.CreateDIBSection.restype = w.HBITMAP
        g.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
        g.SelectObject.restype = w.HGDIOBJ
        self.u, self.g, self.w, self.hwnd = u, g, w, hwnd
        self.dc = g.CreateCompatibleDC(None)
        self.reset()

    def reset(self) -> None:
        """(Re)make the window layered with no paint yet, so it shows nothing until show()."""
        ex = self.u.GetWindowLongPtrW(self.hwnd, -20)  # GWL_EXSTYLE
        self.u.SetWindowLongPtrW(
            self.hwnd, -20, ex & ~0x80000
        )  # clear any Tk alpha mode
        self.u.SetWindowLongPtrW(
            self.hwnd, -20, ex | 0x80000 | 0x80
        )  # layered, no taskbar

    def bitmap(self, img):
        """PIL RGBA image -> premultiplied BGRA bitmap the window can show."""

        class BIH(ctypes.Structure):
            _fields_ = [
                ("size", ctypes.c_uint32),
                ("w", ctypes.c_int32),
                ("h", ctypes.c_int32),
                ("planes", ctypes.c_uint16),
                ("bits", ctypes.c_uint16),
                ("comp", ctypes.c_uint32),
                ("img", ctypes.c_uint32),
                ("xppm", ctypes.c_int32),
                ("yppm", ctypes.c_int32),
                ("used", ctypes.c_uint32),
                ("important", ctypes.c_uint32),
            ]

        a = np.asarray(img.convert("RGBA"), np.float32)
        a[..., :3] *= a[..., 3:] / 255
        bgra = np.ascontiguousarray(a[..., [2, 1, 0, 3]].round().astype(np.uint8))
        h, wd = bgra.shape[:2]
        bih = BIH(ctypes.sizeof(BIH), wd, -h, 1, 32, 0, 0, 0, 0, 0, 0)  # top-down rows
        bits = ctypes.c_void_p()
        hbm = self.g.CreateDIBSection(
            self.dc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0
        )
        ctypes.memmove(bits, bgra.ctypes.data, bgra.nbytes)
        return hbm, wd, h

    def show(self, bm, alpha: float) -> None:
        hbm, wd, h = bm
        self.g.SelectObject(self.dc, hbm)
        size, src = self.w.SIZE(wd, h), self.w.POINT(0, 0)
        blend = (ctypes.c_ubyte * 4)(
            0, 0, round(alpha * 255), 1
        )  # AC_SRC_OVER, AC_SRC_ALPHA
        self.u.UpdateLayeredWindow(
            self.hwnd,
            None,
            None,
            ctypes.byref(size),
            self.dc,
            ctypes.byref(src),
            0,
            ctypes.byref(blend),
            2,
        )  # ULW_ALPHA


class Widget:
    """Small always-on-top orb: dim when idle, bright while you talk to Surf. Click = open Surf, drag = move."""

    KEY = "#010203"  # canvas colour; never seen (the window is painted per pixel)
    ALPHA = {
        "idle": 0.9,
        "follow": 1.0,
        "hearing": 1.0,
        "thinking": 1.0,
        "speaking": 1.0,
        "paused": 0.55,
        "error": 0.9,
        "starting": 0.6,
    }
    ACTIVE = ("hearing", "thinking", "speaking", "follow")
    SIZE = 96

    def __init__(self, app: SurfApp):
        import tkinter as tk

        self.app = app
        self.SIZE = round(
            96 * ctypes.windll.user32.GetDpiForSystem() / 96
        )  # same look at any display scale
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True, "-alpha", 0.0)  # hidden until painted
        self.win.configure(bg=self.KEY)
        self.canvas = tk.Canvas(
            self.win,
            width=self.SIZE,
            height=self.SIZE,
            bg=self.KEY,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack()
        self.img = self.canvas.create_image(0, 0, anchor="nw")
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = app.s.get("widget_pos") or (sw - self.SIZE - 24, sh - self.SIZE - 90)
        # keep it on screen, counting every monitor (the virtual desktop)
        m = ctypes.windll.user32.GetSystemMetrics
        vx, vy, vw, vh = m(76), m(77), m(78), m(79)
        x, y = (
            min(max(vx, x), vx + vw - self.SIZE),
            min(max(vy, y), vy + vh - self.SIZE),
        )
        self.win.geometry(f"{self.SIZE}x{self.SIZE}+{x}+{y}")
        self.win.update()
        self.layer = _Layered(
            ctypes.windll.user32.GetAncestor(self.win.winfo_id(), 2)  # GA_ROOT
        )
        self.frames: dict[str, list] = {}
        self.tick, self.press, self.shown = 0, None, None
        # Rendering all looks takes a few seconds, so do it off the UI thread.
        self.pil: dict[str, list] = {}

        def render():
            try:
                for st in (
                    "idle",
                    "starting",
                    "paused",
                    "hearing",
                    "speaking",
                    "thinking",
                    "follow",
                    "error",
                ):
                    self.pil[st] = orb_frames(
                        SurfApp.COLORS[st], self.SIZE, active=st in self.ACTIVE
                    )
            except Exception:
                log.exception("Orb rendering failed")

        threading.Thread(target=render, daemon=True, name="surf-orb").start()
        self.menu = tk.Menu(self.win, tearoff=0)
        self.menu.add_command(label="Surf", command=open_hud)
        self.menu.add_command(label="Hide this widget", command=app.toggle_widget)
        for ev, fn in (
            ("<ButtonPress-1>", self._down),
            ("<B1-Motion>", self._drag),
            ("<ButtonRelease-1>", self._up),
            ("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root)),
        ):
            self.canvas.bind(ev, fn)
        self._frame()

    def _down(self, e):
        self.press = [e.x_root, e.y_root, self.win.winfo_x(), self.win.winfo_y(), False]

    def _drag(self, e):
        x0, y0, wx, wy, moved = self.press
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) + abs(dy) > 4:
            self.press[4] = True
            self.win.geometry(f"+{wx + dx}+{wy + dy}")

    def _up(self, _e):
        if self.press and self.press[4]:
            self.app.s["widget_pos"] = [self.win.winfo_x(), self.win.winfo_y()]
            save_settings(self.app.s)
        else:
            open_hud()
        self.press = None

    def _frame(self):
        if self.app.done:
            self.root.destroy()
            return
        state = self.app.state or "starting"
        visible = self.app.s.get("widget", True)
        if visible != self.shown:
            if visible:
                self.win.deiconify()
                self.layer.reset()
            else:
                self.win.withdraw()
            self.shown = visible
        if visible:
            self.win.attributes(
                "-topmost", True
            )  # never -alpha: it would undo per-pixel paint
            for st in (
                state,
                "idle",
            ):  # the idle look stands in until this state's frames are drawn
                if st not in self.frames and st in self.pil:
                    self.frames[st] = [self.layer.bitmap(f) for f in self.pil[st]]
            frames = self.frames.get(state) or self.frames.get("idle")
            if frames:
                self.tick += 1
                i = (
                    self.tick if state in self.ACTIVE else self.tick // 2
                )  # calm states turn slowly
                self.layer.show(frames[i % len(frames)], self.ALPHA[state])
        self.root.after(70, self._frame)

    def run(self):
        self.root.mainloop()


# -- tray app -----------------------------------------------------------------------------------


class SurfApp:
    COLORS = {
        "idle": (25, 195, 230),  # Surf ocean
        "follow": (60, 220, 200),
        "hearing": (40, 230, 170),
        "thinking": (255, 190, 60),
        "speaking": (30, 160, 255),
        "paused": (110, 110, 110),
        "error": (180, 0, 200),
        "starting": (110, 110, 110),
    }
    TIPS = {
        "idle": 'Surf by Joshua: say "Surf"',
        "follow": "Surf: listening for your follow-up",
        "hearing": "Surf: hearing you",
        "thinking": "Surf: thinking",
        "speaking": "Surf: speaking",
        "paused": "Surf: microphone off",
        "error": "Surf: microphone problem (see desktop.log)",
        "starting": "Surf: starting up",
    }

    def __init__(self):
        self.s = load_settings()
        self.mouth = Mouth(self.s)
        self.brain = Brain(self.mouth)
        self.ears = Ears(self)
        self.hud_listening = False
        self.conversing = False
        self.state = ""
        self.icon = None
        self.done = False

    def _image(self, rgb):
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), outline=rgb + (255,), width=6)
        d.ellipse((22, 22, 42, 42), fill=rgb + (255,))
        return img

    def set_state(self, state: str) -> None:
        if state == self.state or self.icon is None:
            return
        self.state = state
        self.icon.icon = self._image(self.COLORS[state])
        self.icon.title = self.TIPS[state]

    def _events(self) -> None:
        """Speak reminders / morning brief and pause while the HUD listens."""
        while True:
            try:
                d = httpx.get(
                    f"{API}/v1/surf/events", params={"client": "desktop"}, timeout=5
                ).json()
                self.hud_listening = bool(d.get("hud_listening"))
                for ev in d.get("events", []):
                    if (
                        time.time() - ev.get("ts", 0) < 600
                    ):  # don't read out stale reminders
                        self.mouth.say(_persona(ev["text"]))
                        if self.icon is not None:
                            self.icon.notify(ev["text"][:250], "Surf")
            except Exception:
                pass
            time.sleep(4)

    def _toggle(self, key: str):
        def fn(_icon, _item):
            self.s[key] = not self.s[key]
            save_settings(self.s)
            if key == "listening" and not self.s[key]:
                self.mouth.stop()

        return fn

    def _set_mic(self, name: str):
        def fn(_icon, _item):
            self.s["mic"] = name
            save_settings(self.s)
            self.ears.restart.set()

        return fn

    def menu(self):
        import pystray
        from pystray import MenuItem as Item

        mics = [
            Item(
                n,
                self._set_mic(n),
                checked=lambda _i, n=n: self.s["mic"] == n,
                radio=True,
            )
            for n in list_mics()
        ]
        return pystray.Menu(
            Item("Surf", lambda *_: open_hud(), default=True),
            Item(
                "Floating widget",
                lambda *_: self.toggle_widget(),
                checked=lambda _i: self.s.get("widget", True),
            ),
            Item(
                'Listening ("Surf")',
                self._toggle("listening"),
                checked=lambda _i: self.s["listening"],
            ),
            Item(
                "Private voice (offline, robotic)",
                self._toggle("private_voice"),
                checked=lambda _i: self.s["private_voice"],
            ),
            Item("Microphone", pystray.Menu(*mics)),
            Item(
                "Start with Windows",
                lambda *_: set_autostart(not autostart_on()),
                checked=lambda _i: autostart_on(),
            ),
            pystray.Menu.SEPARATOR,
            Item("Quit Surf", self.quit),
        )

    def toggle_widget(self) -> None:
        self.s["widget"] = not self.s.get("widget", True)
        save_settings(self.s)

    def quit(self, icon, _item) -> None:
        self.mouth.stop()
        stop_services()
        self.done = True
        icon.stop()

    def _watch_window(self) -> None:
        """Closing Surf's window quits Surf (orb, voice, services), once a window has been open."""
        seen, misses = False, 0
        while not self.done:
            try:
                is_open = surf_window_open()
            except Exception:
                log.exception("Window check failed")
                return
            if is_open:
                seen, misses = True, 0
            elif seen:
                misses += 1
                if misses >= 2:  # gone for two checks in a row, not a reload
                    log.info("Surf window closed: quitting")
                    self.quit(self.icon, None)
                    return
            time.sleep(1.5)

    def _boot(self) -> None:
        self.set_state("starting")
        ensure_services()
        threading.Thread(target=self._events, daemon=True, name="surf-events").start()
        threading.Thread(target=self.ears.run, daemon=True, name="surf-ears").start()
        self.mouth.say("Surf online.")

    def run(self) -> None:
        import pystray

        self.icon = pystray.Icon(
            "surf",
            self._image(self.COLORS["starting"]),
            "Surf by Joshua: starting up",
            self.menu(),
        )
        threading.Thread(target=self._boot, daemon=True, name="surf-boot").start()
        threading.Thread(
            target=self._watch_window, daemon=True, name="surf-window-watch"
        ).start()
        self.icon.run_detached()  # tray runs in the background; the widget needs the main thread
        Widget(self).run()


def main() -> None:
    HOME_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        filename=HOME_DIR / "desktop.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no line per 4-second poll
    # One copy only (a second one would answer every question twice).
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\SurfDesktop")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        if "--open" in sys.argv:  # already running: the shortcut just opens the window
            open_hud()
            time.sleep(3)
        return
    try:  # draw the orb at real pixels (sharp) instead of letting Windows stretch it
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    load_env()
    if "--open" in sys.argv:
        open_hud()
    try:
        SurfApp().run()
    except Exception:
        log.exception("Surf desktop crashed")
        raise


if __name__ == "__main__":
    if "--check" in sys.argv:  # quick self-check, no mic or tray
        assert (
            _WAKE_PREFIX.sub("", "Hey Surf, what's the time?").strip()
            == "what's the time?"
        )
        assert (
            _WAKE_PREFIX.match(" He Surf")
            and _WAKE_PREFIX.match("Serf.")
            and not _WAKE_PREFIX.match("Ultraviolet light")
        )
        assert _HALLUCINATION.match("Thank you.") and not _HALLUCINATION.match(
            "thank you for the help"
        )
        assert _STOP.match("stop") and not _STOP.match("stop the music")
        print("mic:", pick_mic(""), list_mics())
        print("desktop checks ok")
    else:
        main()
