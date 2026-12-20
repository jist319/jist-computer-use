# JistComputerUse Roadmap

## Completed Milestones

### v3.0.0 — Cross-Platform (Linux · Windows · macOS) & Universal All-Agent Engine
- **Native 3-OS Backends (`jist_computer_use/backends/`)**: Added pure-`ctypes` Win32 `SendInput` backend (`windows_win32.py` with Per-Monitor DPI Awareness V2, Win32 clipboard, and `#32770` safe file dialog control) and macOS Quartz `CGEvent` backend (`macos_quartz.py` with Retina `2x` backing-scale reconciliation, automatic `Ctrl -> Command` shortcut translation, `NSOpenPanel` `Cmd+Shift+G` safe file chooser, and Accessibility/Screen Recording permission diagnostics) alongside Linux X11 `XTEST`.
- **3-OS Isolated Background Desktops (`isolated_desktop.py`)**: Extended Linux `TigerVNC (:99)` zero-cursor-conflict background execution to Windows Multi-Session Loopback RDP (`scripts/agent_desktop_windows.ps1`) and macOS Secondary-User Screen Sharing VNC (`scripts/agent_desktop_macos.sh`), paired with an HTML5 Canvas Live PiP Monitor & Interactive Takeover UI (`/monitor`).
- **Universal Multi-Agent Integration (`installer.py`, `cli.py`, `http_server.py`)**: Added `jcu install` auto-configuring 9 major AI Agents (Antigravity, Claude Code, Claude Desktop, OpenAI Codex CLI, Cursor, Windsurf, Gemini CLI, VS Code Copilot, Cline/Roo Code), MCP protocol-embedded `Prompts` & `Resources`, full `jcu` CLI subcommands (`map`, `click`, `flow`, `autopilot`, `windows`, `open-tabs`, `desktop`), and `jcu serve` (`Streamable HTTP MCP` + `OpenAPI 3.1 REST`).
- **3-OS GitHub Actions Matrix CI**: Automated verification across `ubuntu-latest`, `windows-latest`, and `macos-latest`.

### v2.5.1 — Horizontal Nav/Menu Auto-Splitting, Card Offsets & Zero-Cold-Start ONNX Prewarm
- Added `expand_compound_horizontal_items` in `screen_dom.py` to automatically split compact `|`-separated nav bars (e.g. `new | past | ask | show | jobs`), merged Chrome tabs (`TabA×|TabB`), and desktop/Google Docs menu bars (`文件 / 编辑 / 查看 / 插入 / 格式 / 工具...`) into individually clickable `[#ID]` sub-boxes.
- Added `offset_x` / `offset_y` to `click_element` (and `run_smart_flow` / `run_batch`) for one-shot clicking of thumbnail/icon cards positioned adjacent to their text captions, plus non-blocking background ONNX `RapidOCR` pre-warming on MCP server startup.

### v2.5.0 — Local ONNX Screen DOM (`RapidOCR`) + Hybrid JEV `choice + box` Universal Acceleration
- Built `jist_computer_use/screen_dom.py` (`get_screen_map` & `click_element` MCP tools, plus `extract_screen_map` / `click_element` / `fill_element` inside `run_smart_flow` & `run_batch`), converting live `2560x1600` X11 screens into row-aligned `[#1]..[#N]` structured text & data tables in ~0.5s locally via ONNX `RapidOCR` (stdout-guarded for MCP `stdio` safety).
- Eliminated `30–90s` main-LLM screenshot reasoning turns when reading creator analytics tables or navigating desktop/web UIs (`screenshot_after=False` default on `click_element` and `jev_autopilot`, returning `screen_map_rows` in pure text).
- Fused `RapidOCR` `[#ID]` candidates directly into `JevClient.decide_autonomous_step` (`dom_pick` `choice`) and `select_element_from_dom` so labeled UI clicks use pixel-exact OCR bounding boxes while unlabeled icons seamlessly fall back to JEV vision `box` + Pass-2 zoom refinement.

### v2.4.0 — JEV Autonomous `choice + box` Autopilot & Creator Export Resilience
- Added `decide_autonomous_step` (`choice + box` speculative fan-out) and `jev_autopilot` / `autonomous_goal` loop so JEV drives unfamiliar multi-step menus (`内容分析` / `单篇视频` / `下载表格`) locally at ~0.6s/step with zero mid-flow bounces back to the main LLM.
- Upgraded `inspect_desktop_frame` to functional synonym matching by default (`笔记数据` <-> `内容分析`, `导出数据` <-> `下载表格`).
- Added automatic OS GTK file-save dialog confirmation (`保存(S)` -> `Return` + `~/下载` file detection), dual-Chrome window focus locking in `open_chrome_tabs`, and `"optional": true` step continuation.

