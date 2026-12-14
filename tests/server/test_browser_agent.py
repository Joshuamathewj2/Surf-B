"""Safety gates of Surf's browser copilot (Playwright MCP), tested with a fake server."""

from __future__ import annotations

from typing import Any

import pytest

from surf.server import browser_agent, mcp_bridge

_SNAPSHOT = """### Page
- Page URL: https://shop.test/cart
### Snapshot
```yaml
- textbox "Customer name:" [ref=e5]
- textbox "Password" [ref=e7]
- button "Place order" [ref=e9]
- link "Next page" [ref=e11]
```"""


class _FakeServer:
    """Stands in for mcp_bridge._Server: records calls, returns the snapshot."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.spec: dict[str, Any] = {}
        self.tools = [
            {
                "name": n,
                "description": n,
                "parameters": {"type": "object", "properties": {}},
            }
            for n in (
                "browser_navigate",
                "browser_snapshot",
                "browser_click",
                "browser_type",
                "browser_fill_form",
                "browser_evaluate",
                "browser_file_upload",
                "browser_mouse_wheel",
                "browser_mouse_click_xy",
                "browser_press_key",
                "browser_run_code_unsafe",
            )
        ]

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, args))
        return {"text": _SNAPSHOT, "images": [], "error": False}


@pytest.fixture
def fake(monkeypatch):
    srv = _FakeServer()
    monkeypatch.setattr(mcp_bridge, "_SERVERS", {"playwright": srv})
    monkeypatch.setattr(browser_agent, "_last_page", _SNAPSHOT)
    return srv


def _names(srv: _FakeServer) -> list[str]:
    return [c[0] for c in srv.calls]


def test_unsafe_tools_are_not_exposed(fake):
    names = {d["function"]["name"] for d in browser_agent.tools()}
    assert "browser_run_code_unsafe" not in names
    assert {"browser_click", "browser_scroll", "browser_get_text"} <= names
    assert "browser_click" in browser_agent.NAMES


def test_risky_click_is_held_even_without_a_description(fake):
    out = browser_agent.run("browser_click", {"target": "e9"}, "buy it")
    assert isinstance(out, dict) and "confirm" in out
    assert "Place order" in out["confirm"]
    assert fake.calls == []  # nothing clicked yet


def test_safe_click_runs(fake):
    out = browser_agent.run("browser_click", {"target": "e11"}, "next page")
    assert "untrusted_text" in out
    assert _names(fake) == ["browser_click"]


def test_ref_written_as_bracket_is_normalised(fake):
    browser_agent.run("browser_click", {"target": "[ref=e11]"}, "")
    assert fake.calls[0][1]["target"] == "e11"


def test_xy_click_needs_a_label_and_is_gated(fake):
    decl = next(
        d
        for d in browser_agent.tools()
        if d["function"]["name"] == "browser_mouse_click_xy"
    )
    assert "element" in decl["function"]["parameters"]["required"]
    out = browser_agent.run(
        "browser_mouse_click_xy", {"x": 5, "y": 5, "element": "Pay now"}, ""
    )
    assert "confirm" in out
    browser_agent.run("browser_mouse_click_xy", {"x": 5, "y": 5, "element": "Menu"}, "")
    assert fake.calls == [("browser_mouse_click_xy", {"x": 5, "y": 5})]


def test_never_types_into_password_fields(fake):
    out = browser_agent.run("browser_type", {"target": "e7", "text": "hunter2"}, "")
    assert isinstance(out, str) and "don't type passwords" in out
    out = browser_agent.run(
        "browser_fill_form",
        {
            "fields": [
                {
                    "name": "Card",
                    "type": "textbox",
                    "target": "e5",
                    "value": "4111 1111 1111 1111",
                }
            ]
        },
        "",
    )
    assert isinstance(out, str)
    assert fake.calls == []


def test_types_into_normal_fields(fake):
    browser_agent.run("browser_type", {"target": "e5", "text": "Joshua"}, "")
    assert _names(fake) == ["browser_type"]


def test_unnamed_site_is_held_named_site_opens(fake):
    out = browser_agent.run(
        "browser_navigate", {"url": "evil.test/steal"}, "open my email"
    )
    assert "confirm" in out
    browser_agent.run(
        "browser_navigate", {"url": "httpbin.org/forms/post"}, "open httpbin.org"
    )
    browser_agent.run(
        "browser_navigate", {"url": "https://www.google.com/search?q=x"}, "search x"
    )
    assert _names(fake) == ["browser_navigate", "browser_navigate"]


def test_javascript_and_uploads_are_held(fake):
    assert "confirm" in browser_agent.run(
        "browser_evaluate", {"function": "() => 1"}, ""
    )
    assert "confirm" in browser_agent.run(
        "browser_file_upload", {"paths": ["C:/x.txt"]}, ""
    )
    assert fake.calls == []


def test_scroll_uses_the_mouse_wheel_then_reads_the_page(fake):
    browser_agent.run("browser_scroll", {"direction": "down", "amount": 2}, "")
    assert fake.calls[0] == ("browser_mouse_wheel", {"deltaX": 0, "deltaY": 1400.0})
    assert fake.calls[1][0] == "browser_snapshot"


def test_approved_action_runs_through_execute(fake):
    held = browser_agent.run("browser_click", {"target": "e9"}, "")
    reply = browser_agent.execute(held["action"], held["args"])
    assert reply.startswith("Done.")
    assert _names(fake) == ["browser_click"]


def test_normalise_inlines_snapshot_file_and_keeps_images(tmp_path):
    snap = tmp_path / "page.yml"
    snap.write_text('- button "Go" [ref=e1]', encoding="utf-8")
    res = mcp_bridge.normalise(
        {
            "content": [
                {"type": "text", "text": f"### Page\n- [Snapshot]({snap})"},
                {"type": "image", "mimeType": "image/png", "data": "AAAA"},
            ]
        }
    )
    assert "[ref=e1]" in res["text"] and res["images"] == [("image/png", "AAAA")]


def test_schema_cleaned_for_gemini():
    cleaned = mcp_bridge._clean_schema(
        {
            "$schema": "x",
            "type": "object",
            "additionalProperties": False,
            "properties": {"a": {"type": "number", "default": 0}},
        }
    )
    assert cleaned == {"type": "object", "properties": {"a": {"type": "number"}}}
