---
trigger: always_on
description: "High-speed, zero-CDP execution rules whenever using the human-computer-use MCP server for desktop or creator-platform tasks."
---

# Global `human-computer-use` Speed & Stealth Rules (v2.4+)

Whenever a task involves operating the user's real Linux X11 desktop, daily Chrome browser, local GUI apps (WPS, WeChat, etc.), or risk-controlled creator platforms (抖音, 小红书, 快手, B站, 视频号, X, YouTube) via the **`human-computer-use`** MCP server:

1. **Read the Skill & Tool Schema First**: Before calling any `human-computer-use` tool, read `~/.gemini/config/skills/human-computer-use/SKILL.md` and `~/.gemini/antigravity/mcp/human-computer-use/jev_autopilot.json` (or `run_smart_flow.json`).
2. **LET JEV DRIVE NAVIGATION LOCALLY (`jev_autopilot` / `autonomous_goal`)**:
   - **NEVER** execute a slow `screenshot -> 1 click -> screenshot` loop or guess unfamiliar menu/button names (`笔记数据` vs `内容分析`, `导出数据` vs `下载表格`).
   - When navigating creator dashboards or exporting analytics data, use **`jev_autopilot(goal="...")`** or `{"action": "autonomous_goal", "goal": "..."}` inside **`run_smart_flow`**. JEV (`jev-1.14.0` `choice + box`) autonomously inspects the screen every ~0.6s locally, clicks menus/sub-tabs/export buttons, auto-confirms OS GTK `保存(S)` file dialogs (returning `downloaded_files` in `~/下载`), and stops automatically at `goal_complete` with **zero** intermediate main-LLM turns!
   - When filling known forms/uploads, batch the entire flow into **ONE `run_smart_flow` call** (add `"optional": true` on steps that might not exist on every tab).
3. **Fast Creator Data Reading**:
   - If `jev_autopilot` / `run_smart_flow` returns `downloaded_files` (`.csv` / `.xlsx` in `~/下载`), parse those files directly via Python/shell in <0.2s instead of visually reading screenshots!
   - Otherwise, read metrics from the single final `detail="high"` screenshot returned when `goal_complete` is reached.
4. **Anti-Risk-Control & Safety**:
   - Never attach CDP / `chrome-devtools` or Antigravity's built-in `browser` subagent to risk-controlled creator accounts; use `human-computer-use` on the user's daily logged-in Chrome (pass `window_id` or `window_title` when multiple Chrome windows are open).
   - Never attempt to solve or drag CAPTCHAs/sliders (halt and ask the user), and stop before clicking final "Publish / Pay / Delete" buttons unless explicitly instructed.
