"""Cross-platform OS detection, shortcut translation, Chrome discovery, and native backend loader."""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

# Common single-key application shortcuts that use Command (`Super_L`) on macOS instead of `Ctrl`
_MACOS_CMD_KEYS = frozenset(
    {
        "a",
        "c",
        "f",
        "l",
        "n",
        "o",
        "p",
        "q",
        "r",
        "s",
        "t",
        "v",
        "w",
        "x",
        "z",
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
        "9",
    }
)


def current_platform() -> str:
    """Return normalized OS identifier: `'linux'`, `'windows'`, or `'macos'`."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def translate_shortcut_for_os(chord: str, platform_name: str | None = None) -> str:
    """Translate standard `ctrl+<key>` app shortcuts to `super+<key>` (`Command`) on macOS.

    Preserves `ctrl+Tab` / `ctrl+shift+Tab` (which remain Control-Tab in macOS browsers)
    and leaves explicit `super+...` or `cmd+...` chords intact.
    """
    plat = platform_name or current_platform()
    raw = (chord or "").strip()
    if not raw or plat != "macos":
        return raw

    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if len(parts) == 2 and parts[0].lower() in ("ctrl", "control"):
        key_low = parts[1].lower()
        if key_low in _MACOS_CMD_KEYS:
            return f"super+{parts[1]}"
    if (
        len(parts) == 3
        and {parts[0].lower(), parts[1].lower()} == {"ctrl", "shift"}
        and parts[2].lower() in ("t", "z", "n", "w")
    ):
        return f"super+shift+{parts[2]}"
    return raw


def default_host_chrome_user_data_dir(platform_name: str | None = None) -> Path:
    """Return the user's primary Chrome User Data directory for the given OS."""
    plat = platform_name or current_platform()
    if plat == "windows":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        chrome_ud = base / "Google" / "Chrome" / "User Data"
        edge_ud = base / "Microsoft" / "Edge" / "User Data"
        if not chrome_ud.exists() and edge_ud.exists():
            return edge_ud
        return chrome_ud
    if plat == "macos":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    return Path.home() / ".config" / "google-chrome"


def find_chrome_binary(platform_name: str | None = None) -> str:
    """Locate Google Chrome / Chromium executable across Linux, Windows, and macOS."""
    plat = platform_name or current_platform()
    env_override = os.environ.get("JCU_CHROME_BINARY", "").strip()
    if env_override and os.path.exists(env_override):
        return env_override

    if plat == "windows":
        win_candidates = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
            / "Google"
            / "Chrome"
            / "Application"
            / "chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
            / "Google"
            / "Chrome"
            / "Application"
            / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Google"
            / "Chrome"
            / "Application"
            / "chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
            / "Microsoft"
            / "Edge"
            / "Application"
            / "msedge.exe",
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
            / "Microsoft"
            / "Edge"
            / "Application"
            / "msedge.exe",
        ]
        for c in win_candidates:
            if c.is_file():
                return str(c)
        return shutil.which("chrome") or shutil.which("msedge") or "chrome.exe"

    if plat == "macos":
        mac_candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
        for c in mac_candidates:
            if os.path.exists(c):
                return c
        return shutil.which("google-chrome") or "Google Chrome"

    linux_candidates = [
        "/opt/google/chrome/chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/microsoft-edge",
        "/usr/bin/brave-browser",
    ]
    for c in linux_candidates:
        if os.path.exists(c):
            return c
    return shutil.which("google-chrome") or shutil.which("chromium") or "google-chrome"


class PhysicalCursorYieldGuard:
    """Detects unexpected physical human mouse movement during host-desktop glides and yields gracefully."""

    def __init__(self, drift_threshold_px: int = 45, yield_pause_sec: float = 1.6) -> None:
        self.drift_threshold_px = drift_threshold_px
        self.yield_pause_sec = yield_pause_sec
        self._expected_xy: tuple[int, int] | None = None

    def record_expected(self, x: int, y: int) -> None:
        self._expected_xy = (int(x), int(y))

    def clear(self) -> None:
        self._expected_xy = None

    def check_and_yield_if_human_moved(self, actual_xy: tuple[int, int]) -> bool:
        if self._expected_xy is None:
            return False
        ex, ey = self._expected_xy
        ax, ay = int(actual_xy[0]), int(actual_xy[1])
        if ((ax - ex) ** 2 + (ay - ey) ** 2) ** 0.5 > self.drift_threshold_px:
            time.sleep(self.yield_pause_sec)
            self._expected_xy = (ax, ay)
            return True
        return False


_BACKEND_SINGLETON: Any = None


def get_native_backend() -> Any:
    """Lazily instantiate the native OS backend on Windows (`win32`) or macOS (`darwin`)."""
    global _BACKEND_SINGLETON
    if _BACKEND_SINGLETON is not None:
        return _BACKEND_SINGLETON
    plat = current_platform()
    if plat == "windows":
        from .windows_win32 import WindowsWin32Backend

        _BACKEND_SINGLETON = WindowsWin32Backend()
    elif plat == "macos":
        from .macos_quartz import MacOSQuartzBackend

        _BACKEND_SINGLETON = MacOSQuartzBackend()
    else:
        _BACKEND_SINGLETON = None
    return _BACKEND_SINGLETON
