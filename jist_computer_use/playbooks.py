"""Built-in cross-platform playbooks served via MCP Resources, MCP Prompts, and `jcu install`."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

UNIVERSAL_RULE_MD = """# `jist-computer-use` (JistComputerUse v3.0) Universal High-Speed & Stealth Rules

Whenever operating the desktop, Chrome browser, native GUI apps, or creator platforms (抖音, 小红书, 快手, B站, 视频号, X, YouTube) via **`jist-computer-use`** across **Linux, Windows, or macOS**:

0. **First-Run Onboarding & Missing `GEMINI_API_KEY` / Permission Auto-Guidance (IMPORTANT)**:
   - When `get_diagnostics`, `run_smart_flow`, `jev_inspect`, or `jev_autopilot` reports `GEMINI_API_KEY is not configured` (`api_key_configured: false`):
     1) **Proactively guide the user in friendly plain language**: explain that `JistComputerUse` uses `GEMINI_API_KEY` to drive `gemini-decision-2` (L1 pure-text + L2 `15x15` visual grid reflex grounding, ~100ms, zero output tokens);
     2) Give them the direct key creation URL: https://aistudio.google.com/apikey ;
     3) Ask them to paste the key in chat (or save `GEMINI_API_KEY=<key>` into `.env`) and offer to write it into `.env` for them — **`.env` hot-reloads dynamically with ZERO MCP restart required!**
     4) Let them know pure-local `get_screen_map()` + `click_element()` (local ONNX `RapidOCR`) works 100% offline even before configuring an API key.
   - On **macOS**, if `macos_permissions.accessibility` or `screen_recording` is `false`, guide the user to grant **Accessibility (辅助功能)** and **Screen Recording (屏幕录制)** to their Terminal / Agent IDE in `System Settings -> Privacy & Security`.

1. **Batch 6-12 Semantic Steps in ONE `run_smart_flow(screenshot_after=false)` Call**:
   - Do NOT bounce single-step `screenshot -> think -> click` across 10 LLM turns (`30-60s/step`).
   - Chain `locate_and_click`, `locate_and_fill`, `locate_and_hover`, `wait_until_text`, and `scroll_to_text` in ONE `run_smart_flow(screenshot_after=false)` call!
   - Under the hood, `locate_and_click` / `locate_and_fill` run local ONNX `RapidOCR` + L1 pure-text `gemini-decision-2` (~100ms, **0 image upload**), auto-escalate unlabeled icons/switches/blank inputs to L2 `15x15` visual grid grounding, and auto-heal transient loading spinners or popups locally.
2. **Use Local Zero-Token Loops for Uploads & Scroll Wheels**:
   - Video/file upload waits -> `{"action": "wait_until_text", "any_of": ["重新上传", "上传完成", "更换视频"], "timeout_ms": 45000}` (0 API calls, 0 LLM turns).
   - Long forms & time-picker wheels -> `{"action": "scroll_to_text", "text": "18", "exact": true, "then_click": true}`.
   - File selection dialogs -> ALWAYS use `then_select_file` / `select_file_dialog` (guarded native 1-second path paste: Linux GTK `Ctrl+L`, Windows `#32770` `Alt+N`, macOS `NSOpenPanel` `Cmd+Shift+G`).
3. **Pure-Text Screen DOM (`get_screen_map` -> `click_element`) & Autonomous Export (`jev_autopilot`)**:
   - Read tables and metrics via `get_screen_map()` (~0.5s, 0 image tokens) instead of `screenshot()`.
   - Use `jev_autopilot(goal="...", screenshot_after=false)` for unfamiliar analytics menus and automatic `.csv`/`.xlsx` save-dialog confirmation.
4. **Single-Window Clean-Tab Chrome Reuse & Background Desktop Isolation**:
   - Pass `profile="<profile name or directory>"` to `open_chrome_tabs(..., screenshot_after=false)` and omit `new_window=true`. Keep each `open_chrome_tabs` batch concise (`<= 4` URLs); on `:99`, `open_chrome_tabs` automatically replaces previous tabs by default (`replace_tabs=false` only when appending), and always close `target="_blank"` popup sub-tabs via `{"action": "close_tab"}` after reading.
   - Shortcuts like `ctrl+v` / `ctrl+a` / `ctrl+w` / `ctrl+1..9` automatically map to `Command` (`⌘`) on macOS.
   - Never solve CAPTCHAs or bypass anti-bot challenges (halt and ask the user to take over via `jcu desktop monitor`). Stop before final "Publish / Pay / Delete" buttons unless explicitly instructed.
"""

CREATOR_PLATFORMS_MD = """# `jist-computer-use` 5-Platform Creator Publishing & Analytics Reference

## 1. Analytics URLs
- 快手: `https://cp.kuaishou.com/statistics/overview`
- B站: `https://member.bilibili.com/platform/data-up/index`
- 小红书: `https://creator.xiaohongshu.com/statistics/account`
- 抖音: `https://creator.douyin.com/creator-micro/data/stats/overview`
- 视频号: `https://channels.weixin.qq.com/platform/statistic/post`

## 2. Platform-Specific Publishing Pitfalls
1. **微信视频号 (`site="channels"`)**:
   - Hashtags MUST confirm with `space` (`confirm_key="space"`, auto-enabled by `site="channels"`) with strictly ONE space between tags and zero newlines.
   - Clicking `上传封面` opens an in-page crop modal first, NOT an OS file dialog — click `上传封面` -> `wait 600ms` -> click the `+` upload box inside the modal with `then_select_file`.
2. **小红书 (`site="xiaohongshu"`) & 快手 (`site="kuaishou"`)**:
   - Cover buttons (`更换封面` / `设置封面`) are hover-revealed: run `locate_and_hover` over the cover thumbnail first.
   - Unlabeled graphical toggles (`原创声明`, `定时发布`): use `locate_and_click(target="原创声明右侧的开关")`.
   - Kuaishou caps at 4 `#hashtags` maximum.
3. **哔哩哔哩 (`site="bilibili"`)**:
   - Focus tag input (`按回车键Enter创建标签`) and run ONE `{"action": "add_hashtags", "site": "bilibili", "prefix_hash": false, "tags": [...]}` step.
4. **抖音 (`site="douyin"`)**:
   - Direct schedule timestamp typing (`YYYY-MM-DD HH:MM`) or `scroll_to_text` on hour/minute drums.
"""


def get_skill_markdown() -> str:
    """Return full `SKILL.md` content (reads repo `customizations/` if available, else built-in bundle)."""
    repo_skill = PROJECT_ROOT / "customizations" / "skills" / "jist-computer-use" / "SKILL.md"
    if repo_skill.is_file():
        try:
            return repo_skill.read_text(encoding="utf-8")
        except OSError:
            pass
    return (
        "---\n"
        "name: jist-computer-use\n"
        "description: High-speed, zero-CDP cross-platform desktop & creator-platform automation via jist-computer-use MCP/CLI.\n"
        "---\n\n"
        + UNIVERSAL_RULE_MD
        + "\n---\n\n"
        + CREATOR_PLATFORMS_MD
    )


def get_rule_markdown() -> str:
    """Return concise always-on rule markdown."""
    repo_rule = PROJECT_ROOT / "customizations" / "rules" / "jist-computer-use.md"
    if repo_rule.is_file():
        try:
            return repo_rule.read_text(encoding="utf-8")
        except OSError:
            pass
    return UNIVERSAL_RULE_MD
