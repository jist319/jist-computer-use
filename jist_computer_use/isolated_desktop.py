"""Cross-platform Isolated Background Desktop manager (Linux `:99`, Windows RDP, macOS VNC).

Provides zero-cursor-interference background GUI execution across all 3 operating systems:
- **Linux (`:99`)**: `TigerVNC (:99)` + `Openbox` + GTK3/XShm 120 FPS `agent_monitor.py` (`scripts/agent_desktop.sh`).
- **Windows (`win32:rdp`)**: Secondary local Windows user (`JCUAgent`) running an isolated background
  loopback RDP GUI session (`127.0.0.1`) with an in-session `jcu serve` worker (`127.0.0.1:8766`) and
  compact Chrome `--app` HTML5 Canvas PiP takeover monitor (`scripts/agent_desktop_windows.ps1`).
- **macOS (`macos:vnc`)**: Secondary local macOS user (`jcu_agent`) via Fast User Switching + native
  macOS Screen Sharing (`127.0.0.1:5900`) with an in-session `jcu serve` LaunchAgent (`127.0.0.1:8766`)
  and compact HTML5 Canvas PiP takeover monitor (`scripts/agent_desktop_macos.sh`).
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from .backends import current_platform, find_chrome_binary
from .config import SETTINGS, _default_user_config_dir
from .logger import TELEMETRY

DEFAULT_ISOLATED_WORKER_PORT = 8766


def get_isolated_session_config_path() -> Path:
    cfg_dir = _default_user_config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir / "isolated_session.json"


def load_or_create_isolated_session_config() -> dict[str, Any]:
    path = get_isolated_session_config_path()
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("token"):
                return data
        except Exception:
            pass
    plat = current_platform()
    cfg = {
        "platform": plat,
        "host": "127.0.0.1",
        "port": int(os.environ.get("JCU_ISOLATED_PORT", DEFAULT_ISOLATED_WORKER_PORT)),
        "token": os.environ.get("JCU_ISOLATED_TOKEN", "").strip() or secrets.token_urlsafe(24),
        "windows_user": "JCUAgent",
        "macos_user": "jcu_agent",
        "geometry": "2560x1600",
    }
    try:
        path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(path, 0o600)
    except OSError:
        pass
    return cfg


def probe_isolated_worker_health(host: str = "127.0.0.1", port: int = DEFAULT_ISOLATED_WORKER_PORT, timeout: float = 0.8) -> dict[str, Any] | None:
    url = f"http://{host}:{int(port)}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    return None


def ensure_isolated_session_running(display: str | None = None) -> bool:
    """Wake or verify the isolated background desktop across Linux, Windows, and macOS."""
    plat = current_platform()
    if plat == "linux":
        script = SETTINGS.project_root / "scripts" / "agent_desktop.sh"
        if not script.is_file():
            return False
        dpy = (display or ":99").strip()
        proc = subprocess.run(
            ["bash", str(script), "ensure", "--display", dpy],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15.0,
            check=False,
        )
        return proc.returncode == 0

    cfg = load_or_create_isolated_session_config()
    if probe_isolated_worker_health(cfg["host"], int(cfg["port"])) is not None:
        return True

    if plat == "windows":
        ps1 = SETTINGS.project_root / "scripts" / "agent_desktop_windows.ps1"
        if not ps1.is_file():
            return False
        pwsh = shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"
        try:
            proc = subprocess.run(
                [
                    pwsh,
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps1),
                    "-Action",
                    "ensure",
                    "-Port",
                    str(cfg["port"]),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20.0,
                check=False,
            )
            return proc.returncode == 0
        except Exception as exc:
            TELEMETRY.debug("Windows RDP isolated desktop auto-start skipped: %s", exc)
            return False

    if plat == "macos":
        sh_mac = SETTINGS.project_root / "scripts" / "agent_desktop_macos.sh"
        if not sh_mac.is_file():
            return False
        try:
            proc = subprocess.run(
                ["bash", str(sh_mac), "ensure", "--port", str(cfg["port"])],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15.0,
                check=False,
            )
            return proc.returncode == 0
        except Exception as exc:
            TELEMETRY.debug("macOS VNC isolated desktop auto-start skipped: %s", exc)
            return False
    return False


def open_cross_platform_pip_monitor(
    host: str = "127.0.0.1",
    port: int = DEFAULT_ISOLATED_WORKER_PORT,
    token: str = "",
) -> dict[str, Any]:
    """Open the compact PiP Live Monitor & Takeover window across Linux, Windows, and macOS."""
    plat = current_platform()
    if plat == "linux":
        script = SETTINGS.project_root / "scripts" / "agent_desktop.sh"
        if script.is_file():
            subprocess.Popen(
                ["bash", str(script), "monitor"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"ok": True, "platform": "linux", "mode": "gtk3_xshm_pip"}

    url = f"http://{host}:{int(port)}/monitor"
    if token:
        url = f"{url}?token={token}"
    chrome_bin = find_chrome_binary(plat)
    if chrome_bin and (os.path.exists(chrome_bin) or shutil.which(chrome_bin)):
        popen_kw: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            popen_kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        else:
            popen_kw["start_new_session"] = True
        subprocess.Popen(
            [
                chrome_bin,
                f"--app={url}",
                "--window-size=860,560",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            **popen_kw,
        )
        return {"ok": True, "platform": plat, "mode": "chrome_app_pip", "url": url}

    webbrowser.open(url)
    return {"ok": True, "platform": plat, "mode": "browser_tab_pip", "url": url}


def get_isolated_desktop_status() -> dict[str, Any]:
    """Return structured status of the platform's isolated background desktop."""
    plat = current_platform()
    if plat == "linux":
        script = SETTINGS.project_root / "scripts" / "agent_desktop.sh"
        out = ""
        if script.is_file():
            proc = subprocess.run(
                ["bash", str(script), "status"],
                capture_output=True,
                text=True,
                timeout=8.0,
                check=False,
            )
            out = proc.stdout.strip()
        return {
            "platform": "linux",
            "mechanism": "TigerVNC (:99) + Openbox + GTK3 XShm 120FPS PiP",
            "running": "[RUNNING]" in out,
            "detail": out,
        }

    cfg = load_or_create_isolated_session_config()
    health = probe_isolated_worker_health(cfg["host"], int(cfg["port"]))
    if plat == "windows":
        return {
            "platform": "windows",
            "mechanism": "Multi-Session Loopback RDP (JCUAgent) + Web Canvas PiP",
            "worker_endpoint": f"http://{cfg['host']}:{cfg['port']}",
            "running": health is not None,
            "worker_health": health,
            "setup_command": r"powershell -ExecutionPolicy Bypass -File scripts\agent_desktop_windows.ps1 -Action setup",
        }
    return {
        "platform": "macos",
        "mechanism": "Secondary macOS User (jcu_agent) + Native Screen Sharing VNC + Web Canvas PiP",
        "worker_endpoint": f"http://{cfg['host']}:{cfg['port']}",
        "running": health is not None,
        "worker_health": health,
        "setup_command": "sudo bash scripts/agent_desktop_macos.sh setup",
    }