### v2.3.0 — Deep Human Kinematics & Physiological Timing (`human_kinematics.py`)
- **2D Truncated-Gaussian Box Landing**: Eliminated exact geometric-center pixel hits inside JEV & `SiteMemory` bounding boxes (with natural left-of-center targeting on wide horizontal input bars).
- **Staggered Native X11 `XTEST` Shortcut Chords**: Replaced `0ms` instantaneous `xdotool` chords (`Ctrl+V`, `Ctrl+A`, `Ctrl+L`, `Ctrl+1..9`) with physical staggered modifier lead-in, key dwell, and trailing modifier release over `XTEST`.
- **Log-Normal Physiological Timing**: Upgraded aim settle, button press dwell, `#hashtag` popup waits, and inter-step visual saccade pauses to right-skewed log-normal distributions.
- **Multi-Stroke Inertial Wheel Scrolling**: Added finger-flick acceleration, frictional tail damping, and multi-stroke finger-lift pauses for long scrolls.

### v2.2.0 — TypeSafe JEV (`jev-1.14.0`) Zero-CDP Vision Closed-Loop Engine
- Integrated TypeSafe JEV (`POST https://api.typesafe.ai/v1/systemone`, `jev-1.14.0`) directly inside `jist_computer_use/jev_client.py` over pure X11 screenshots (zero Chrome extension, zero `chrome.debugger` CDP).
- Implemented `noul + box` parallel multi-target localization, `[280..1568]` auto-resize/padding compliance, Pass-2 native `2560x1600` crop zoom refinement for small UI targets, automatic CAPTCHA/login-wall detection, and `SiteMemoryStore` (`logs/site_memory.json`).
- Built `jist_computer_use/smart_flow.py` (`run_smart_flow` & `jev_inspect` MCP tools) enabling single-turn System-2 semantic dispatch + local System-1 JEV + physical human-trajectory execution (including single-screenshot multi-field form batching and final-publish guardrails).
- Added `scripts/test_jev_vision.py` live visual benchmark with bounding-box preview generation.

### v2.0.0 — High-Speed X11 XTEST & Batch Engine
- Replaced per-step `PyAutoGUI` blocking calls with direct `python-xlib` (`XTEST`) monotonic clock pacing over biomechanical human trajectory curves, reducing cross-screen human strokes to `0.20s~0.42s`.
- Added `run_batch` single-turn macro execution, `select_file_dialog` (`Ctrl+L` 1-second GTK file selection), `open_chrome_tabs` / `switch_chrome_tab`, `add_hashtags`, and `1280x800` smart coordinate scaling.

### v2.1.0 — Modular Engineering, Dual Logging & Safety Hardening
- Refactored monolithic `server.py` into modular `jist_computer_use/` package (`config`, `logger`, `x11_driver`, `desktop_ops`, `batch`, `mcp_server`).
- Added dual rotating logging (`logs/server.log` + structured `logs/actions.jsonl`) tracking `idle_gap_ms` (LLM vision/thinking gap vs. local X11 execution ms) and automatic failure snapshots (`logs/error_shots/`).
- Hardened `select_file_dialog` against sending `Ctrl+L` when no dialog opened (preventing Chrome URL-bar overwrite) and added X11 Display auto-reconnect + `"drag"` support in `run_batch`.
- Added `get_diagnostics` MCP tool, `scripts/doctor.py`, `scripts/log_report.py`, `AGENTS.md`, and `tests/` unit test suite.

---

## Next Milestone (v2.2.0) — Reducing 5-Platform Video Publishing from ~1 Hour to ~2 Minutes

`logs/actions.jsonl` telemetry (`idle_gap_ms`) targets the primary remaining bottleneck: **70–80 sequential multimodal LLM vision reasoning turns (`20–45s` per screenshot)**.

Two candidate acceleration tracks (can be implemented independently or combined):

1. **Track B (Zero-CDP Deterministic Platform Workflows in `jist_computer_use`)**:
   - Record successful coordinate & action traces from `logs/actions.jsonl` on fixed `2560x1600` maximized Chrome for each creator studio (Douyin, Xiaohongshu, Bilibili, WeChat Channels, Kuaishou).
   - Add configurable platform workflow presets (`workflows/*.json`) executed locally in one MCP call (`prepare_platform_uploads`): parallel tab open -> 1s video attach -> title/body/`#hashtags` fill -> single final verification screenshot, leaving the final "Publish" click to the user.
2. **Track A (Fast Element-Level System-One Decision Loop via TypeSafe JEV)**:
   - Evaluate pairing [`legostin/jev-mcp`](https://github.com/legostin/jev-mcp) (`100–300ms` per UI decision with Site Memory) for dynamic popups/layout shifts where `chrome.debugger` attachment is acceptable.
