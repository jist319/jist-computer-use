---
name: human-computer-use
description: >-
  High-speed, zero-CDP desktop and creator-platform automation via the
  human-computer-use MCP server (TypeSafe JEV sub-second visual localization +
  HumanMoveMouse physical X11 trajectories). MUST read before calling any
  human-computer-use MCP tool, pulling creator analytics/platform data
  (抖音, 小红书, 快手, B站, 视频号, X, YouTube), publishing videos/posts, or
  operating local Linux X11 GUI apps (Chrome, WPS, WeChat).
---

# `human-computer-use` High-Speed Playbook (v2.3+)

The `human-computer-use` MCP server combines **TypeSafe JEV (`jev-1.14.0`)** (~0.4–0.8s System-One visual localization) with **`HumanMoveMouse`** (`PCA + GMM` human trajectories, 2D Gaussian box landing, staggered X11 `XTEST` key chords, and inertial wheel scrolling) on the user's real X11 desktop (`DISPLAY=:1`, `2560x1600`) with **100% zero browser CDP / WebDriver traces**.

---

## 1. Golden Speed Rule: Eliminate Per-Click LLM Vision Loops

> [!IMPORTANT]
> Every time you return a screenshot to yourself after a single click, you burn **30–85 seconds** of main-LLM vision thinking time!
> **Solution**: Dispatch the entire navigation/form sequence in **ONE `run_smart_flow` call** (read `~/.gemini/antigravity/mcp/human-computer-use/run_smart_flow.json` first). Inside `run_smart_flow`, JEV visually locates buttons/inputs in `~0.5s` locally (with native `2560x1600` zoom-crop refinement for small buttons) and drives `HumanMoveMouse` back-to-back with **zero** intermediate LLM turns.

### Decision Matrix: Which Tool to Call?

| Scenario | Best Tool | Why |
| :--- | :--- | :--- |
| Navigate menus, close popups, click buttons/tabs, upload files, or fill forms where exact `(x, y)` is unknown | **`run_smart_flow`** | Local JEV + `HumanMoveMouse` closed loop; batches same-screen fields into 1 JEV call (~0.5–1.5s vs 40s/step). |
| Query whether elements exist or get native `(x, y)` coordinates without returning an image | **`jev_inspect`** | Returns `visible_prob`, `confidence`, and native `2560x1600` `center` in ~0.7s (`coordinate_space="desktop"`). |
| Execute a sequence of known shortcuts / coordinates / tab switches (`Ctrl+1..9`) | **`run_batch`** | Runs all deterministic clicks, keys, scrolls, and `select_file_dialog` in one turn. |
| Read dense small numbers/tables on an already-opened analytics dashboard | **`screenshot(detail="high")`** | Captures full `2560x1600` crisp text once so you read all metrics accurately in 1 shot instead of squinting at `1280x800`. |

---

## 2. Fast Pattern for Pulling Creator Platform Data (拉取各平台数据)

### Step 1: Open Direct Analytics URLs in Parallel (Skip Home-Page Menu Hunting!)
Whenever possible, open the exact creator analytics/data center URLs directly in the user's daily Chrome via `open_chrome_tabs` (or step 0 of `run_smart_flow`), rather than clicking collapsed left-sidebar icons blindly:

- **抖音创作者中心（数据中心 / 作品数据）**: `https://creator.douyin.com/creator-micro/data/stats/overview`
- **小红书创作服务平台（数据看板 / 笔记数据）**: `https://creator.xiaohongshu.com/statistics/account`
- **快手创作者服务平台（数据中心 / 作品数据）**: `https://cp.kuaishou.com/statistics/overview` (or `https://cp.kuaishou.com/article/manage/video`)
- **B站创作中心（数据中心）**: `https://member.bilibili.com/platform/data-up/index`
- **微信视频号助手（数据中心）**: `https://channels.weixin.qq.com/platform/statistic/post`

### Step 2: Use `run_smart_flow` for Sub-Tab Switching + `detail="high"` Final Capture
If you need to click a sub-tab (e.g., `"作品数据"`, `"近7天"`, `"近30天"`, `"内容分析"`), **never** guess `(x, y)` coordinates by eye! Use `run_smart_flow` with `detail="high"` on the final screenshot:

```json
{
  "site": "kuaishou",
  "detail": "high",
  "screenshot_after": true,
  "steps": [
    {"action": "activate_window", "title": "快手创作者服务平台"},
    {"action": "dismiss_popup"},
    {"action": "locate_and_click", "target": "左侧导航栏中的『数据中心』或『作品数据』菜单项", "same_screen": false},
    {"action": "wait_until", "condition": "页面右侧已显示数据概览或作品播放量统计列表", "timeout_ms": 10000},
    {"action": "locate_and_click", "target": "数据筛选栏中的『作品数据』或『近30天』标签", "same_screen": false},
    {"action": "wait", "ms": 1200}
  ]
}
```
Then read all metrics from that single crisp `2560x1600` (`detail="high"`) screenshot! If the table extends below the fold, run one `scroll(direction="down", notches=7, screenshot_after=true)` (or `run_batch` with `scroll` + `detail="high"`).

---

## 3. Fast Pattern for Video / Content Publishing (多平台发作品)

1. Call `open_chrome_tabs` once with all target upload URLs so pages load concurrently.
2. On each tab, dispatch **one `run_smart_flow`** (`allow_final_submit: false` so it stops safely in front of the "发布" button for human review):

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
*(Note: Consecutive `locate_and_fill` steps automatically share **1 screenshot + 1 JEV call**! Never browse GTK file dialogs visually — `then_select_file` / `select_file_dialog` pastes the path via `Ctrl+L` in ~1.5 seconds.)*

---

## 4. Coordinate Space & Safety Pitfalls

1. **Coordinate Spaces**:
   - `screenshot(detail="standard")` outputs `1280x800`; `click(..., coordinate_space="auto")` auto-scales `1280x800 -> 2560x1600`.
   - `jev_inspect` outputs **native `2560x1600` desktop coordinates** — if passing them to `click` or `run_batch`, always set `coordinate_space="desktop"`.
2. **Physical Fail-Safe**: Moving the physical mouse to top-left `(0, 0)` aborts any glide immediately.
3. **Hard Safety Boundaries**: Never solve or drag CAPTCHA sliders / puzzle verifications (halt immediately and notify the user). Never click final "发布 / 支付 / 删除" unless the user explicitly instructed automatic submission.
