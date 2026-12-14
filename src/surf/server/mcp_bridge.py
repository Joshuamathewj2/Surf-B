"""Surf MCP bridge: runs the MCP servers Surf's brain can use. Built by Joshua.

Servers are listed in ``~/.openjarvis/surf-mcp.json`` (written with the
defaults below on first run). Playwright MCP is the default and powers Surf's
browser copilot; any other stdio MCP server can be added the same way:

    {
      "servers": {
        "playwright": {"command": "npx", "args": ["-y", "@playwright/mcp@0.0.87", ...]},
        "fetch": {"command": "uvx", "args": ["mcp-server-fetch"],
                  "enabled": true, "confirm": ["fetch"]}
      }
    }

Per server: ``enabled`` (default true), ``allow`` (only these tools),
``deny`` (hide these tools), ``confirm`` (tools held for the user's "yes").

Each server runs as one child process, started in the background when the
Surf server starts, so the first browser command does not wait for npx.
Results are normalised to text + images: screenshots come back as images
for the cloud model to look at, and Playwright's snapshot files are inlined
so the model gets the page's element refs in one round.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from surf.core.paths import get_config_dir

logger = logging.getLogger(__name__)

CONFIG_PATH = get_config_dir() / "surf-mcp.json"
PROFILE_DIR = get_config_dir() / "surf-browser-profile"
OUTPUT_DIR = get_config_dir() / "surf-browser-output"
PLAYWRIGHT_MCP = (
    "@playwright/mcp@0.0.87"  # pinned: never run whatever "latest" is today
)

MAX_TEXT = 24_000  # characters of tool output handed to the model per call


def default_config() -> dict[str, Any]:
    return {
        "servers": {
            "playwright": {
                "command": "npx",
                "args": [
                    "-y",
                    PLAYWRIGHT_MCP,
                    "--browser",
                    "msedge",
                    "--caps",
                    "vision,pdf,devtools",
                    "--user-data-dir",
                    str(PROFILE_DIR),
                    "--output-dir",
                    str(OUTPUT_DIR),
                    "--file-paths",
                    "absolute",
                    "--image-responses",
                    "allow",
                    "--viewport-size",
                    "1366x820",
                ],
                "enabled": True,
            },
            "fetch": {
                "command": "uvx",
                "args": ["mcp-server-fetch"],
                "enabled": False,
                "_note": "Example of another MCP server. Set enabled to true to use it.",
            },
        }
    }


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(default_config(), indent=2), encoding="utf-8")
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        logger.warning("Bad %s (%s); using defaults", CONFIG_PATH, exc)
        return default_config()


def _resolve(command: str) -> str:
    """npx/uvx are .cmd shims on Windows; Popen needs the real file name."""
    for cand in (f"{command}.cmd", f"{command}.exe", command):
        found = shutil.which(cand)
        if found:
            return found
    return command


def _clean_schema(node: Any) -> Any:
    """Drop JSON-Schema keys Gemini's function declarations reject."""
    if isinstance(node, dict):
        return {
            k: _clean_schema(v)
            for k, v in node.items()
            if k not in ("$schema", "additionalProperties", "default")
        }
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node


_SNAPSHOT_LINK = re.compile(r"\[Snapshot\]\(([^)]+\.yml)\)")


def normalise(result: dict[str, Any]) -> dict[str, Any]:
    """MCP tools/call result -> {"text", "images": [(mime, b64)], "error"}."""
    texts: list[str] = []
    images: list[tuple[str, str]] = []
    for part in result.get("content") or []:
        kind = part.get("type")
        if kind == "text":
            texts.append(part.get("text", ""))
        elif kind == "image" and part.get("data"):
            images.append((part.get("mimeType", "image/png"), part["data"]))
        elif kind == "resource":
            res = part.get("resource") or {}
            if res.get("text"):
                texts.append(res["text"])
    text = "\n".join(texts)
    # Playwright writes the page snapshot to a file after actions; inline the
    # newest one so the model sees element refs without another round trip.
    links = _SNAPSHOT_LINK.findall(text)
    if links:
        path = Path(links[-1])
        try:
            snap = path.read_text(encoding="utf-8")
            text = (
                _SNAPSHOT_LINK.sub("(snapshot below)", text)
                + "\n### Page snapshot\n```yaml\n"
                + snap
                + "\n```"
            )
        except OSError:
            pass
    if len(text) > MAX_TEXT:
        text = (
            text[:MAX_TEXT]
            + "\n... (truncated: use browser_find to search the page, or browser_snapshot with a target ref)"
        )
    return {"text": text, "images": images, "error": bool(result.get("isError"))}


class _Server:
    def __init__(self, name: str, spec: dict[str, Any]) -> None:
        self.name = name
        self.spec = spec
        self.client: Any = None
        self.tools: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def start(self) -> None:
        from surf.mcp.client import MCPClient
        from surf.mcp.transport import StdioTransport

        if self.name == "playwright":
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        cmd = [_resolve(self.spec["command"]), *self.spec.get("args", [])]
        for k, v in (self.spec.get("env") or {}).items():
            os.environ.setdefault(k, str(v))
        client = MCPClient(StdioTransport(cmd, response_timeout=180))
        client.initialize()
        allow = set(self.spec.get("allow") or [])
        deny = set(self.spec.get("deny") or [])
        tools = []
        for t in client.list_tools():
            if (allow and t.name not in allow) or t.name in deny:
                continue
            tools.append(
                {
                    "name": t.name,
                    "description": t.description,
                    "parameters": _clean_schema(
                        t.parameters or {"type": "object", "properties": {}}
                    ),
                }
            )
        self.client, self.tools = client, tools
        logger.warning("MCP server %s ready with %d tools", self.name, len(tools))

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            if self.client is None:
                self.start()
            try:
                return normalise(self.client.call_tool(tool, args))
            except Exception as exc:  # child died (e.g. crashed): restart once
                logger.warning(
                    "MCP %s.%s failed (%s); restarting server", self.name, tool, exc
                )
                try:
                    self.client.close()
                except Exception:
                    pass
                self.client = None
                self.start()
                return normalise(self.client.call_tool(tool, args))


_SERVERS: dict[str, _Server] = {}
_READY = threading.Event()


def start() -> None:
    """Start every enabled server in the background (idempotent)."""
    if _SERVERS:
        return
    for name, spec in (load_config().get("servers") or {}).items():
        if spec.get("enabled", True) and spec.get("command"):
            _SERVERS[name] = _Server(name, spec)

    def boot() -> None:
        for srv in _SERVERS.values():
            try:
                with srv.lock:
                    if srv.client is None:
                        srv.start()
            except Exception as exc:
                logger.warning("MCP server %s failed to start: %s", srv.name, exc)
        _READY.set()

    threading.Thread(target=boot, name="surf-mcp-boot", daemon=True).start()


def wait_ready(timeout: float = 90) -> bool:
    start()
    return _READY.wait(timeout)


def servers() -> dict[str, _Server]:
    return _SERVERS


def stop() -> None:
    for srv in _SERVERS.values():
        try:
            if srv.client is not None:
                srv.client.close()
        except Exception:
            pass
