---
trigger: always_on
description: "High-speed, zero-CDP execution rules whenever using the human-computer-use MCP server for desktop or creator-platform tasks."
---

# Global `human-computer-use` Speed & Stealth Rules

Whenever a task involves operating the user's real Linux X11 desktop, daily Chrome browser, local GUI apps (WPS, WeChat, etc.), or risk-controlled creator platforms (抖音, 小红书, 快手, B站, 视频号, X, YouTube) via the **`human-computer-use`** MCP server:

1. **Read the Skill First**: Before calling any `human-computer-use` tool, read `~/.gemini/config/skills/human-computer-use/SKILL.md` and `~/.gemini/antigravity/mcp/human-computer-use/run_smart_flow.json`.
2. **FORBID Step-by-Step Pixel Guessing Loops**:
   - **NEVER** execute a slow `screenshot -> 1 click -> screenshot -> 1 click` loop or guess collapsed sidebar icon pixels by eye (each round-trip wastes 30–85 seconds of LLM reasoning).
   - **ALWAYS** dispatch multi-step UI navigation, popup dismissal, file uploads, and form fills in **ONE single `run_smart_flow` call**, which uses TypeSafe JEV (`jev-1.14.0`) locally (~0.5s/target) + `HumanMoveMouse` physical trajectories with zero intermediate LLM waits.
3. **Fast Creator Data Pulling (拉取平台数据)**:
   - Jump directly to target creator analytics URLs in parallel via `open_chrome_tabs` (or `run_smart_flow`) instead of hunting through home-page menus step by step.
   - Use `run_smart_flow` (`locate_and_click` / `wait_until`) to switch tabs or expand tabs/sub-menus semantically via JEV, then take **one** `detail="high"` screenshot on the loaded analytics table so numbers are crystal clear on the first read.
4. **Anti-Risk-Control & Safety**:
   - Never attach CDP / `chrome-devtools` or Antigravity's built-in `browser` subagent to the user's risk-controlled creator accounts; use `human-computer-use` on the user's daily logged-in Chrome.
   - Never attempt to solve or drag CAPTCHAs/sliders (halt and ask the user), and stop before clicking final "Publish / Pay / Delete" buttons unless explicitly instructed.
