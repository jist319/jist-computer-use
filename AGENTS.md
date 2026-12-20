---
description: Workspace architecture, MCP stdio constraints, logging conventions, and anti-risk-control design rules for JistComputerUse.
---

# JistComputerUse Workspace Rules

This repository implements **`JistComputerUse`** (**`jist-computer-use`**, shorthand **`JCU`**), a stealth human-trajectory Linux X11 Model Context Protocol (MCP) Server designed for Google Antigravity on Debian X11 (`DISPLAY=:99` virtual background desktop & `DISPLAY=:1` host desktop).

## 1. Repository Architecture

- `server.py`: Thin MCP `stdio` entrypoint registered in `~/.gemini/config/mcp_config.json` (also supports `--doctor`, exposed via `jist-computer-use` and `jcu` CLI scripts).
- `assets/`: Official `JistComputerUse` brand visuals (`banner.jpg`, `logo.jpg`, `icon.svg`, and transparent taskbar `icon.png` wired into `agent_monitor.py`).
- `jist_computer_use/`:
  - `config.py`: Environment-driven settings (`.env` / `JCU_*` variables with legacy `HCU_*` fallback aliases, log paths, rotation sizes, defaults).
  - `logger.py`: Dual-channel rotating logging (`logs/server.log` + structured `logs/actions.jsonl` + `logs/error_shots/`).
  - `x11_driver.py`: Persistent `python-xlib` (`XTEST`) pointer & staggered keyboard chord control with auto-reconnect, native biomechanical human trajectory pacing, `(0, 0)` physical fail-safe, inertial wheel scrolling, `mss` screenshots, and coordinate scaling.
  - `human_kinematics.py`: 2D truncated-Gaussian bounding-box landing, log-normal physiological micro-timing, staggered modifier-chord profiles, and damped multi-stroke scroll planning.
  - `desktop_ops.py`: Window discovery/focus (`wmctrl`/`xdotool`), clipboard UTF-8 paste (`xclip`), safe GTK/Portal file-chooser automation (`select_file_dialog`), OS GTK save-dialog auto-confirm (`confirm_save_dialog_impl`), Chrome tab concurrency, and `#hashtag` confirmation.
  - `screen_dom.py`: Local ONNX `RapidOCR` Screen DOM extractor (`extract_screen_dom`, `group_elements_into_rows`) converting `2560x1600` X11 frames into row-aligned `[#ID]` text & table maps (~0.5s, stdout-guarded, zero image tokens).
  - `decision_client.py` (with backward-compatible shim `jev_client.py`): Google Gemini Decisions API (`POST /v1beta/decisions`, `gemini-decision-2`, zero output tokens) client implementing **L1 pure-text RapidOCR DOM `choice + noul` (~100ms, 0 image upload)**, **L2 on-demand `15x15` (`A1..O15`) two-pass visual grid grounding** (with `3x3` probability-weighted sub-cell centroid interpolation), CAPTCHA/login-wall detection, and `SiteMemoryStore` (`logs/site_memory.json`).
  - `smart_flow.py`: Closed-loop Hybrid Screen DOM + System-1 `gemini-decision-2` + native human kinematics semantic pipeline & autonomous goal executor (`run_smart_flow`, `jev_autopilot`, `click_element`) with local System-1 auto-healing (`loading` wait / popup dismiss), same-screen multi-field batching, and final-publish guardrails.
  - `batch.py`: Single-turn multi-step `run_batch` execution engine (including `click_element` / `fill_element`) with per-step telemetry and error snapshots.
  - `concurrency.py`: Reentrant cross-process `fcntl.flock` display mutex (`$XDG_RUNTIME_DIR/jcu`), cooperative upload-wait lock yielding, and per-session Chrome window pinning/auto-isolation.
  - `mcp_server.py`: `MCPServer("jist-computer-use")` instance and all 22 tool wrappers (including `switch_display`).
- `scripts/`:
  - `agent_desktop.sh`: Isolated `2560x1600x24` `TigerVNC (:99)` + `Openbox` + `xcompmgr` + `xdg-dbus-proxy` (`gnome-keyring` pass-through + Portal block) + NVIDIA Vulkan Chrome manager.
  - `agent_monitor.py`: Non-focus-stealing `800x500` 120 FPS Zero-Copy XShm GTK3/Cairo Picture-in-Picture live monitor (`JCU · 后台 (:99)`) with brand icon, virtual cursor trail, and one-click takeover.
  - `sync_chrome_google.py`: Surgical online Google/YouTube cookie sync from host Chrome with DICE `AccountReconcilor` protection.
  - `doctor.py`: Non-intrusive X11, `GEMINI_API_KEY`, binary, trajectory, and MCP config health check.
  - `test_jev_vision.py`: Live X11 desktop Gemini Decision 2 (L1 pure-text + L2 `15x15` visual grid) benchmark (saves annotated preview to `logs/jev_last_preview.jpg` without moving cursor).
  - `log_report.py`: CLI analyzer for `logs/actions.jsonl` (quantifies local X11 execution ms, L1/L2 Decision API ms & input tokens, and LLM thinking wait gap ms).
- `tests/`: Unit test suite (`pytest`).

## 2. Hard Engineering Constraints

1. **MCP `stdio` Safety (CRITICAL)**:
   - `server.py` communicates over `stdio` JSON-RPC. **Never call `print()` or write to `sys.stdout` inside `jist_computer_use/`**.
   - Always log through `TELEMETRY` (`from jist_computer_use.logger import TELEMETRY`), which writes only to rotating files under `logs/` and `WARNING+` to `sys.stderr`.
2. **Stealth & Desktop Realism**:
   - Keep core desktop actuation pure X11 (`XTEST` + native biomechanical kinematics curves + `xdotool`/`xclip`). Do **not** inject CDP / WebDriver into the user's daily Chrome inside the core X11 driver, and do **not** enable global `AT-SPI2` synthetic click dependencies.
   - Preserve the physical top-left corner `(0, 0)` emergency fail-safe in all pointer movement loops, and keep coordinate clamping `>= 3 px` inside screen edges so synthetic glides never self-trigger the fail-safe.
3. **Browser URL-Bar Protection in `select_file_dialog`**:
   - Never send `Ctrl+L` blindly if no file-chooser dialog window appeared; in Chrome, `Ctrl+L` focuses the address bar and navigates away from the upload page. Keep `is_file_picker_window` / `_is_x11_transient_dialog` guards intact.
4. **Backward Compatibility & MCP Reloading**:
   - Keep existing MCP tool names and parameter schemas backward-compatible unless explicitly requested.
   - After modifying `jist_computer_use/`, remind the user (if testing live MCP calls) to refresh **Additional Options (`...`) > MCP Servers** in Antigravity so the long-lived `stdio` process reloads the updated code.
5. **Safety Boundaries**:
   - Never implement or execute CAPTCHA solving, slider verification dragging, or anti-bot challenge bypasses.

## 3. Verification Commands

Run these using `.venv/bin/python` after making changes:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python scripts/doctor.py
.venv/bin/python scripts/log_report.py
```
