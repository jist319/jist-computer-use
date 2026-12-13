---
trigger: always_on
description: "High-speed, zero-CDP execution rules whenever using the human-computer-use MCP server for desktop or creator-platform tasks."
---

# Global `human-computer-use` Speed & Stealth Rules (v2.5+)

Whenever a task involves operating the user's real Linux X11 desktop, daily Chrome browser, local GUI apps (WPS, WeChat, etc.), or risk-controlled creator platforms (抖音, 小红书, 快手, B站, 视频号, X, YouTube) via the **`human-computer-use`** MCP server:

1. **Read the Skill & Tool Schema First**: Before calling any `human-computer-use` tool, read `~/.gemini/config/skills/human-computer-use/SKILL.md` and the relevant schema in `~/.gemini/antigravity/mcp/human-computer-use/` (`get_screen_map.json`, `click_element.json`, `jev_autopilot.json`, or `run_smart_flow.json`).
2. **PREFER PURE-TEXT SCREEN DOM OVER SCREENSHOTS (`get_screen_map` + `click_element`, ~0.5s, ZERO IMAGE WAIT)**:
   - Sending screenshots back to the main LLM costs `30–90s` per turn and bloats context! **NEVER** run a `screenshot -> 1 click -> screenshot` loop for text-bearing web/desktop UIs.
   - Use **`get_screen_map()`** (or `{"action": "extract_screen_map"}` in `run_smart_flow` with `screenshot_after=false`) to convert the live `2560x1600` X11 screen into a row-aligned `[#ID]` text & table map via local ONNX `RapidOCR` (~0.5s), then click/fill exact controls via **`click_element(element_id=...)`** (`screenshot_after=false`, `refresh_map_after=true`) using `HumanMoveMouse`.
3. **LET HYBRID JEV + SCREEN DOM DRIVE MULTI-STEP NAVIGATION (`jev_autopilot` / `run_smart_flow`)**:
   - When navigating unfamiliar creator menus (`笔记数据` vs `内容分析`, `导出数据` vs `下载表格`), use **`jev_autopilot(goal="...", screenshot_after=false)`** or `{"action": "autonomous_goal", "goal": "..."}` inside **`run_smart_flow`**. Hybrid Screen DOM + JEV (`jev-1.14.0` `choice + box`) clicks menus/sub-tabs/export buttons locally at ~0.8s/step, auto-confirms OS GTK `保存(S)` dialogs (`downloaded_files` in `~/下载`), and returns `screen_map_rows` in pure text!
   - When filling known forms/uploads, batch the entire flow into **ONE `run_smart_flow` call** (use `"optional": true` on steps that might not appear on every tab).
4. **Fast Creator Data Reading**:
   - First check `downloaded_files` (`.csv` / `.xlsx` in `~/下载`) and parse directly via Python/shell in <0.2s.
   - Otherwise read metrics directly from `screen_map_rows` / `get_screen_map().rows_view` in pure text! Reserve `screenshot()` only for purely graphical/non-text views (charts, images, canvases).
5. **Anti-Risk-Control & Safety**:
   - Never attach CDP / `chrome-devtools` or Antigravity's built-in `browser` subagent to risk-controlled creator accounts; use `human-computer-use` on the user's daily logged-in Chrome (pass `window_id` from `list_windows` when multiple Chrome windows are open).
   - Never attempt to solve or drag CAPTCHAs/sliders (halt and ask the user), and stop before clicking final "Publish / Pay / Delete" buttons unless explicitly instructed.
