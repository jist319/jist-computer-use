<p align="center">
  <img src="assets/banner.jpg" alt="JistComputerUse — Stealth Human-Trajectory Desktop Autopilot for AI Agents" width="100%" />
</p>

<h1 align="center">JistComputerUse (<code>jist-computer-use</code> · v3.0.0)</h1>

<p align="center">
  <strong>Zero-CDP · Cross-Platform (Linux / Windows / macOS) · Universal AI Agent Isolated Desktop Autopilot</strong><br/>
  <em>120 FPS PiP Takeover · Local ONNX RapidOCR Screen DOM · Gemini Decision 2 Reflex Grounding · Biomechanical Human Kinematics</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/OS-Linux%20%7C%20Windows%20%7C%20macOS-FCC624" alt="OS: Linux | Windows | macOS" />
  <img src="https://img.shields.io/badge/Agents-MCP%20%7C%20CLI%20%7C%20OpenAPI-6B46C1" alt="Agents: MCP | CLI | OpenAPI" />
  <img src="https://img.shields.io/badge/Vision-RapidOCR%20%2B%20Gemini%20Decision%202-0F9D58" alt="Vision: RapidOCR + Gemini Decision 2" />
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong>
</p>

---

**JistComputerUse** (**JCU**, ID: `jist-computer-use`) is a high-speed, zero-CDP, human-trajectory desktop automation engine for **Linux, Windows 10/11, and macOS 13+**, built to work across **every major AI Agent** — including **Google Antigravity, Claude Code, Claude Desktop, OpenAI Codex CLI, Cursor, Windsurf, Gemini CLI, VS Code Copilot, Cline, Roo Code, Trae, OpenClaw, Dify, Coze, and n8n**.

It unifies **3-OS Isolated Background Desktops (with 120 FPS Picture-in-Picture monitoring & one-click takeover)**, **Local ONNX `RapidOCR` Structured Screen DOM**, **Google `gemini-decision-2` L1/L2 Zero-Output-Token Reflex Grounding**, and **Native Biomechanical Mouse & Keyboard Kinematics** — delivering **5–12x faster** multi-step execution in background RAM with **100% zero browser CDP / WebDriver fingerprints**.

<p align="center">
  <img src="assets/demo.gif" alt="JistComputerUse v3.0 Real-Machine Live Execution Demo" width="100%" />
</p>
<p align="center">
  <sub>🎬 Live Real-Machine Recording: ① L1 Pure-Text Grounding + 1-Second Native File Dialog Selection · ② Fitts Wrist-Arc Trajectory + 2D Gaussian Box Landing + Title & Hashtag Entry · ③ L2 15x15 Visual Grid Escalation on Unlabeled Toggle Switch · ④ Cross-Tab Live GitHub Browsing & 0-Image-Token Screen DOM (<a href="assets/demo.mp4">Watch 720p HD MP4</a>)</sub>
</p>

---

## 🤖 One-Click Setup Prompt for Any AI Agent (Recommended)

Skip manual terminal setup — **copy the prompt below and paste it directly into any AI Agent you use** (Antigravity, Claude Code, Codex CLI, Cursor, Windsurf, Trae, OpenClaw, Cline, Roo Code, etc.). Your AI will auto-detect your OS (Windows / macOS / Linux distro), install JistComputerUse, inject the high-speed playbooks, and interactively guide you through any missing API key or OS permission:

```text
Please auto-detect my OS (Windows / macOS / Linux) and install & configure JistComputerUse (https://github.com/jist319/jist-computer-use.git) on my machine:
1. Clone the repository into an appropriate directory and create a Python virtual environment `.venv`:
   - On Linux / macOS: run `.venv/bin/pip install -e ".[dev]"`;
   - On Windows PowerShell: run `.\.venv\Scripts\pip install -e ".[dev]"`.
2. Run `jcu install --agent auto` from `.venv` (`.\.venv\Scripts\jcu install --agent auto` on Windows) to automatically register the `jist-computer-use` MCP server and inject the high-speed anti-risk-control Skills/Rules into all detected AI Agents on my machine.
3. Run `jcu doctor` to inspect my environment and guide me step-by-step through any remaining items:
   - [Linux System Packages]: If Linux X11/TigerVNC helpers (`xdotool`, `wmctrl`, `xclip`, `tigervnc`, `openbox`) are missing, use the distro-specific install command (`apt` / `dnf` / `pacman` / `zypper`) printed by `jcu doctor`.
   - [Decision Model API Key]: If `GEMINI_API_KEY` is not configured yet (used by `gemini-decision-2` for ~100ms zero-output-token L1/L2 UI localization), share https://aistudio.google.com/apikey with me, wait for me to paste my key in chat, and save it cleanly in UTF-8 via `jcu config --set-key <MY_KEY>` (hot-reloads immediately without restarting MCP).
   - [macOS Permissions & Optional Isolated Desktop]: On macOS, if Accessibility or Screen Recording is `false`, run `jcu doctor --open-permissions` to pop open the exact "System Settings -> Privacy & Security" pane so I can toggle my Terminal/IDE on. On Windows Pro or macOS, mention that host-desktop mode works immediately out of the box, or I can optionally run `scripts/agent_desktop_windows.ps1 -Action setup` (Admin PowerShell) or `sudo bash scripts/agent_desktop_macos.sh setup` for a zero-cursor-interference background desktop.
4. Re-run `jcu doctor` to confirm everything is READY, then remind me to refresh MCP Servers in my IDE/Agent so we can start.
```

