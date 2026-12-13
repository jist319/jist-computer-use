---
name: human-computer-use
description: >-
  High-speed, zero-CDP desktop and creator-platform automation via the
  human-computer-use MCP server (Local ONNX RapidOCR Screen DOM + TypeSafe JEV
  choice+box autopilot + HumanMoveMouse physical X11 trajectories). MUST read
  before calling any human-computer-use MCP tool, pulling creator analytics/platform
  data (抖音, 小红书, 快手, B站, 视频号, X, YouTube), publishing videos/posts, or
  operating local Linux X11 GUI apps (Chrome, WPS, WeChat).
---

# `human-computer-use` High-Speed Playbook (v2.5+)

`human-computer-use` combines three zero-CDP layers so desktop & creator-platform tasks run **5–10x faster** without returning heavy screenshots to the main LLM:
1. **Local ONNX Screen DOM (`get_screen_map` / `click_element`, ~0.5s)**: Converts the live `2560x1600` X11 screen into a row-aligned, `[#ID]`-numbered structured text & table map via local `RapidOCR` (zero image tokens, zero pixel-guessing).
2. **Hybrid TypeSafe JEV (`jev-1.14.0`) Autopilot (`jev_autopilot` / `run_smart_flow`, ~0.8s/step)**: Combines `RapidOCR` exact `[#ID]` text boxes with JEV `choice + box + noul` visual reasoning for unlabeled icons, popups, and autonomous multi-step menu navigation.
3. **`HumanMoveMouse` Physical X11 Actuation**: `PCA + GMM` human trajectories, 2D Gaussian box landing, staggered `XTEST` key chords, and inertial wheel scrolling — **100% zero browser CDP / WebDriver traces**.

---

## 1. Golden Rules: Eliminate 60-Second Screenshot Round-Trips!

> [!IMPORTANT]
> Sending a screenshot back to a high-reasoning main LLM costs **30–100 seconds** per turn!
> - **Reading screen metrics / clicking visible buttons or tabs**: Call **`get_screen_map()`** (`~0.5s`, pure text!) -> read `rows_view` or call **`click_element(element_id=N, screenshot_after=false, refresh_map_after=true)`**. Pass `extra_icon_targets=["弹窗关闭按钮(×)"]` to `get_screen_map` if you also need unlabeled icons numbered!
> - **Unfamiliar multi-step menus / pulling creator analytics (`拉取各平台数据`)**: Use **`jev_autopilot(..., screenshot_after=false)`** (single tab) or `{"action": "autonomous_goal", ...}` inside **`run_smart_flow(..., screenshot_after=false)`** (multi-tab sweep in 1 turn!). It navigates menus locally, auto-confirms OS GTK `保存(S)` dialogs (`downloaded_files` in `~/下载`), and returns `screen_map_rows` as pure text!
> - **Known form-filling / video uploading (`多平台发作品`)**: Batch the entire upload + form fill into **ONE `run_smart_flow` call** (`dismiss_popup` -> `locate_and_click(..., then_select_file=...)` -> `wait_until` -> consecutive `locate_and_fill`).

---

## 2. Best Pattern for Pulling Multi-Platform Creator Data (拉取平台数据)

### Step 1: Identify the Creator Chrome Window (`list_windows`)
Call `list_windows` once (`7ms`) to lock onto the creator Chrome `window_id` (the user often keeps multiple Chrome windows open). Only call `open_chrome_tabs(..., window_id=<creator_wid>, screenshot_after=false)` for platforms not already open:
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
2. Call `click_element(element_id=18)` (or `click_element(element_id=22, then_type_text="标题", hashtags=["AI"])`) -> lands inside `#18`'s exact bounding box via 2D Gaussian `HumanMoveMouse` and returns `updated_screen_map` in ~0.5s!
3. **Thumbnail / Icon Cards with Captions Below** (e.g. Google Docs template cards where `"空白文档"` sits *below* the clickable `+` thumbnail card): pass `offset_y=-120` to `click_element(element_id=N, offset_y=-120)` (or use `locate_and_click` in `run_smart_flow`) so the click lands squarely on the card above the caption on the first try!

---

## 4. Fast Pattern for Video / Post Publishing (多平台发作品)

```json
{
  "site": "xiaohongshu",
  "allow_final_submit": false,
  "screenshot_after": false,
  "steps": [
    {"action": "dismiss_popup"},
    {
      "action": "locate_and_click",
      "target": "上传视频按钮或拖拽上传视频区域",
      "target_id": "upload_video_btn",
      "then_select_file": "/abs/path/to/video.mp4"
    },
    {
      "action": "wait_until",
      "condition": "作品标题输入框和正文描述输入框已经出现",
      "timeout_ms": 15000
    },
    {
      "action": "locate_and_fill",
      "target": "填写标题的输入框",
      "target_id": "title_input",
      "text": "视频标题"
    },
    {
      "action": "locate_and_fill",
      "target": "填写作品正文描述的编辑区域",
      "target_id": "desc_input",
      "text": "正文文案内容",
      "hashtags": ["话题1", "话题2"]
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
