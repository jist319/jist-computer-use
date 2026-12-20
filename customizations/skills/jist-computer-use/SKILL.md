---
name: jist-computer-use
description: >-
  High-speed, zero-CDP desktop and creator-platform automation via the
  jist-computer-use (JistComputerUse) MCP server (Local ONNX RapidOCR Screen DOM + Gemini Decision 2
  L1 pure-text / L2 15x15 visual grid autopilot + native human-kinematics physical X11 trajectories). MUST read
  before calling any jist-computer-use MCP tool, pulling creator analytics/platform
  data (抖音, 小红书, 快手, B站, 视频号, X, YouTube), publishing videos/posts, or
  operating local Linux X11 GUI apps (Chrome, WPS, WeChat).
---

# `jist-computer-use` (JistComputerUse) High-Speed Playbook (v3.0+)

> [!TIP]
> **First-Run Onboarding Auto-Guidance (For AI Agents)**:
> - If `GEMINI_API_KEY` is missing (`DecisionConfigError` or `api_key_configured: false` in `get_diagnostics`), **proactively prompt the user**: explain that `GEMINI_API_KEY` powers `gemini-decision-2` L1/L2 ~100ms semantic grounding (zero output tokens), share https://aistudio.google.com/apikey , and offer to write `GEMINI_API_KEY=...` into `.env` (hot-reloads immediately without restarting MCP!). Pure-local `get_screen_map` + `click_element` (`RapidOCR`) remains usable offline.
> - On **macOS**, if `macos_permissions` reports `accessibility: false` or `screen_recording: false`, guide the user to enable **Accessibility (辅助功能)** and **Screen Recording (屏幕录制)** in `System Settings -> Privacy & Security`.

`jist-computer-use` combines three zero-CDP layers so desktop & creator-platform tasks run **5–12x faster** without returning heavy screenshots or forcing single-step round-trips to the main LLM:
1. **Local ONNX Screen DOM + Local Micro-Loops (`get_screen_map`, `click_element`, `wait_until_text`, `scroll_to_text`, `hover_element`, ~0.5s)**: Converts the live `2560x1600` X11 screen into a compact row-aligned `[#ID]` text & table map via local `RapidOCR` (zero image tokens), waits for upload completion locally, and scrolls long forms or time-picker drums (`18` / `07`) in 1 local step.
2. **Gemini Decision 2 (`gemini-decision-2`) L1 Pure-Text + L2 15x15 Visual Grid Engine (`run_smart_flow` / `jev_autopilot`, ~0.6s/step, 0 output tokens)**:
   - **L1 Pure-Text (~85% of steps, ZERO image upload, ~100ms)**: Matches `locate_and_click` / `locate_and_fill` against `RapidOCR` `[#ID]` text & coordinates in pure text, and locally auto-heals transient loading states or popup overlays!
   - **L2 On-Demand `15x15` Visual Grid (~15% fallback, ~280ms)**: Automatically escalates unlabeled icons (`×`, `+`), toggle switches, and blank input boxes (where OCR only sees an outside label) to a 2-pass `15x15` (`A1..O15`) visual grid with `~5–8 px` sub-cell precision.
3. **Native Human Kinematics X11 Actuation**: Fitts + Minimum-Jerk wrist-arc trajectories, 2D Gaussian box landing, staggered `XTEST` key chords, and inertial wheel scrolling — **100% zero browser CDP / WebDriver traces**.

---

## 1. Golden Speed Rules (Avoid 45-Minute Multi-Turn Bottlenecks!)

