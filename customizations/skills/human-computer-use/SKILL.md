---
name: human-computer-use
description: >-
  High-speed, zero-CDP desktop and creator-platform automation via the
  human-computer-use MCP server (TypeSafe JEV autonomous choice+box navigation +
  HumanMoveMouse physical X11 trajectories). MUST read before calling any
  human-computer-use MCP tool, pulling creator analytics/platform data
  (抖音, 小红书, 快手, B站, 视频号, X, YouTube), publishing videos/posts, or
  operating local Linux X11 GUI apps (Chrome, WPS, WeChat).
---

# `human-computer-use` High-Speed Playbook (v2.4+)

`human-computer-use` pairs **TypeSafe JEV (`jev-1.14.0`)** (~0.4–0.7s System-One `choice + box + noul` autonomous visual loop) with **`HumanMoveMouse`** (`PCA + GMM` physical X11 trajectories, 2D Gaussian box landing, staggered `XTEST` shortcuts, and inertial wheel scrolling) — **100% zero browser CDP / WebDriver traces**.

---

## 1. Golden Rule: Let JEV Drive Multi-Step UI Locally (Zero Per-Click LLM Waits!)

> [!IMPORTANT]
> Bouncing back to the main LLM after every click wastes **30–100 seconds** per step!
> Instead:
> - **Unfamiliar menus / pulling creator analytics (`拉取各平台数据`)**: Use **`jev_autopilot`** (for 1 window/tab) or `{"action": "autonomous_goal", "goal": "..."}` inside **`run_smart_flow`** (for cycling across multiple tabs in 1 turn!). JEV looks at the screen every ~0.6s locally, chooses which menu/sub-tab/export button to click (regardless of whether a platform calls it `笔记数据` vs `内容分析` or `导出数据` vs `下载表格`), auto-confirms OS GTK `保存(S)` dialogs, and stops at `goal_complete`!
> - **Known form-filling / video uploading (`多平台发作品`)**: Use **`run_smart_flow`** (`dismiss_popup` -> `locate_and_click(..., then_select_file=...)` -> `wait_until` -> consecutive `locate_and_fill`, which share 1 JEV screenshot!).

---

## 2. Best Pattern for Pulling Multi-Platform Creator Data (拉取平台数据)

### Step 1: Identify the Creator Chrome Window First (`list_windows`)
The user often keeps **multiple Chrome windows** open (e.g., an e-commerce admin window AND a creator-studio window). Call `list_windows` once (`7ms`) to check if tabs are already open and lock onto the creator Chrome `window_id` so you don't open duplicate tabs or focus the wrong Chrome window!

Direct analytics URLs (only open via `open_chrome_tabs(..., window_id=<creator_wid>)` if not already open):
- **快手**: `https://cp.kuaishou.com/statistics/overview`
- **B站**: `https://member.bilibili.com/platform/data-up/index`
- **小红书**: `https://creator.xiaohongshu.com/statistics/account`
- **抖音**: `https://creator.douyin.com/creator-micro/data/stats/overview`
- **视频号**: `https://channels.weixin.qq.com/platform/statistic/post`

### Step 2: Run `jev_autopilot` (Single Platform) or Multi-Tab `run_smart_flow` (`autonomous_goal`)

**Single tab / platform (`jev_autopilot`)**:
```json
{
  "window_id": 60817470,
  "max_steps": 7,
  "detail": "high",
  "goal": "进入当前平台的单篇作品/内容数据统计明细列表；如果页面有导出数据或下载表格按钮则点击下载并完成保存，若表格已显示在屏幕上且无导出按钮则直接完成"
}
```

**Multi-tab sweep in ONE single turn (`run_smart_flow`)**:
```json
{
  "detail": "high",
  "screenshot_after": true,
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

### Step 3: Read Downloaded `.csv` / `.xlsx` Files First!
- Check `downloaded_files` in the `jev_autopilot` / `run_smart_flow` JSON result (saved automatically to `~/下载`).
- Reading `~/下载/*.csv` or `*.xlsx` with Python takes **`0.1s`** and gives 100% exact numbers for all posts without slow screenshot OCR!
- For any platform that didn't export a file, read the metrics directly from the `detail="high"` (`2560x1600`) screenshot returned by `jev_autopilot`.

---

## 3. Fast Pattern for Video / Post Publishing (多平台发作品)

```json
{
  "site": "xiaohongshu",
  "allow_final_submit": false,
  "screenshot_after": true,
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
    }
  ]
}
```

---

## 4. Coordinate Space & Safety Boundaries

1. `jev_inspect` returns native `2560x1600` pixels (`coordinate_space="desktop"`), whereas `screenshot(detail="standard")` is `1280x800` (`coordinate_space="auto"`).
2. Pushing the physical mouse to top-left `(0, 0)` aborts any glide immediately.
3. Never solve or drag CAPTCHA sliders / puzzle verifications (halt and ask the user). Never click final "发布 / 支付 / 删除" unless explicitly instructed.
