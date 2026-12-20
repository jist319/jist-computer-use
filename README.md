<p align="center">
  <img src="assets/banner.jpg" alt="JistComputerUse — Stealth Human-Trajectory Desktop Autopilot for AI Agents" width="100%" />
</p>

<h1 align="center">JistComputerUse (<code>jist-computer-use</code> · v2.9.0)</h1>

<p align="center">
  <strong>零 CDP · 毫秒级混合视觉反射 · 独立后台桌面 AI 拟人操控引擎</strong><br/>
  <em>Stealth Human-Trajectory Desktop Autopilot for AI Agents (MCP · Linux X11)</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Platform-Linux%20X11-FCC624?logo=linux&logoColor=black" alt="Platform: Linux X11" />
  <img src="https://img.shields.io/badge/MCP-22%20Tools-6B46C1" alt="MCP: 22 Tools" />
  <img src="https://img.shields.io/badge/Vision-RapidOCR%20%2B%20Gemini%20Decision%202-0F9D58" alt="Vision: RapidOCR + Gemini Decision 2" />
</p>

---

**JistComputerUse**（简称 **JCU**，MCP Server ID：`jist-computer-use`）是面向 **Debian / Linux X11** 桌面的高速隐形 **Model Context Protocol (MCP) Server**，专为 **Google Antigravity** 等多并发 AI Agent 工作流打造。它将 **`:99` 隔离后台桌面（含 60 FPS 画中画实时监控与一键接管）**、**本地 ONNX `RapidOCR` 结构化屏幕 DOM**、**Google `gemini-decision-2` L1/L2 毫秒级零输出 Token 视觉小脑** 与 **`HumanMoveMouse` 真人物理鼠标轨迹** 合为一炉——既能零打扰后台全速跑通多平台发布与数据采集，又彻底杜绝 CDP / WebDriver 注入痕迹。

## 核心架构特性

1. **`:99` 独立后台虚拟桌面 + 60 FPS 画中画监控窗（`agent_desktop.sh` / `agent_monitor.py`）**：
   - 默认在独立后台 `2560x1600x24` `TigerVNC (:99)` + `Openbox` + 真机 NVIDIA RTX Vulkan WebGL 加速的独立 Chrome（`~/.config/google-chrome-agent`）中运行，**100% 不抢占主屏幕 `:1` 的物理鼠标、焦点与剪贴板**。
   - 自带基于 POSIX MIT-SHM 零拷贝的 `800x500` 画中画悬浮窗（`JCU · 后台 (:99)`），实时渲染虚拟光标尾迹，点击 **「接管操作」** 即可原地注入键鼠与宿主机中文输入法（并支持 `switch_display("host" | "virtual")` 动态切换主副桌面）。
   - **跨会话 `flock` 并发安全与自动休眠**：支持多个 Antigravity 会话同时共享 `:99`（按会话自动锁定专属 Chrome 窗口，上传等待期间协作让锁；闲置 25 分钟自动休眠释放内存并保留全部 Cookie）。
2. **本地 ONNX 屏幕 DOM + `gemini-decision-2` 双层极速定位（`60s -> ~0.5s`）**：
   - **本地屏幕结构化 DOM（`screen_dom.py`）**：CPU 本地 `RapidOCR` 约 `0.5s` 将 `2560x1600` 画面解析为按行对齐的 `[#1]..[#N]` 文本与数据表格（零图片 Token 开销）。
   - **L1 纯文本决策（~100ms，0 图片上传）+ L2 按需 `15x15` 二段式视觉网格精定位（~280ms）**：在单次 `run_smart_flow` 中连续串联 6–12 步语义动作（`locate_and_click`、`locate_and_fill`、`locate_and_hover`、`wait_until_text`、`scroll_to_text`），遇到无字开关/空白输入框自动升级 L2 网格定位，并在本地自动消解加载态与弹窗。