> [!IMPORTANT]
> 1. **Do NOT Read All 21 MCP Schema Files Up Front!** Almost every workflow needs only **`list_windows.json`** and **`run_smart_flow.json`** (plus `click_element.json` or `jev_autopilot.json` if called standalone). All `run_smart_flow` step schemas are documented right below in Section 4!
> 2. **Batch Multi-Step Semantic Playbooks in ONE `run_smart_flow` Call (Stop Single-Step `extract_screen_map` Ping-Pong!)**: Because `locate_and_click` and `locate_and_fill` now run `RapidOCR` + L1 pure-text `gemini-decision-2` (~100ms, 0 image upload) + local auto-healing automatically, **do NOT call `extract_screen_map` before every single click**! Chain 6–12 semantic steps (`locate_and_click` -> `locate_and_click(..., then_select_file=...)` -> `wait_until_text` -> `locate_and_fill`) into ONE `run_smart_flow(screenshot_after=false)` call!
> 3. **Delegate Heavy Multi-Platform Publishing to a Clean `self` Subagent**: If the current conversation already has large context (e.g. `>80k` tokens after writing/rendering video code) and the user asks to publish across multiple platforms, launch **`invoke_subagent(TypeName="self", Role="Multi-Platform Publisher", ...)`** with the staged file paths, exact per-platform title/tags/settings from `publish.md`, Chrome window hint, and target schedule times. A clean `~20k`-token subagent thinks in `3–5s/turn` instead of `25–60s/turn` and never hits `500k`-token auto-compaction!
> 4. **Never Poll Uploads or Time Wheels Across LLM Turns**:
>    - Waiting for video upload/transcode -> use **`{"action": "wait_until_text", "any_of": ["重新上传", "上传完成", "更换视频"], "timeout_ms": 45000}`** locally!
>    - Scrolling to bottom settings or time-picker hour/minute wheels -> use **`{"action": "scroll_to_text", "text": "18", "exact": true, "x": 1500, "y": 1320, "then_click": true}`** locally!

---

## 2. Best Pattern for Pulling Multi-Platform Creator Data (拉取平台数据)

### Step 1: Identify the Creator Chrome Window or Profile (`list_windows` / `profile`)
Call `list_windows` once (`7ms`) to inspect open Chrome windows and `chrome_profiles` (the user often keeps separate Chrome profiles, e.g. Profile 1 `"您的 Chrome"` for competitor research and Profile 2 `"A学长"` for video publishing). Pass `profile="<profile name or directory>"` (e.g. `profile="A学长"`) or `window_id=<creator_wid>` to `open_chrome_tabs(..., screenshot_after=false)` so tabs open inside that profile's **single shared window** (**do NOT pass `new_window=true`, and keep each `open_chrome_tabs` batch concise at `<= 4–5` URLs**; on `:99`, `open_chrome_tabs` **automatically replaces previous accumulated tabs by default** unless you pass `replace_tabs=false`, and whenever clicking an item opens a `target="_blank"` detail tab, close it with `{"action": "close_tab"}` right after reading):
- **快手**: `https://cp.kuaishou.com/statistics/overview`
- **B站**: `https://member.bilibili.com/platform/data-up/index`
- **小红书**: `https://creator.xiaohongshu.com/statistics/account`
- **抖音**: `https://creator.douyin.com/creator-micro/data/stats/overview`
- **视频号**: `https://channels.weixin.qq.com/platform/statistic/post`

### Step 2: Pure-Text Multi-Tab Sweep (`run_smart_flow` or `jev_autopilot` with `screenshot_after: false`)

**Single platform (`jev_autopilot`)**:
```json
{
  "window_id": 60817470,
  "max_steps": 7,
  "screenshot_after": false,
  "goal": "进入当前平台的单篇作品/内容数据统计明细列表；如果页面有导出数据或下载表格按钮则点击下载并完成保存，若表格已显示在屏幕上且无导出按钮则直接完成"
}
```

