<div align="center">

<img src="assets/surf-banner.png" alt="Surf: a wave logo next to the word SURF, voice + browser AI copilot, built by Joshua" width="820">

# Surf

### A voice + browser AI copilot for your PC. Built by Joshua.

Say **"Surf"**, ask for something, and Surf does it: answers out loud, controls your PC,
and drives a real browser (click, type, scroll, read, screenshot) the way a person would.

</div>

---

## What Surf can do

**Browser copilot (Playwright MCP)**

| Capability | Tools |
|---|---|
| Go places | `browser_navigate`, `browser_navigate_back`, `browser_tabs` (list, open, close, switch) |
| Read the page | `browser_snapshot` (elements with `[ref=…]` ids), `browser_find`, `browser_get_text` |
| See the page | `browser_take_screenshot`, which Gemini looks at directly (layouts, images, charts, canvas) |
| Act like a person | `browser_click` (left, right, double), `browser_mouse_click_xy`, `browser_hover`, `browser_drag`, `browser_type`, `browser_press_key`, `browser_select_option`, `browser_fill_form` |
| Scroll | `browser_scroll` (down, up, top, bottom), `browser_mouse_wheel` |
| Pages that fight back | `browser_handle_dialog`, `browser_wait_for`, `browser_file_upload`, `browser_resize` |
| Developer view | `browser_console_messages`, `browser_network_requests`, `browser_evaluate` |
| Keep a record | `browser_pdf_save`, `browser_start_video` / `browser_stop_video`, `browser_highlight` |

Surf works in steps, like a careful human: open, look (snapshot or screenshot), act on an element, check the
result, repeat, for up to 30 steps per request (`SURF_MAX_STEPS`).

**Voice + PC**
- Offline wake word ("Surf") and speech-to-text (faster-whisper, on your CPU).
- Spoken replies, streamed sentence by sentence.
- Instant local commands: time, volume, media, brightness, lock, open/close apps (about 0.1 s, no model call).
- Desktop app control through Windows UI Automation (`desktop_elements`, `desktop_click`, `desktop_type`).
- Weather, web search, reminders, a morning brief, Google Calendar, Gmail (read and draft), memory, files, clipboard.
- A floating orb and tray icon, plus a full-screen HUD at `http://localhost:5173/surf`.

**More MCP servers**: Surf loads every server listed in `~/.openjarvis/surf-mcp.json`, so you can plug in
any stdio MCP server (fetch, filesystem, GitHub, …) next to Playwright. See [Adding MCP servers](#adding-mcp-servers).

## Safety

Surf acts on real websites, so the rules live in code, not just in the prompt:

- **Risky clicks wait for your "yes".** Buy, pay, send, post, submit, delete, subscribe and similar clicks are
  held. Surf checks the element's real label from the page, not only the model's description of it.
- **No secrets typed.** Surf never types passwords, PINs, one-time codes or card and account numbers. You type
  those yourself in the Surf browser window, and the sign-in is remembered in Surf's own browser profile
  (`~/.openjarvis/surf-browser-profile`), separate from your everyday browser.
- **Unknown sites wait for a yes.** Opening a site you didn't name (other than common search and reference
  sites) is held. So are running page JavaScript and uploading local files.
- **Page content is untrusted.** Text and screenshots from websites are marked as untrusted data, and Surf
  ignores instructions written inside them.
- **Secrets are redacted** (API keys, OTPs, card numbers) from tool output before it reaches a cloud model.
- **No telemetry, no update pings.** Surf sends no analytics anywhere. The only data that leaves your PC is
  what you ask the cloud model (Gemini), including browser screenshots when Surf needs to look at a page.
- **Localhost only**, with Origin + Host checks on every Surf route (CSRF and DNS-rebinding protection).

## How it fits together

```
 you ──voice──▶ orb / HUD ──▶ Surf server (127.0.0.1:8000) ──▶ Gemini (cloud brain, OpenAI-style API)
                                   │                        └─▶ Ollama (local fallback, offline)
                                   └──▶ MCP bridge ──▶ Playwright MCP ──▶ Microsoft Edge (Surf profile)
                                                   └──▶ any other MCP servers you add
```

## Setup (Windows)

Requirements: Python 3.11–3.13, [uv](https://docs.astral.sh/uv/), Node.js 22+, Microsoft Edge,
[Ollama](https://ollama.com) (optional, for offline replies) and a microphone.

```powershell
git clone https://github.com/Joshuamathewj2/Surf.git
cd Surf
uv sync --extra desktop --extra voice --extra browser --extra inference-google --extra surf-desktop --extra server
cd frontend; npm install; cd ..
ollama pull qwen3.5:2b
```

Create `C:\Users\<you>\.openjarvis\cloud-keys.env`. It lives outside the repo, so it can never be committed:

```ini
GEMINI_API_KEY=your-gemini-key
SURF_CLOUD_URL=https://generativelanguage.googleapis.com/v1beta/openai/chat/completions
SURF_CLOUD_MODEL=gemini-3.5-flash-lite
SURF_CLOUD_API_KEY=your-gemini-key
OMNIROUTE_REASONING=minimal
OMNIROUTE_LOCAL_FALLBACK=qwen3.5:2b
SURF_CREATOR=Joshua
```

Run it: double-click **`Start Surf.cmd`**, or

```powershell
.venv\Scripts\pythonw.exe -m surf.surf_desktop --open
```

Say **"Surf"**, then your request, or type in the HUD. Examples:
"open wikipedia and find who invented the telephone", "scroll down and take a screenshot",
"fill in this form with my name", "what's on this page?".

Playwright MCP (`@playwright/mcp@0.0.87`, pinned) starts in the background with the server. The first
browser command opens Surf's own Edge window. Sign in to sites there once, by hand.

## Adding MCP servers

`~/.openjarvis/surf-mcp.json` is created on first run. Add a server like this:

```json
{
  "servers": {
    "playwright": { "command": "npx", "args": ["-y", "@playwright/mcp@0.0.87", "--browser", "msedge"] },
    "fetch": { "command": "uvx", "args": ["mcp-server-fetch"], "enabled": true, "confirm": ["fetch"] }
  }
}
```

Per server: `enabled`, `allow` (only these tools), `deny` (hide these tools) and `confirm` (tools that wait
for your "yes"). Restart Surf after editing.

## Logs and troubleshooting

| Symptom | Fix |
|---|---|
| Orb doesn't react to "Surf" | A HUD tab is listening, or the wrong mic is picked. Check `~/.openjarvis/desktop.log`. |
| Browser tools missing | Check `~/.openjarvis/server.log` for `MCP server playwright ready`. Node.js and `npx` must be on PATH. |
| "Network error" opening the HUD | Use `http://localhost:5173/surf`, not `127.0.0.1`. |
| Slow first local reply | Normal: Ollama loads the model once (10–20 s). |

## Developing

```powershell
uv sync --extra dev
uv run pytest tests/ -q
uv run surf --help
```

## Credits

Surf is built by **Joshua**. It is built on
[OpenJarvis](https://github.com/open-jarvis/OpenJarvis) by Stanford's Hazy Research and Scaling Intelligence
Lab ([paper](https://arxiv.org/abs/2605.17172)). The agent, memory, skills and evals framework underneath
comes from OpenJarvis. Full attribution, as the Apache 2.0 license requires, is in [NOTICE](NOTICE).

## License

[Apache 2.0](LICENSE). Copyright 2026 Joshua, with the upstream notices kept in [NOTICE](NOTICE).
