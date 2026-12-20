<p align="center">
  <img src="assets/banner.jpg" alt="JistComputerUse — Stealth Human-Trajectory Desktop Autopilot for AI Agents" width="100%" />
</p>

<h1 align="center">JistComputerUse (<code>jist-computer-use</code> · v3.0.0)</h1>

<p align="center">
  <strong>零 CDP · 三端全平台（Linux / Windows / macOS）· 全生态 AI Agent 独立后台桌面拟人操控引擎</strong><br/>
  <em>Cross-Platform Stealth Human-Trajectory Desktop Autopilot for All AI Agents (MCP · CLI · OpenAPI)</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/OS-Linux%20%7C%20Windows%20%7C%20macOS-FCC624" alt="OS: Linux | Windows | macOS" />
  <img src="https://img.shields.io/badge/Agents-MCP%20%7C%20CLI%20%7C%20OpenAPI-6B46C1" alt="Agents: MCP | CLI | OpenAPI" />
  <img src="https://img.shields.io/badge/Vision-RapidOCR%20%2B%20Gemini%20Decision%202-0F9D58" alt="Vision: RapidOCR + Gemini Decision 2" />
</p>

<p align="center">
  <strong>简体中文</strong> · <a href="README_EN.md">English</a>
</p>

---

**JistComputerUse**（简称 **JCU**，ID：`jist-computer-use`）是面向 **Linux、Windows 10/11 与 macOS 13+** 三大桌面操作系统的零 CDP 隐形拟人操控引擎，原生支持 **Google Antigravity、Claude Code、Claude Desktop、OpenAI Codex CLI、Cursor、Windsurf、Gemini CLI、VS Code Copilot、Cline、Roo Code、Trae、OpenClaw、Dify、Coze、n8n** 等几乎所有 AI Agent。它将 **三端独立后台桌面（含 120 FPS 实时画中画监控与一键接管）**、**本地 ONNX `RapidOCR` 结构化屏幕 DOM**、**Google `gemini-decision-2` L1/L2 毫秒级零输出 Token 视觉小脑** 与 **自研人体运动学物理键鼠轨迹引擎** 合为一炉——既能零打扰后台全速跑通多平台发布与数据采集，又彻底杜绝浏览器 CDP / WebDriver 注入痕迹。

<p align="center">
  <img src="assets/demo.gif" alt="JistComputerUse v3.0 核心优势演示视频" width="100%" />
</p>
<p align="center">
  <sub>🎬 核心优势动态演示：① 10x 极速与零风控对比 · ② L1/L2 毫秒级混合视觉 · ③ 120FPS 后台隔离桌面与真人手腕弧线轨迹 · ④ 三端 & 全 Agent 一键接入（<a href="assets/demo.mp4">点击查看 720p 高清 MP4 原片</a>）</sub>
</p>

---

## 🤖 给 AI Agent 的一键自动安装与配置提示词（推荐）

无需手动敲命令——**直接复制下面这段提示词，粘贴发给你正在使用的任何 AI Agent**（Antigravity、Claude Code、Codex CLI、Cursor、Windsurf、Trae、OpenClaw、Cline、Roo Code 等），你的 AI 会自动识别你当前的操作系统（Windows / macOS / Linux 各发行版），装好环境、注入提速规则，并在遇到 API Key 或系统权限时主动引导你一步配齐：

```text
请帮我在本机自动识别操作系统（Windows / macOS / Linux）并安装配置好 JistComputerUse (https://github.com/jist319/jist-computer-use.git)：
1. 将仓库克隆到合适目录并创建 Python 虚拟环境 `.venv`：
   - Linux / macOS 执行 `.venv/bin/pip install -e ".[dev]"`；
   - Windows PowerShell 执行 `.\.venv\Scripts\pip install -e ".[dev]"`。
2. 运行虚拟环境中的 `jcu install --agent auto`（Windows 为 `.\.venv\Scripts\jcu install --agent auto`），自动把 `jist-computer-use` 的 MCP 服务与高速防风控 Skill/Rules 注入到我本机已安装的 AI Agent 中。
3. 运行 `jcu doctor` 检查跨平台环境状态，并按输出提示逐项引导我完成剩余配置：
   - 【Linux 系统组件】：若检测到缺少 `xdotool`/`wmctrl`/`xclip`/`tigervnc`/`openbox`，请按 `jcu doctor` 给出的当前发行版命令（apt / dnf / pacman / zypper）提示或帮我安装。
   - 【视觉决策模型 API Key】：若 `GEMINI_API_KEY` 未配置（用于驱动 `gemini-decision-2` 毫秒级零输出 Token 定位），请把获取地址 https://aistudio.google.com/apikey 发给我；等我把 Key 发到对话框后，请执行 `jcu config --set-key <我的Key>` 写入 UTF-8 `.env`（保存即热生效，无需重启 MCP）。
   - 【macOS 系统权限 / 选配后台隔离桌面】：如果是 macOS 且辅助功能（Accessibility）或屏幕录制（Screen Recording）为 False，请执行 `jcu doctor --open-permissions` 自动帮我弹出「系统设置 -> 隐私与安全性」对应面板让我勾选当前终端/IDE；如果是 Windows 专业版或 macOS 且我想开启完全不碰主屏鼠标的后台隔离桌面，请告知可按需运行管理员 PowerShell `scripts/agent_desktop_windows.ps1 -Action setup` 或 `sudo bash scripts/agent_desktop_macos.sh setup`（默认主桌面模式无需此步即可直接使用）。
4. 再次运行 `jcu doctor` 确认全部 READY 后，提醒我刷新一次当前 IDE/Agent 的 MCP Servers 即可开始使用。
```

