---
trigger: always_on
description: "High-speed, zero-CDP execution rules whenever using the human-computer-use MCP server for desktop or creator-platform tasks."
---

# Global `human-computer-use` Speed & Stealth Rules (v2.8+)

Whenever a task involves operating the user's real Linux X11 desktop, daily Chrome browser, local GUI apps (WPS, WeChat, etc.), or risk-controlled creator platforms (抖音, 小红书, 快手, B站, 视频号, X, YouTube) via the **`human-computer-use`** MCP server:

1. **Read the Skill & Minimal Schemas First (Do NOT Read All 21 JSON Schemas!)**:
   - Read `~/.gemini/config/skills/human-computer-use/SKILL.md` (which embeds the complete `run_smart_flow` step cheat sheet & 5-platform publishing pitfall guide) and **only the 1–3 tool schemas you actually call** in `~/.gemini/antigravity/mcp/human-computer-use/` (typically just `list_windows.json` and `run_smart_flow.json`, plus `click_element.json` or `jev_autopilot.json` if needed).
2. **ISOLATE MULTI-PLATFORM PUBLISHING IN A CLEAN-CONTEXT `self` SUBAGENT**:
   - If the current conversation already carries heavy prior history (e.g. after coding, rendering, or QA-ing a video) and you need to execute multi-platform publishing (3–5 platforms), **delegate the desktop publishing run to `invoke_subagent(TypeName="self", Role="Multi-Platform Publisher", ...)`** with the staged file paths, `publish.md` texts/hashtags, and target schedule times! A clean `~20k`-token subagent decides 5–8x faster per turn than a `300k–500k`-token main conversation and avoids mid-flow context auto-compaction.
3. **BATCH MULTI-STEP PLAYBOOKS IN ONE `run_smart_flow` CALL (STOP SINGLE-STEP `extract_screen_map` PING-PONG!)**:
   - Sending screenshots or bouncing single-step `extract_screen_map -> think -> click_element` back to the main LLM costs `30–60s` per step! Always set `screenshot_after=false` on `run_smart_flow` / `click_element` / `jev_autopilot`.
   - Chain 6–12 semantic steps (`locate_and_click`, `locate_and_fill`, `locate_and_hover`, `wait_until_text`, `scroll_to_text`) into **ONE `run_smart_flow(screenshot_after=false)` call**! Under the hood, `locate_and_click` / `locate_and_fill` run local `RapidOCR` + L1 pure-text `gemini-decision-2` (~100ms, **0 image upload**), auto-escalate unlabeled icons/blank inputs to L2 `15x15` visual grid grounding, and auto-heal transient loading/popups locally!
   - Use **`wait_until_text`** (local RapidOCR polling, 0 API calls, 0 LLM turns) while videos upload, and **`scroll_to_text`** (~1.5s) to scroll long forms or time-picker drums (`"18"`, `"07"`).
   - Use **`hover_element` / `locate_and_hover`** for hover-triggered cover buttons (小红书/快手), and pass **`site="channels"`** on 视频号 so `#话题` uses `space` confirmation with **strictly 1 space between adjacent hashtags** and zero newlines (`site="bilibili"` + `prefix_hash=false` for B站 10-tag Return pills).
4. **LET HYBRID GEMINI DECISION 2 + SCREEN DOM DRIVE NAVIGATION & FAST DATA READING**:
   - For unfamiliar analytics menus, use **`jev_autopilot(goal="...", screenshot_after=false)`** or `{"action": "autonomous_goal", ...}` inside `run_smart_flow`. Parse `downloaded_files` (`~/下载/*.csv` / `*.xlsx`) via Python first (<0.2s), else read `screen_map_rows` / `rows_view` in pure text.
5. **Isolated Background Desktop (`:99`), Multi-Conversation Concurrency & Anti-Risk-Control**:
   - By default `human-computer-use` operates inside an isolated background `2560x1600x24` TigerVNC X11 desktop (`DISPLAY=:99`, `~/.config/google-chrome-agent` with real NVIDIA RTX GPU Vulkan WebGL) so it **never** steals the user's physical mouse, window focus, or clipboard on `DISPLAY=:1` (and auto-wakes `:99` on first tool call).
   - **Multi-Conversation Safe**: Multiple Antigravity conversations can run `human-computer-use` concurrently! Each actuation turn acquires a cross-process `flock` per `DISPLAY` (and yields the lock automatically during `wait_until_text` upload sleeps), automatically opens an isolated `--new-window` when another live conversation already claims the open Chrome window, and re-focuses each conversation's pinned `window_id` on every turn.
   - Call `switch_display("host")` **only** when the user explicitly asks to operate an already-open window on their main desktop (`:1`), and call `switch_display("virtual")` afterwards to return to `:99`.
   - Never attach CDP / `chrome-devtools` or Antigravity's built-in `browser` subagent to risk-controlled creator accounts. When a platform on `:99` needs QR login or CAPTCHA handling, halt and tell the user to run `/path/to/HumanComputerUse/scripts/agent_desktop.sh view` to pop up the `:99` preview window and complete it manually. Stop before clicking final "Publish / Pay / Delete" buttons unless explicitly instructed.