**Multi-tab sweep in ONE turn (`run_smart_flow`, zero image bloat!)**:
```json
{
  "screenshot_after": false,
  "steps": [
    {"action": "activate_window", "window_id": 60817470},
    {"action": "switch_tab", "tab_index": 1},
    {"action": "wait", "ms": 600},
    {
      "action": "autonomous_goal",
      "goal": "进入单篇作品/内容数据明细列表，如有导出数据或下载表格按钮则点击并完成文件保存",
      "max_steps": 6,
      "optional": true
    },
    {"action": "switch_tab", "tab_index": 2},
    {"action": "wait", "ms": 600},
    {
      "action": "autonomous_goal",
      "goal": "进入单篇作品/内容数据明细列表，如有导出数据或下载表格按钮则点击并完成文件保存",
      "max_steps": 6,
      "optional": true
    }
  ]
}
```
*(Tip: If tabs are already sitting on the analytics page, simply run `switch_tab` -> `extract_screen_map` across all tabs in one `run_smart_flow(screenshot_after=false)` call to pull every platform's text table in ~3 seconds total!)*

### Step 3: Parse Downloaded `.csv` / `.xlsx` First, Then `screen_map_rows`
1. Check `downloaded_files` (`~/下载/*.csv` or `*.xlsx`) and parse via Python in `<0.2s` for 100% complete historical rows.
2. For platforms without file export, read metrics directly from `screen_map_rows` (or call `get_screen_map()` / `scroll` + `get_screen_map()`). Only take a `screenshot(detail="high")` if a metric is drawn inside a non-text canvas chart.

---

## 3. Interactive `[#ID]` Mode (`get_screen_map` -> `click_element`)

Whenever you want direct control over an unfamiliar app or web page without screenshot latency:
1. Call `get_screen_map()` -> returns row-aligned `[y≈ 152] [#16] 作品分析 @(178,154) | [#18] 导出数据 @(1210,154)`.
   - Horizontal pipe-delimited nav bars (`new | past | ask | show | jobs`) and standard app menu bars (`文件 / 编辑 / 查看 / 插入 / 格式 / 工具...`) are **automatically split into individual `[#ID]`s** — click their `[#ID]` directly without extra `extra_icon_targets` calls!
2. Call `click_element(element_id=18)` (or `click_element(element_id=22, then_type_text="标题", hashtags=["AI"])`) -> lands inside `#18`'s exact bounding box via 2D Gaussian human kinematics and returns `updated_screen_map` in ~0.5s!
3. **Thumbnail / Icon Cards with Captions Below** (e.g. Google Docs template cards where `"空白文档"` sits *below* the clickable `+` thumbnail card): pass `offset_y=-120` to `click_element(element_id=N, offset_y=-120)` (or use `locate_and_click` in `run_smart_flow`) so the click lands squarely on the card above the caption on the first try!

---

## 4. `run_smart_flow` Action Cheat Sheet & 5-Platform Creator Publishing Guide

### A. Supported `steps` Inside `run_smart_flow(..., site="...", screenshot_after=false, allow_final_submit=...)`
Every step supports `"optional": true` to continue smoothly if an element/popup is absent:
- **Screen DOM & Local OCR Loops (Zero JEV / Zero Image Tokens)**:
  - `{"action": "extract_screen_map", "label"?: "check", "query_filter"?: "定时 声明"}`
  - `{"action": "click_element", "id": 18, "offset_x"?: 0, "offset_y"?: 0, "hover_ms"?: 0, "then_select_file"?: "/abs/file.png"}`
  - `{"action": "fill_element", "id": 26, "text": "单句标题", "clear_first"?: true, "hashtags"?: ["AI编程", "涨知识", "AI", "科普"], "confirm_key"?: "auto", "prefix_hash"?: true}`
  - `{"action": "hover_element", "id": 48, "offset_x"?: 0, "offset_y"?: 0, "hover_ms"?: 380, "refresh_map"?: true}`
  - `{"action": "wait_until_text", "any_of": ["重新上传", "上传完成", "更换视频"], "absent"?: ["上传中"], "timeout_ms"?: 35000, "poll_ms"?: 850}`
  - `{"action": "scroll_to_text", "text": "18", "exact"?: true, "direction"?: "down", "notches"?: 4, "max_scrolls"?: 8, "x"?: 1500, "y"?: 1320, "then_click"?: true}`
- **Semantic JEV Vision Steps (For Unlabeled Icons, Switches, & Hover Cover Boxes)**:
  - `{"action": "locate_and_hover", "target": "视频封面预览缩略图框", "hover_ms"?: 400, "refresh_map"?: true}`
  - `{"action": "locate_and_click", "target": "定时发布右侧的开关按钮", "then_select_file"?: "/abs/a.mp4"}`
  - `{"action": "locate_and_fill", "target": "填写标题的输入框", "target_id"?: "title", "text": "标题", "hashtags"?: ["话题1"]}`
  - `{"action": "dismiss_popup", "optional": true}` / `{"action": "wait_until", "condition": "..."}`
  - `{"action": "autonomous_goal", "goal": "...", "max_steps"?: 7}`
- **Deterministic Desktop/Keyboard Steps**:
  - `activate_window` (`window_id`), `open_chrome_tabs` (`urls`, `profile`, `window_id`, `replace_tabs` — omit `new_window` so single-window-per-profile reuse applies), `switch_tab` (`tab_index` 1–9), `close_tab` (`count`), `close_window` (`window_id`?, `only_ephemeral`?), `click` (`x`, `y`), `move_mouse`, `scroll` (`direction`, `notches`, `x`, `y`), `type_text` (`text`, `clear_first`, `press_enter`), `add_hashtags` (`tags`, `site`, `confirm_key`, `prefix_hash`), `press_key` (`key`), `select_file_dialog` (`file_path`), `confirm_save_dialog`, `wait` (`ms`).

### B. Five-Platform Publishing Pitfalls (Avoid Re-Tries!)
1. **微信视频号 (`site: "channels"`)**:
   - **Hashtags MUST use `space` (NEVER `Return`) with strictly ONE space between tags**: Always set `"site": "channels"` (which auto-selects `confirm_key="space"` and ensures strictly a single `' '` between `标题 #话题1 #话题2 #科普 ` with zero newlines!).
   - **Two-Stage Cover Modal**: Clicking `上传封面` opens an **in-page crop modal first**, NOT an OS GTK file dialog! Do **not** put `then_select_file` on the outer `上传封面` button — click `上传封面` -> `wait 600ms` -> click the `+` upload area inside the modal with `then_select_file`.
   - **Clear Auto-Detected City**: Click the auto-filled city (e.g. `深圳市`) -> wait `500ms` -> `extract_screen_map` / click `不显示位置`.
2. **小红书 (`site: "xiaohongshu"`) & 快手 (`site: "kuaishou"`)**:
   - **Hover-Revealed Cover Button**: Cover thumbnails hide `"更换封面"` / `"设置封面"` until hovered! Use `locate_and_hover` (or `hover_element` with `refresh_map: true`) over the cover preview before clicking `"更换封面"` / `"设置封面"`.
   - **Unlabeled Switches (`原创声明`, `定时发布`)**: RapidOCR only sees the text label (`原创声明`), not the unlabeled graphical toggle switch on its right. Use `locate_and_click(target="原创声明右侧的开关")` or `get_screen_map(extra_icon_targets=["原创声明同一行右侧的开关", "定时发布同一行右侧的开关"])` instead of blind coordinate guessing!
   - **Kuaishou 4-Hashtag Hard Limit**: Kuaishou web caps at **4 `#hashtags` max** (`1 core tag + #涨知识 #ai #科普`).
3. **哔哩哔哩 (`site: "bilibili"`)**:
   - **10 Tag Pills in 1 Step**: Focus the tag input box (`按回车键Enter创建标签`), send `BackSpace` to clear auto-generated tags, then run ONE `{"action": "add_hashtags", "site": "bilibili", "prefix_hash": false, "tags": ["标签1", ..., "涨知识", "AI", "科普"]}` step (~2.5s total!).
   - **Local Upload Wait**: Use `wait_until_text(any_of=["上传完成", "更换视频"], timeout_ms=45000)` instead of multi-turn polling.
4. **抖音 (`site: "douyin"`) & Scheduled Time Pickers (`定时发布`)**:
   - When a date/time text input supports direct typing (`YYYY-MM-DD HH:MM`), `click_element(..., clear_first=true, then_type_text="2026-12-14 18:02", press_enter=true)` sets it in 1 step!
   - When a platform opens hour/minute scroll wheels (`00..23` / `00..59`), use `scroll_to_text(text="18", exact=true, x=<hour_col_x>, y=<wheel_y>, then_click=true)` + `scroll_to_text(text="06", exact=true, x=<min_col_x>, y=<wheel_y>, then_click=true)` in a single `run_smart_flow`!

### C. Example Single-Call Upload + Fill Macro
```json
{
  "site": "channels",
  "allow_final_submit": false,
  "screenshot_after": false,
  "steps": [
    {"action": "dismiss_popup", "optional": true},
    {
      "action": "locate_and_click",
      "target": "点此上传视频或拖拽上传视频区域",
      "then_select_file": "/tmp/pub/video.mp4"
    },
    {
      "action": "wait_until_text",
      "any_of": ["视频描述", "短标题", "删除"],
      "timeout_ms": 25000
    },
    {
      "action": "locate_and_fill",
      "target": "添加描述的编辑框",
      "text": "单句视频标题",
      "hashtags": ["AI编程", "大模型", "程序员", "涨知识", "AI", "科普"]
    },
    {
      "action": "locate_and_fill",
      "target": "填写短标题的输入框",
      "text": "6到16字短标题"
    },
    {"action": "extract_screen_map", "label": "post_fill_check"}
  ]
}
```

---

## 5. Coordinate Space & Safety Boundaries

1. `get_screen_map` and `jev_inspect` return native `2560x1600` pixels (`coordinate_space="desktop"`), whereas `screenshot(detail="standard")` is `1280x800` (`coordinate_space="auto"`).
2. Pushing the physical mouse to top-left `(0, 0)` aborts any glide immediately.
3. Never solve or drag CAPTCHA sliders / puzzle verifications (halt and ask the user). Never click final "发布 / 支付 / 删除" unless explicitly instructed.