---

## 🔑 下载后需要配置什么？（配置清单说明）

| 配置项 | 是否必配 | 作用与配置引导 |
| :--- | :--- | :--- |
| **`GEMINI_API_KEY`**<br/>（视觉决策模型 API） | **强烈推荐**<br/>（语义定位必配） | 用于驱动 **`gemini-decision-2`** 反射视觉小脑（L1 纯文本匹配 `~100ms` 零图片上传 + L2 `15x15` 视觉网格精定位 `~280ms`，**全程 0 输出 Token**）。<br/>👉 **获取方式**：前往 **[Google AI Studio](https://aistudio.google.com/apikey)** 创建 API Key。<br/>👉 **配置方式**：复制 `.env.example` 为 `.env`（或放入 `~/.config/jist-computer-use/.env` / Windows `%APPDATA%\JistComputerUse\.env`），填入 `GEMINI_API_KEY=你的Key`，**保存即热生效，无需重启 MCP**！<br/>💡 *智能引导兜底：通过 `jcu install` 注入规则后，若忘记配置，你的 AI 会在首次调用时自动发链接引导你填写；未配 Key 时纯本地 `get_screen_map` + `click_element`（`RapidOCR`）依然可离线使用。* |
| **Linux X11 / TigerVNC 组件** | Linux 必配 | 安装 `xdotool wmctrl xclip tigervnc-standalone-server openbox` 后，首次调用自动唤醒 `:99` `120 FPS` 独立后台虚拟桌面与零拷贝画中画监控窗。 |
| **macOS 辅助功能与屏幕录制权限** | macOS 必配 | macOS 首次操控需在 **「系统设置 -> 隐私与安全性」** 中为你的终端或 Agent IDE 勾选 **辅助功能（Accessibility）** 与 **屏幕录制（Screen Recording）**（运行 `jcu doctor` 可一键检测状态）。 |
| **Windows / macOS 后台隔离桌面** | 选配增强 | 默认主桌面模式零配置开箱即用（自带物理手摇鼠标自动礼让保护）；如需和 Linux `:99` 一样彻底隔离主屏幕光标，可按需运行一次管理员初始化脚本开启 Windows `JCUAgent` 多会话后台 RDP 或 macOS `jcu_agent` 副账户后台 VNC。 |

## 核心架构特性

1. **三端独立后台隔离桌面 + 120 FPS 实时画中画监控与一键接管（`isolated_desktop.py` / `/monitor`）**：
   - **Linux (`:99`)**：独立后台 `2560x1600x24` `TigerVNC (:99)` + `Openbox` + Vulkan GPU 加速独立 Chrome + **120 FPS** POSIX MIT-SHM 零拷贝画中画悬浮窗（`agent_monitor.py`）。
   - **Windows (`win32:rdp`)**：本地多会话后台 Loopback RDP 桌面（`JCUAgent` 独立 Windows GUI 会话，`agent_desktop_windows.ps1`）+ HTML5 Canvas 实时画中画接管窗，主桌面鼠标焦点 100% 零干扰（主桌面直连模式下亦自带物理手摇鼠标自动礼让保护）。
   - **macOS (`macos:vnc`)**：macOS 副账户快速用户切换 + 原生 Screen Sharing 后台会话（`jcu_agent`，`agent_desktop_macos.sh`）+ HTML5 Canvas 画中画接管窗，主桌面光标零冲突。
   - **跨进程锁并发安全与自动休眠**：POSIX `flock` / Windows `msvcrt` 跨会话互斥锁、按 Chrome Profile 单窗口标签复用与陈旧窗口自动轮换、闲置 25 分钟自动休眠释放内存。
2. **全生态 AI Agent 四合一通用接入（`jcu install` / `stdio MCP` / `CLI` / `OpenAPI`）**：
   - **`jcu install --agent auto|all`**：一键自动识别当前系统的 **11 大主流 AI Agent**，无损合并写入 MCP 配置并同步注入专属格式的提速规则（`SKILL.md` / `.mdc` / `instructions.md`）。
   - **协议内自携带提速手册**：内置 MCP `Prompts` 与 `Resources`（`jcu://playbook/*`），任何标准 MCP 客户端无需外部文件即可获知 `run_smart_flow` 批处理最佳实践。
   - **`jcu` 命令行模式 + `jcu serve` 本地 OpenAPI 3.1 / Streamable HTTP 服务**：无论是纯命令行 Agent（`jcu map` / `jcu click` / `jcu flow`），还是 Dify / Coze / n8n / LangGraph / Docker 容器内 Agent（导入 `http://127.0.0.1:8765/openapi.json` 或连接 `/mcp`），均可毫秒级驱动宿主机桌面。
3. **本地 ONNX 屏幕 DOM + `gemini-decision-2` 双层极速定位（`60s -> ~0.5s`）**：
   - **本地屏幕结构化 DOM（`screen_dom.py`）**：CPU 本地 `RapidOCR` 约 `0.5s` 将高分屏画面解析为按行对齐的 `[#1]..[#N]` 文本与数据表格（零图片 Token 开销）。
   - **L1 纯文本决策（~100ms，0 图片上传）+ L2 按需 `15x15` 二段式视觉网格精定位（~280ms）**：在单次 `run_smart_flow` 中连续串联 6–12 步语义动作，遇到无字开关/空白输入框自动升级 L2 网格定位，并在本地自动消解加载态与弹窗。
4. **零 CDP 三端原生人体运动学驱动（Linux `XTEST` / Windows `Win32 SendInput` / macOS `Quartz CGEvent`）**：
   - 基于自研人体生物力学轨迹模型（Fitts 定律 + 非对称最小急动度手腕弧线 + 生理微震颤）+ 二维截断高斯落点分布 + 对数正态微时序按键和弦（macOS 自动将应用快捷键映射为 `Command ⌘`，并自动对齐 Windows Per-Monitor DPI V2 与 macOS Retina `2x` 坐标空间）。
   - 三端原生防误触地址栏「1 秒安全选文件」：Linux GTK/Portal 模态校验 + `Ctrl+L`、Windows `#32770` 原生文件框校验 + `Alt+N`、macOS `AXSheet` 校验 + `Cmd+Shift+G`。
5. **双通道轮转日志与耗时瓶颈遥测（`logs/`）**：
   - `logs/server.log` 可读运行日志、`logs/actions.jsonl` 结构化动作与 Token 审计日志（区分本地执行 ms、L1/L2 决策 ms 与主模型思考等待间隔 ms），以及 `logs/error_shots/` 异常现场自动快照。

---

## 目录结构

```text
JistComputerUse/
├── assets/                     # 品牌视觉与核心优势演示视频（banner.jpg / demo.gif / demo.mp4 / logo.jpg / icon.*）
├── AGENTS.md                   # Antigravity 工作区级工程规范
├── LICENSE                     # MIT 开源许可证
├── ROADMAP.md                  # 版本演进路线图
├── README.md                   # 中文项目说明文档
├── README_EN.md                # 英文项目说明文档（English Documentation）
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
│   ├── agent_monitor.py        # 120 FPS XShm 零拷贝画中画悬浮监控窗与原地接管
│   ├── sync_chrome_google.py   # 宿主机 Chrome Google/YouTube 登录态无损同步工具
│   ├── doctor.py               # X11、依赖二进制、API Key、轨迹与 MCP 注册一键自检
│   ├── install_customizations.py # 一键挂载全局 Rule & Skill 软链接至 ~/.gemini/config/
│   ├── log_report.py           # actions.jsonl 耗时拆解与成本统计报表
│   └── test_jev_vision.py      # 实时桌面 L1/L2 视觉定位基准测试工具
├── customizations/             # 跨项目生效的全局 Rule & Skill 源码
└── tests/                      # pytest 单元测试套件
```

---

## 三端快速安装（Linux / Windows / macOS）

```bash
# 1. Linux (Debian / Ubuntu X11 额外系统组件；Windows 与 macOS 无需安装系统二进制)
sudo apt update && sudo apt install -y xdotool wmctrl xclip x11-utils tigervnc-standalone-server tigervnc-viewer openbox xcompmgr xdg-dbus-proxy

# 2. 创建虚拟环境并安装（自动按操作系统拉取对应原生后端依赖）
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"   # Windows PowerShell: .\.venv\Scripts\pip install -e ".[dev]"

# 3. 运行跨平台自检与测试
.venv/bin/jcu doctor
.venv/bin/python -m pytest -q
```

---

## 一键接入全系 AI Agent（不止 Antigravity）

直接运行内置的跨平台安装器 `jcu install`，自动探测本机已安装的 AI Agent 并写入对应的 MCP 配置与提速 Skill/Rule：

```bash
# 查看本机已检测到的 AI Agent 列表
.venv/bin/jcu install --list

# 自动为本机所有已安装的 Agent（Antigravity / Claude Code / Codex / Cursor / Windsurf / Claude Desktop / Gemini CLI / VS Code / Cline / Roo Code / Trae）注入配置
.venv/bin/jcu install --agent auto

# 或指定单个/全部 Agent
.venv/bin/jcu install --agent claude-code,codex,cursor,antigravity
```

也支持任何非 MCP Agent 直接通过 **CLI 子命令** 或 **本地 OpenAPI / Streamable HTTP 服务** 调用：

```bash
# 方式 A：供终端 CLI 型 Agent（OpenClaw / Aider / Shell）直接调用
jcu map                                     # 0.5s 提取屏幕 [#ID] 纯文本结构化 DOM
jcu click 18 --fill "视频标题"               # 2D 高斯拟人轨迹点击并输入
jcu flow steps.json --site channels         # 单次跑完多步闭环剧本
jcu autopilot "进入内容数据明细并导出表格"    # 自主视觉导航并保存报表

# 方式 B：供 Dify / Coze / n8n / LangGraph / Docker 容器 Agent 远程调用
jcu serve --host 127.0.0.1 --port 8765 --token YOUR_SECRET
# -> OpenAPI 3.1 导入地址 : http://127.0.0.1:8765/openapi.json
# -> Streamable HTTP MCP : http://127.0.0.1:8765/mcp
# -> 跨平台网页画中画接管台: http://127.0.0.1:8765/monitor
```

---

## 三端后台隔离桌面与环境变量配置（`.env` 热生效）

复制 `.env.example` 为 `.env` 并填入 `GEMINI_API_KEY`（支持保存即热生效，无需重启 MCP）：

```ini
GEMINI_API_KEY=你的_Gemini_API_Key
```

三端独立后台隔离桌面（零抢占主屏幕物理鼠标）运维命令：

```bash
# Linux (:99 TigerVNC + 120FPS GTK3/XShm 画中画悬浮窗)
./scripts/agent_desktop.sh status
./scripts/agent_desktop.sh monitor
./scripts/agent_desktop.sh view

# Windows (JCUAgent 本地多会话后台 Loopback RDP 桌面 + Web 画中画接管窗)
powershell -ExecutionPolicy Bypass -File scripts\agent_desktop_windows.ps1 -Action setup   # 首次管理员初始化
powershell -ExecutionPolicy Bypass -File scripts\agent_desktop_windows.ps1 -Action start
powershell -ExecutionPolicy Bypass -File scripts\agent_desktop_windows.ps1 -Action monitor

# macOS (jcu_agent 副账户后台 Screen Sharing VNC 会话 + Web 画中画接管窗)
sudo bash scripts/agent_desktop_macos.sh setup                                             # 首次管理员初始化
bash scripts/agent_desktop_macos.sh start
bash scripts/agent_desktop_macos.sh monitor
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
| `click` / `move_mouse` / `drag` / `scroll` | 基于自研人体运动学曲线与阻尼惯性滚轮的底层物理指针操控（绝不用于滑块验证码） |
| `type_text` / `press_key` | 防中文输入法干扰的 UTF-8 剪贴板输入与错峰修饰键和弦快捷键 |
| `list_windows` / `activate_window` | 列出当前 X11 桌面所有窗口（含 Chrome Profile 映射）或按 `window_id` / `title` 激活焦点 |
| `get_cursor_position` / `get_diagnostics` | 读取实时光标坐标及 X11、依赖二进制、API Key、会话耗时拆解遥测 |

---

## 开源许可（License）

本项目基于 [MIT License](LICENSE) 开源。