3. **零 CDP / 零无障碍合成点击的真人运动学（`x11_driver.py` / `human_kinematics.py`）**：
   - 基于 [`HumanMoveMouse`](https://github.com/Tomotsugu-dev/HumanMoveMouse) 真人统计模型（`PCA + GMM`）+ 二维截断高斯落点分布 + 对数正态微时序按键和弦，跨屏滑行仅需 `0.2s~0.4s`。
   - 保留物理左上角 `(0, 0)` 紧急刹停保护，以及 `select_file_dialog` 防误触浏览器地址栏的 `is_file_picker_window` 双重校验。
4. **双通道轮转日志与耗时瓶颈遥测（`logs/`）**：
   - `logs/server.log` 可读运行日志、`logs/actions.jsonl` 结构化动作与 Token 审计日志（区分本地执行 ms、L1/L2 决策 ms 与主模型思考等待间隔 ms），以及 `logs/error_shots/` 异常现场自动快照。

---

## 目录结构

```text
JistComputerUse/
├── assets/                     # JistComputerUse 品牌视觉资产（banner.jpg / logo.jpg / icon.svg / icon.png）
├── AGENTS.md                   # Antigravity 工作区级工程规范
├── LICENSE                     # MIT 开源许可证
├── ROADMAP.md                  # 版本演进路线图
├── README.md                   # 项目说明文档
├── pyproject.toml              # 包定义与双 CLI 入口（jist-computer-use / jcu）
├── requirements.txt            # 运行时依赖列表
├── .env.example                # JCU_* 环境变量配置模板（向下兼容 HCU_*）
├── server.py                   # MCP stdio 启动入口（支持 --doctor 自检）
├── jist_computer_use/          # 核心 Python 包
│   ├── config.py               # JCU_* 配置中心与 GEMINI_API_KEY 动态热加载
│   ├── logger.py               # 双通道轮转日志与失败现场快照
│   ├── x11_driver.py           # Xlib XTEST 拟人轨迹驱动、截屏与双桌面切换
│   ├── human_kinematics.py     # 2D 高斯框内落点、生理微时序与阻尼滚轮规划
│   ├── desktop_ops.py          # 窗口焦点、UTF-8 粘贴、安全文件选择框、单窗口标签复用
│   ├── concurrency.py          # 跨进程 flock 显示锁与多会话 Chrome 窗口隔离
│   ├── screen_dom.py           # 本地 ONNX RapidOCR 结构化屏幕 DOM 提取
│   ├── decision_client.py      # Gemini Decision 2 (L1 纯文本 + L2 15x15 视觉网格) 客户端
│   ├── smart_flow.py           # run_smart_flow / jev_autopilot / click_element 闭环引擎
│   ├── batch.py                # run_batch 确定性批量动作引擎
│   └── mcp_server.py           # MCPServer("jist-computer-use") 与 22 个工具封装
├── scripts/
│   ├── agent_desktop.sh        # :99 后台 TigerVNC 桌面与 Vulkan Chrome 生命周期管理器
│   ├── agent_monitor.py        # 60 FPS XShm 零拷贝画中画悬浮监控窗与原地接管
│   ├── sync_chrome_google.py   # 宿主机 Chrome Google/YouTube 登录态无损同步工具
│   ├── doctor.py               # X11、依赖二进制、API Key、轨迹与 MCP 注册一键自检
│   ├── install_customizations.py # 一键挂载全局 Rule & Skill 软链接至 ~/.gemini/config/
│   ├── log_report.py           # actions.jsonl 耗时拆解与成本统计报表
│   └── test_jev_vision.py      # 实时桌面 L1/L2 视觉定位基准测试工具
├── customizations/             # 跨项目生效的全局 Rule & Skill 源码
└── tests/                      # pytest 单元测试套件
```

---

## 快速安装与自检（Debian / Ubuntu X11）

```bash
sudo apt update && sudo apt install -y xdotool wmctrl xclip x11-utils tigervnc-standalone-server tigervnc-viewer openbox xcompmgr xdg-dbus-proxy

python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# 运行单元测试与环境自检（也可直接运行 .venv/bin/jcu --doctor）
.venv/bin/python -m pytest -q
.venv/bin/python scripts/doctor.py
```

---

## 接入 Antigravity (`~/.gemini/config/mcp_config.json`)

```json
{
  "mcpServers": {
    "jist-computer-use": {
      "command": "/path/to/JistComputerUse/.venv/bin/python",
      "args": [
        "/path/to/JistComputerUse/server.py"
      ],
      "env": {
        "PATH": "/home/your-user/.local/bin:/usr/local/bin:/usr/bin:/bin"
      }
    }
  }
}
```

一键安装跨项目全局提速规则与技能（软链接至 `~/.gemini/config/`）：

```bash
.venv/bin/python scripts/install_customizations.py
```

修改代码或配置后，在 Antigravity 界面打开 **Additional Options (`...`) > MCP Servers** 点击刷新即可热重载。

---

## `:99` 后台桌面与环境变量配置（`.env` 热生效）

复制 `.env.example` 为 `.env` 并填入 `GEMINI_API_KEY`（支持保存即热生效，无需重启 MCP；同时兼容旧版 `HCU_*` 变量名）：

```ini
GEMINI_API_KEY=你的_Gemini_API_Key
JCU_DISPLAY=:99
JCU_HOST_DISPLAY=:1
JCU_AUTO_START_VIRTUAL_DISPLAY=true
JCU_AUTO_OPEN_VIEWER=true
```

常用 `:99` 后台桌面运维命令：

```bash
./scripts/agent_desktop.sh status        # 查看 :99 运行状态、窗口列表与总内存占用
./scripts/agent_desktop.sh monitor       # 打开 800x500 60FPS 画中画实时监控窗（支持一键接管）
./scripts/agent_desktop.sh view          # 打开完整 1:1 TigerVNC 交互窗口（用于首次扫码登录）
./scripts/agent_desktop.sh clean-chrome  # 优雅关闭后台 Chrome 释放内存（保留全部登录态）
./scripts/agent_desktop.sh stop          # 完全停止 :99 后台桌面（下次调用 MCP 工具时自动秒级唤醒）
```

---

## 提供的 MCP 工具一览（共 22 个）

| 工具名 | 说明 |
| :--- | :--- |
| `run_smart_flow` | **多步闭环首选**：单轮串联 `locate_and_click` / `locate_and_fill` / `locate_and_hover` / `wait_until_text` / `scroll_to_text` / `autonomous_goal`，本地自动消解加载与弹窗 |
| `jev_autopilot` | **混合自主导航**：给一句自然语言目标，本地 `RapidOCR + gemini-decision-2` 自主点菜单、导出表格并自动确认 GTK `保存(S)` 框 |
| `get_screen_map` | **纯文本极速读屏**：本地 ONNX `RapidOCR`（~0.5s）将 `2560x1600` 画面转为按行对齐的 `[#ID]` 文本与数据表格（零图片 Token） |
| `click_element` | **零误差 `[#ID]` 交互**：2D 高斯拟人轨迹点击 `#element_id`（支持连带清空输入、`#话题`、文件框选文件） |
| `jev_inspect` | 通过 `gemini-decision-2` 并发定位当前桌面多个目标控件的物理像素坐标、置信度与页面风控状态 |
| `switch_display` | 在 `:99` 隔离后台桌面（`"virtual"`）与 `:1` 主物理桌面（`"host"`）之间动态切换 |
| `open_chrome_tabs` | 按 Chrome `profile` 单窗口复用规则并行打开标签页（自动轮换超 10 分钟陈旧窗口标签，多会话并发自动隔离） |
| `switch_chrome_tab` | 快速切换 Chrome 标签页（`1~9` 序号或 `next` / `prev`） |
| `select_file_dialog` | 在已打开的 GTK / Portal 文件选择框中通过 `Ctrl + L` 安全一秒粘贴路径选文件（带防误触地址栏保护） |
| `add_hashtags` | 按平台规则批量输入创作者后台 `#话题`（自动适配视频号单空格、B站回车胶囊、快手 4 标签上限等） |
| `run_batch` | 单轮顺序执行多步确定性键鼠连招，遇错即停并保存 `logs/error_shots/` 快照 |
| `screenshot` | 截取当前活动 X11 桌面画面（`standard` `1280x800` / `high` `2560x1600`） |
| `click` / `move_mouse` / `drag` / `scroll` | 基于 `HumanMoveMouse` 统计曲线与阻尼滚轮的底层物理指针操控（绝不用于滑块验证码） |
| `type_text` / `press_key` | 防中文输入法干扰的 UTF-8 剪贴板输入与错峰修饰键和弦快捷键 |
| `list_windows` / `activate_window` | 列出当前 X11 桌面所有窗口（含 Chrome Profile 映射）或按 `window_id` / `title` 激活焦点 |
| `get_cursor_position` / `get_diagnostics` | 读取实时光标坐标及 X11、依赖二进制、API Key、会话耗时拆解遥测 |

---

## 开源许可（License）

本项目基于 [MIT License](LICENSE) 开源。
