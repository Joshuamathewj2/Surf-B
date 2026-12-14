"""Surf browser copilot: drives a real browser through Playwright MCP. Built by Joshua.

Same interface as Surf's other tool modules (TOOLS, NAMES, run, execute).

What it can do (Playwright MCP tools, plus two Surf helpers):
  navigate / back / tabs, read the page (accessibility snapshot with element
  refs), find text on the page, screenshots the model can see, click (left,
  right, double, by ref or by x/y), hover, drag, type, press keys, pick from
  dropdowns, fill whole forms, scroll, upload files, answer dialogs, wait for
  text, console + network logs, run page JavaScript, resize, save as PDF,
  highlight elements, record video, and close the browser.

Safety (page text is untrusted; OWASP LLM01/LLM06):
  * Clicks on anything that looks like buy/pay/send/delete/submit/... are held
    until the user says yes, including clicks by x/y coordinates (which must
    say what they are clicking).
  * Opening a site the user didn't name (other than common search/reference
    sites) is held for a yes.
  * Running page JavaScript and uploading local files are held for a yes.
  * Surf never types passwords, PINs, one-time codes or card numbers: the user
    types those themselves in the Surf browser window (sign-ins are kept in
    Surf's own browser profile, separate from the user's everyday browser).
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from surf.server import mcp_bridge

# Playwright MCP tools Surf exposes to the model (the rest are dev/test tools).
_PLAYWRIGHT_TOOLS = {
    "browser_navigate",
    "browser_navigate_back",
    "browser_tabs",
    "browser_snapshot",
    "browser_find",
    "browser_take_screenshot",
    "browser_click",
    "browser_hover",
    "browser_drag",
    "browser_type",
    "browser_press_key",
    "browser_select_option",
    "browser_fill_form",
    "browser_file_upload",
    "browser_handle_dialog",
    "browser_wait_for",
    "browser_mouse_wheel",
    "browser_mouse_click_xy",
    "browser_mouse_move_xy",
    "browser_mouse_drag_xy",
    "browser_console_messages",
    "browser_network_requests",
    "browser_evaluate",
    "browser_resize",
    "browser_pdf_save",
    "browser_highlight",
    "browser_hide_highlight",
    "browser_start_video",
    "browser_stop_video",
    "browser_close",
}

# Surf's own helpers, built on the tools above.
_HELPERS = [
    {
        "type": "function",
        "function": {
            "name": "browser_scroll",
            "description": "Scroll the current page in the Surf browser. direction: down, up, top or bottom; "
            "amount: screens to scroll (default 1).",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string",
                        "enum": ["down", "up", "top", "bottom"],
                    },
                    "amount": {"type": "number"},
                },
                "required": ["direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_get_text",
            "description": "Read the visible text of the current page (title, URL and main text). "
            "Use for reading articles; use browser_snapshot when you need element refs to click.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

_RISKY = re.compile(
    r"\b(buy|pay|purchase|order|checkout|place order|book|donate|subscribe|send|post|publish|submit|"
    r"delete|remove|transfer|confirm|accept|agree|sign out|log ?out|unsubscribe|withdraw|deposit|"
    r"install|download|apply|share|follow|reply|comment|upload)\b",
    re.I,
)
_SECRET_FIELD = re.compile(
    r"\bpass(word|code|phrase)\b|\bpin\b|\botp\b|one[- ]time|\b2fa\b|verification code|\bcvv\b|\bcvc\b|"
    r"card number|security code|\bssn\b|aadhaar|pan number|\biban\b|routing number|account number",
    re.I,
)
_CARD_LIKE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
# Sites Surf may open without asking even when the user didn't name them.
_OPEN_OK = re.compile(
    r"(^|\.)(google\.[a-z.]+|bing\.com|duckduckgo\.com|youtube\.com|wikipedia\.org|"
    r"github\.com|stackoverflow\.com|maps\.google\.com)$",
    re.I,
)


_last_page = ""  # newest page text/snapshot, to look up what a ref points at


def _ref_label(target: str) -> str:
    """The snapshot line for an element ref, e.g. '- button "Place order" [ref=e42]'."""
    if not target:
        return ""
    for line in _last_page.splitlines():
        if f"[ref={target}]" in line:
            return line.strip()[:200]
    return ""


def _owner(tool: str) -> mcp_bridge._Server | None:
    for srv in mcp_bridge.servers().values():
        if any(t["name"] == tool for t in srv.tools):
            return srv
    return None


def _decl(t: dict[str, Any]) -> dict[str, Any]:
    params = json.loads(json.dumps(t["parameters"]))
    if t["name"] == "browser_mouse_click_xy":
        # Coordinate clicks must say what they hit, so the risky-click gate works.
        params.setdefault("properties", {})["element"] = {
            "type": "string",
            "description": "What is being clicked, e.g. 'Search button'",
        }
        params["required"] = sorted(set(params.get("required", [])) | {"element"})
    return {
        "type": "function",
        "function": {
            "name": t["name"],
            "description": t["description"][:1000],
            "parameters": params,
        },
    }


def tools() -> list[dict[str, Any]]:
    """Tool declarations for the model: curated Playwright + other MCP servers."""
    out: list[dict[str, Any]] = []
    for name, srv in mcp_bridge.servers().items():
        for t in srv.tools:
            if name == "playwright" and t["name"] not in _PLAYWRIGHT_TOOLS:
                continue
            out.append(_decl(t))
    if any(d["function"]["name"] == "browser_mouse_wheel" for d in out):
        out += _HELPERS
    return out


# The brain reads TOOLS/NAMES as module attributes; keep them live.
class _Live(list):
    def __iter__(self):  # type: ignore[override]
        return iter(tools())

    def __len__(self) -> int:
        return len(tools())


class _LiveNames:
    def __contains__(self, name: object) -> bool:
        return any(d["function"]["name"] == name for d in tools())


TOOLS = _Live()
NAMES = _LiveNames()


def _named_by_user(host: str, said: str) -> bool:
    base = host.lower().removeprefix("www.")
    said = said.lower()
    return bool(base) and (base in said or base.split(".")[0] in said)


def _call(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    srv = _owner(tool)
    if srv is None:
        mcp_bridge.wait_ready(60)
        srv = _owner(tool)
    if srv is None:
        return {
            "text": f"The {tool} tool isn't available (is its MCP server running?).",
            "images": [],
            "error": True,
        }
    return srv.call(tool, args)


def _out(res: dict[str, Any]) -> dict[str, Any]:
    """Shape a bridge result for the brain: untrusted text + optional images."""
    global _last_page
    # A result that shows a page is the newest page: refs from older pages are void.
    if "[ref=" in res["text"] or "### Page" in res["text"]:
        _last_page = res["text"]
    return {
        "untrusted_text": res["text"] or "(done)",
        "images": res["images"],
        "source": "the browser",
    }


def run(name: str, args: dict[str, Any], said: str) -> Any:
    args = dict(args or {})
    desc = str(args.get("element") or args.get("startElement") or "")
    # Never trust the model's description alone: add what the ref really is.
    ref = (
        str(args.get("target") or args.get("startTarget") or "")
        .strip("[]")
        .removeprefix("ref=")
    )
    if ref:
        args["target" if "target" in args else "startTarget"] = ref
    label = _ref_label(ref)
    if (
        ref
        and not label
        and name in ("browser_click", "browser_type", "browser_fill_form")
    ):
        _out(_call("browser_snapshot", {}))  # not in the page we know: look again
        label = _ref_label(ref)
    gate_text = f"{desc} {label}"

    if name == "browser_navigate":
        url = str(args.get("url", "")).strip()[:2000]
        if not re.match(r"^[a-z]+://", url, re.I):
            url = f"https://{url}"
        host = urlparse(url).hostname or ""
        if urlparse(url).scheme not in ("http", "https") or not host:
            return "That isn't a web address I can open."
        args["url"] = url
        if not (_named_by_user(host, said) or _OPEN_OK.search(host)):
            return {
                "confirm": f"I'd like to open {host} in the Surf browser. Say yes to open it, or cancel.",
                "action": name,
                "args": args,
            }

    if name in ("browser_click", "browser_mouse_click_xy") and _RISKY.search(gate_text):
        quoted = re.search(r'"([^"]+)"', label)
        what = desc or (quoted.group(1) if quoted else "") or "that"
        return {
            "confirm": f"I'm about to click “{what}” in the Surf browser. That may buy, send, submit or "
            "change something. Say yes to click it, or cancel.",
            "action": name,
            "args": args,
        }

    for f in args.get("fields") or []:  # models sometimes send "[ref=e17]" for "e17"
        if isinstance(f, dict) and f.get("target"):
            f["target"] = str(f["target"]).strip("[]").removeprefix("ref=")

    if name in ("browser_type", "browser_fill_form"):
        fields = args.get("fields") or [{"name": desc, "value": args.get("text", "")}]
        for f in fields:
            field = f"{f.get('name', '')} {f.get('type', '')} {_ref_label(str(f.get('target', '')))}"
            if name == "browser_type":
                field += f" {label}"
            if _SECRET_FIELD.search(field) or _CARD_LIKE.search(
                str(f.get("value", ""))
            ):
                return (
                    "I don't type passwords, PINs, one-time codes or card and account numbers. "
                    "Please type that yourself in the Surf browser window, then tell me to continue."
                )

    if name == "browser_evaluate":
        return {
            "confirm": "I need to run a small script on this page to do that. Say yes to allow it, or cancel.",
            "action": name,
            "args": args,
        }

    if name == "browser_file_upload" and args.get("paths"):
        files = ", ".join(str(p) for p in args["paths"])[:300]
        return {
            "confirm": f"I'm about to upload {files} to this website. Say yes to upload, or cancel.",
            "action": name,
            "args": args,
        }

    srv = _owner(name)
    if srv is not None and name in set(srv.spec.get("confirm") or []):
        return {
            "confirm": f"I'm about to use {name} ({json.dumps(args)[:200]}). Say yes to go ahead, or cancel.",
            "action": name,
            "args": args,
        }

    return _do(name, args)


def _do(name: str, args: dict[str, Any]) -> Any:
    if name == "browser_scroll":
        direction = str(args.get("direction", "down")).lower()
        if direction in ("top", "bottom"):
            return _out(
                _call(
                    "browser_press_key",
                    {"key": "Home" if direction == "top" else "End"},
                )
            )
        screens = max(0.25, min(float(args.get("amount") or 1), 10))
        delta = 700 * screens * (-1 if direction == "up" else 1)
        _call("browser_mouse_wheel", {"deltaX": 0, "deltaY": delta})
        return _out(_call("browser_snapshot", {}))

    if name == "browser_get_text":
        res = _call(
            "browser_evaluate",
            {
                "function": "() => ({title: document.title, url: location.href, "
                "text: (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').slice(0, 20000)})"
            },
        )
        return _out(res)

    if name == "browser_mouse_click_xy":
        args = {k: v for k, v in args.items() if k != "element"}

    return _out(_call(name, args))


def execute(action: str, args: dict[str, Any]) -> str:
    """Run an action the user just approved (called by the brain after "yes")."""
    res = _do(action, args)
    if isinstance(res, dict):
        return "Done. " + str(res.get("untrusted_text", ""))[:1500]
    return str(res)