---

## 🔑 Post-Download Configuration Checklist

| Item | Required? | Purpose & Setup Guide |
| :--- | :--- | :--- |
| **`GEMINI_API_KEY`**<br/>(Decision Model API) | **Highly Recommended**<br/>(Required for semantic `locate_*` & `autopilot`) | Powers Google **`gemini-decision-2`** reflex grounding: L1 pure-text DOM matching (`~100ms`, **0 image upload**) + L2 `15x15` visual grid grounding (`~280ms`), with **0 output tokens**.<br/>👉 **Get a Key**: Create one at **[Google AI Studio](https://aistudio.google.com/apikey)**.<br/>👉 **Configure**: Copy `.env.example` to `.env` (or `~/.config/jist-computer-use/.env` / Windows `%APPDATA%\JistComputerUse\.env`) and set `GEMINI_API_KEY=your_key` — **hot-reloads dynamically on save with zero MCP restart!**<br/>💡 *Built-in AI Auto-Guidance: Once `jcu install` injects the rules/skills, if you forget to set `GEMINI_API_KEY`, your AI Agent will automatically send you the link and offer to save it for you. Pure-local `get_screen_map` + `click_element` (`RapidOCR` ONNX) works 100% offline even without a key.* |
| **Linux X11 / TigerVNC Packages** | Required on Linux | Installing `xdotool wmctrl xclip tigervnc-standalone-server openbox` enables automatic `:99` **120 FPS** isolated background virtual desktop wake-up and zero-copy XShm PiP monitoring. |
| **macOS Accessibility & Screen Recording** | Required on macOS | Grant **Accessibility** and **Screen Recording** permissions to your Terminal or Agent IDE under **System Settings -> Privacy & Security** (`jcu doctor` checks both automatically). |
| **Windows / macOS Background Isolated Desktop** | Optional Enhancement | Host-desktop mode works out of the box with zero admin setup (including physical mouse movement auto-yield protection). For 100% cursor isolation like Linux `:99`, run the one-time setup script to enable Windows `JCUAgent` Multi-Session Loopback RDP or macOS `jcu_agent` Secondary-User Screen Sharing VNC. |

---

## ✨ Core Architecture Highlights

1. **3-OS Isolated Background Desktops + 120 FPS PiP Live Monitor & Takeover (`isolated_desktop.py` / `/monitor`)**
   - **Linux (`:99`)**: Isolated `2560x1600x24` `TigerVNC (:99)` + `Openbox` + Vulkan GPU-accelerated Chrome + **120 FPS** POSIX MIT-SHM (`XShmGetImage`) zero-copy floating PiP monitor (`agent_monitor.py`) with virtual cursor trail and one-click in-place keyboard/mouse/IME takeover.
   - **Windows (`win32:rdp`)**: Secondary local Windows GUI session (`JCUAgent`) over Multi-Session Loopback RDP (`127.0.0.1`, `agent_desktop_windows.ps1`) + HTML5 Canvas Live PiP & Takeover window — **zero interference** with your primary physical mouse, focus, or clipboard.
   - **macOS (`macos:vnc`)**: Secondary local macOS GUI user (`jcu_agent`) via Fast User Switching + native Screen Sharing VNC (`agent_desktop_macos.sh`) + HTML5 Canvas PiP & Takeover window.
   - **Cross-Process Concurrency & Idle Hibernation**: Reentrant OS file mutex (`fcntl.flock` on POSIX / `msvcrt.locking` on Windows), single-window-per-profile Chrome tab reuse & >10m stale tab rotation, cooperative lock yielding during uploads, and automatic 25-minute idle Chrome hibernation.

2. **4-in-1 Universal AI Agent Integration (`jcu install` / `stdio MCP` / `CLI` / `OpenAPI 3.1`)**
   - **`jcu install --agent auto|all`**: Auto-detects and non-destructively configures **11 major AI Agents** (Antigravity, Claude Code, Claude Desktop, OpenAI Codex CLI, Cursor, Windsurf, Gemini CLI, VS Code Copilot, Cline, Roo Code, Trae) with both MCP server entries and agent-native playbooks (`SKILL.md` / `.mdc` / `instructions.md`).
   - **Protocol-Embedded Playbooks**: Built-in MCP `Prompts` and `Resources` (`jcu://playbook/*`) deliver `run_smart_flow` batching best practices over the MCP wire to any standard client.
   - **Full `jcu` CLI + `jcu serve` OpenAPI 3.1 / Streamable HTTP Server**: Terminal agents (OpenClaw, Aider, SWE-agent) invoke `jcu map` / `jcu click` / `jcu flow` directly, while Dify, Coze, n8n, LangGraph, and Dockerized agents import `http://127.0.0.1:8765/openapi.json` or connect to `/mcp`.

3. **Local ONNX Screen DOM + `gemini-decision-2` Two-Tier Reflex Grounding (`60s -> ~0.5s`)**
   - **Local Structured Screen DOM (`screen_dom.py`)**: CPU-local ONNX `RapidOCR` converts `2560x1600` frames into row-aligned `[#1]..[#N]` UI elements and data tables in `~0.5s` (**0 image tokens**).
   - **L1 Pure-Text Grounding (`~100ms`, 0 image upload) + L2 On-Demand `15x15` Visual Grid (`~280ms`)**: Chains 6–12 semantic steps (`locate_and_click`, `locate_and_fill`, `locate_and_hover`, `wait_until_text`, `scroll_to_text`, `autonomous_goal`) inside **one `run_smart_flow` call**, auto-escalating unlabeled icons/switches/blank inputs to 2-pass `15x15` (`A1..O15`) visual grid grounding (`±5px` sub-cell centroid interpolation) with local auto-healing for loading states and popups.

4. **Zero-CDP 3-OS Native Human Kinematics (`XTEST` / `Win32 SendInput` / `Quartz CGEvent`)**
   - Native biomechanical trajectory synthesizer (`HumanTrajectoryController`: Fitts's Law + asymmetric Minimum-Jerk wrist-pivot arc + Ornstein-Uhlenbeck physiological hand tremor), 2D truncated-Gaussian bounding-box landing, staggered modifier key chords (`Ctrl` auto-translated to `Command ⌘` on macOS), and damped multi-stroke inertial scrolling.
   - Hardware DPI/Retina exactness: Windows **Per-Monitor DPI Awareness V2** and macOS **Retina `2x` backing-scale** reconciliation.
   - Guarded 1-Second Native File Dialog Selection (anti-URL-bar-overwrite): Linux GTK/Portal modal check + `Ctrl+L`, Windows `#32770` class check + `Alt+N`, macOS `AXSheet` check + `Cmd+Shift+G`.

5. **Dual-Channel Rotating Telemetry (`logs/`)**
   - Human-readable `logs/server.log`, structured `logs/actions.jsonl` (breaking down local execution ms, L1/L2 Decision API ms & tokens, and main-LLM thinking wait gaps via `scripts/log_report.py`), and automatic `logs/error_shots/` failure snapshots.

---

## 📂 Repository Structure

```text
JistComputerUse/
├── assets/                     # Brand visuals & live demo video (banner.jpg / demo.gif / demo.mp4 / logo.jpg / icon.*)
├── AGENTS.md                   # Workspace engineering rules & architecture invariants
├── LICENSE                     # MIT License
├── ROADMAP.md                  # Release milestones & roadmap
├── README.md                   # Chinese documentation (简体中文)
├── README_EN.md                # English documentation
├── pyproject.toml              # Package metadata, PEP 508 OS markers & CLI entrypoints (jist-computer-use / jcu)
├── requirements.txt            # Runtime dependencies
├── .env.example                # JCU_* environment configuration template (backward-compatible with HCU_*)
├── server.py                   # MCP stdio & CLI entrypoint
├── jist_computer_use/          # Core Python package
│   ├── backends/               # Cross-platform OS HAL (Windows Win32 SendInput, macOS Quartz CGEvent, shortcut mapper)
│   ├── config.py               # Cross-platform paths & hot-reloaded GEMINI_API_KEY configuration
│   ├── logger.py               # Dual rotating logs & automatic failure snapshots
│   ├── x11_driver.py           # Unified pointer/keyboard/capture facade & virtual/host display switching
│   ├── human_kinematics.py     # Fitts + Minimum-Jerk wrist-arc synthesizer, 2D Gaussian landing & damped scroll
│   ├── desktop_ops.py          # Window focus, clipboard paste, guarded file dialogs & single-window Chrome reuse
│   ├── concurrency.py          # Cross-process mutex (POSIX flock / Windows msvcrt) & per-session window pinning
│   ├── isolated_desktop.py     # 3-OS isolated background desktop controller (Linux :99, Win RDP, macOS VNC)
│   ├── screen_dom.py           # Local ONNX RapidOCR structured Screen DOM extractor
│   ├── decision_client.py      # Gemini Decision 2 (L1 pure-text + L2 15x15 visual grid) client & SiteMemoryStore
│   ├── smart_flow.py           # Closed-loop run_smart_flow / jev_autopilot / click_element execution engine
│   ├── batch.py                # Deterministic multi-step run_batch engine
│   ├── installer.py            # Universal 11-Agent MCP & Skill/Rule auto-installer (jcu install)
│   ├── cli.py                  # Full subcommand CLI (jcu mcp / doctor / install / serve / map / click / flow / ...)
│   ├── http_server.py          # Streamable HTTP MCP + OpenAPI 3.1 REST + HTML5 Canvas Live PiP Monitor (/monitor)
│   ├── playbooks.py            # Built-in high-speed playbooks & AI onboarding auto-guidance rules
│   └── mcp_server.py           # MCPServer("jist-computer-use") with 22 tools, Prompts & Resources
├── scripts/
│   ├── agent_desktop.sh        # Linux :99 TigerVNC + Openbox + Vulkan Chrome lifecycle manager
│   ├── agent_monitor.py        # Linux 120 FPS Zero-Copy XShm GTK3/Cairo PiP monitor & in-place takeover
│   ├── agent_desktop_windows.ps1 # Windows JCUAgent Multi-Session Loopback RDP isolated desktop manager
│   ├── agent_desktop_macos.sh  # macOS jcu_agent Secondary-User Screen Sharing VNC isolated desktop manager
│   ├── sync_chrome_google.py   # Surgical Google/YouTube cookie sync utility
│   ├── doctor.py               # Cross-platform display, binary, permission, trajectory & RapidOCR self-check
│   ├── install_customizations.py # Multi-agent customization installer wrapper
│   ├── log_report.py           # actions.jsonl latency & token breakdown analyzer
│   └── test_jev_vision.py      # Live desktop L1/L2 visual grounding benchmark
├── customizations/             # Global Rule & Skill source files
└── tests/                      # Cross-platform pytest unit test suite (verified on Ubuntu, Windows & macOS CI)
```

---

## 🚀 Quick Install (Linux / Windows / macOS)

```bash
# 1. Linux only (Debian / Ubuntu X11 & TigerVNC helpers; no system binaries needed on Windows or macOS)
sudo apt update && sudo apt install -y xdotool wmctrl xclip x11-utils tigervnc-standalone-server tigervnc-viewer openbox xcompmgr xdg-dbus-proxy

# 2. Create virtual environment & install (automatically pulls OS-specific native dependencies)
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"   # Windows PowerShell: .\.venv\Scripts\pip install -e ".[dev]"

# 3. Run cross-platform doctor & unit tests
.venv/bin/jcu doctor
.venv/bin/python -m pytest -q
```

---

## 🔌 Connect to All AI Agents (`jcu install` · CLI · OpenAPI)

Run the built-in multi-agent installer `jcu install` to detect installed AI Agents on your machine and configure both MCP entries and high-speed Skills/Rules:

```bash
# List all supported & detected AI Agents on this machine
.venv/bin/jcu install --list

# Auto-configure all detected Agents (Antigravity, Claude Code, Claude Desktop, Codex, Cursor, Windsurf, Gemini CLI, VS Code, Cline)
.venv/bin/jcu install --agent auto

# Or target specific Agents explicitly
.venv/bin/jcu install --agent claude-code,codex,cursor,antigravity
```

For non-MCP Agents, use the **CLI subcommands** or the **local OpenAPI 3.1 / Streamable HTTP server**:

```bash
# Mode A: Direct CLI subcommands for terminal/shell Agents (OpenClaw, Aider, SWE-agent)
jcu map                                     # Extract [#ID] pure-text Screen DOM in ~0.5s
jcu click 18 --fill "Post Title"            # 2D Gaussian human-trajectory click + text entry
jcu flow steps.json --site channels         # Execute a multi-step closed-loop JSON playbook
jcu autopilot "Open analytics & export CSV" # Autonomous navigation & file-save confirmation

# Mode B: Local HTTP server for Dify, Coze, n8n, LangGraph & Dockerized Agents
jcu serve --host 127.0.0.1 --port 8765 --token YOUR_SECRET
# -> OpenAPI 3.1 Schema  : http://127.0.0.1:8765/openapi.json
# -> Streamable HTTP MCP : http://127.0.0.1:8765/mcp
# -> Web Live PiP Monitor: http://127.0.0.1:8765/monitor
```

---

## 🛡️ 3-OS Isolated Background Desktops & `.env` Hot-Reload

Copy `.env.example` to `.env` and paste your `GEMINI_API_KEY` (hot-reloaded dynamically without restarting MCP):

```ini
GEMINI_API_KEY=your_gemini_api_key
```

Manage zero-cursor-interference background desktops across all three operating systems:

```bash
# Linux (:99 TigerVNC + 120 FPS Zero-Copy GTK3/XShm PiP Monitor)
./scripts/agent_desktop.sh status
./scripts/agent_desktop.sh monitor
./scripts/agent_desktop.sh view

# Windows (JCUAgent Multi-Session Loopback RDP Desktop + Web PiP Takeover Window)
powershell -ExecutionPolicy Bypass -File scripts\agent_desktop_windows.ps1 -Action setup   # One-time Admin setup
powershell -ExecutionPolicy Bypass -File scripts\agent_desktop_windows.ps1 -Action start
powershell -ExecutionPolicy Bypass -File scripts\agent_desktop_windows.ps1 -Action monitor

# macOS (jcu_agent Secondary-User Screen Sharing VNC Session + Web PiP Takeover Window)
sudo bash scripts/agent_desktop_macos.sh setup                                             # One-time Admin setup
bash scripts/agent_desktop_macos.sh start
bash scripts/agent_desktop_macos.sh monitor
```

---

## 🧰 MCP Tool Reference (22 Tools)

| Tool | Description |
| :--- | :--- |
| `run_smart_flow` | **Primary Multi-Step Engine**: Chains `locate_and_click`, `locate_and_fill`, `locate_and_hover`, `wait_until_text`, `scroll_to_text`, and `autonomous_goal` in one turn with local loading/popup auto-healing |
| `jev_autopilot` | **Hybrid Autonomous Navigator**: Reaches natural-language UI/analytics goals via local `RapidOCR + gemini-decision-2` and auto-confirms native file-save dialogs |
| `get_screen_map` | **Pure-Text Screen DOM**: Local ONNX `RapidOCR` (~0.5s) converts the screen into row-aligned `[#ID]` elements and tables (zero image tokens) |
| `click_element` | **Zero-Error `[#ID]` Actuation**: 2D Gaussian human-trajectory click on `#element_id` with optional hover, text fill, `#hashtags`, or file-dialog selection |
| `jev_inspect` | Parallel multi-target pixel localization, UI state checks, and CAPTCHA/login-wall detection via `gemini-decision-2` |
| `switch_display` | Dynamically switch between the isolated background desktop (`"virtual"`) and primary physical desktop (`"host"`) |
| `open_chrome_tabs` | Open URLs reusing a single window per Chrome `profile` (auto-rotates stale >10m tabs and isolates concurrent agent sessions) |
| `switch_chrome_tab` | Switch Chrome tabs (`1..9` index or `"next"` / `"prev"`) |
| `select_file_dialog` | Guarded 1-second file selection in native open/upload dialogs (Linux GTK `Ctrl+L`, Windows `#32770` `Alt+N`, macOS `Cmd+Shift+G`) |
| `add_hashtags` | Batch-enter creator `#hashtags` with platform-aware confirmation rules (WeChat Channels single-space, Bilibili Return pills, Kuaishou 4-tag cap) |
| `run_batch` | Execute deterministic multi-step mouse/keyboard sequences in one turn with automatic `logs/error_shots/` snapshots on failure |
| `screenshot` | Capture active desktop JPEG (`"standard"` `1280x800` or `"high"` `2560x1600`) with automatic coordinate scaling |
| `click` / `move_mouse` / `drag` / `scroll` | Low-level physical pointer actuation powered by biomechanical trajectories & damped inertial wheel scrolling (never used for CAPTCHAs) |
| `type_text` / `press_key` | IME-safe UTF-8 clipboard paste (with clipboard restore) & staggered modifier-chord shortcuts |
| `list_windows` / `activate_window` | Enumerate desktop windows (with Chrome profile mapping) or raise & focus by `window_id` / `title` |
| `get_cursor_position` / `get_diagnostics` | Query live pointer coordinates, OS permissions, binary checks, API key status, and session latency breakdown |

---

## 📄 License

Released under the [MIT License](LICENSE).
