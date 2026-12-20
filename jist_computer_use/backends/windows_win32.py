"""Native Win32 (`user32` / `kernel32` via `ctypes`) desktop backend for Windows 10/11 & Server.

Zero CDP, zero external `.exe` requirement:
- Per-Monitor DPI Awareness V2 (`SetProcessDpiAwarenessContext(-4)`) for 1:1 OCR pixel accuracy.
- Hardware `SendInput` absolute mouse movement, button press/release, wheel, and scan-code key chords.
- Native Win32 `CF_UNICODETEXT` clipboard save, paste, and restore.
- Native `EnumWindows` discovery, foreground thread-attach activation, and `#32770` safe file dialog control.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from typing import Any

from ..human_kinematics import (
    chord_timing_profile_s,
    lognormal_delay_s,
    multi_click_gap_s,
    parse_key_chord,
)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
WM_CLOSE = 0x0010
SW_RESTORE = 9
WHEEL_DELTA = 120

SM_CXSCREEN = 0
SM_CYSCREEN = 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

_VK_MAP: dict[str, int] = {
    "Control_L": 0xA2,
    "Control_R": 0xA3,
    "Shift_L": 0xA0,
    "Shift_R": 0xA1,
    "Alt_L": 0xA4,
    "Super_L": 0x5B,
    "Return": 0x0D,
    "Escape": 0x1B,
    "BackSpace": 0x08,
    "Tab": 0x09,
    "space": 0x20,
    "Delete": 0x2E,
    "Home": 0x24,
    "End": 0x23,
    "Prior": 0x21,
    "Next": 0x22,
    "Left": 0x25,
    "Up": 0x26,
    "Right": 0x27,
    "Down": 0x28,
    "grave": 0xC0,
    "minus": 0xBD,
    "equal": 0xBB,
    "slash": 0xBF,
    "period": 0xBE,
    "comma": 0xBC,
    "semicolon": 0xBA,
}
for _fn_i in range(1, 13):
    _VK_MAP[f"F{_fn_i}"] = 0x6F + _fn_i
    _VK_MAP[f"f{_fn_i}"] = 0x6F + _fn_i

_EXTENDED_VKS = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E, 0x5B, 0xA3})


if sys.platform == "win32":
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


def _enable_per_monitor_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def resolve_win32_vk(key_name: str) -> int | None:
    """Resolve X11/semantic key name to Win32 Virtual-Key code."""
    if key_name in _VK_MAP:
        return _VK_MAP[key_name]
    if len(key_name) == 1:
        ch = key_name.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
        if sys.platform == "win32":
            vk_scan = ctypes.windll.user32.VkKeyScanW(ord(key_name))
            if vk_scan != -1:
                return int(vk_scan & 0xFF)
    return None


class WindowsWin32Backend:
    """Hardware-level Win32 `SendInput` & Window Manager backend."""

    def __init__(self) -> None:
        _enable_per_monitor_dpi_awareness()
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None
        self._kernel32 = ctypes.windll.kernel32 if sys.platform == "win32" else None
        if self._kernel32 is not None:
            self._kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            self._kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
            self._kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
            self._kernel32.GlobalLock.restype = wintypes.LPVOID
            self._kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
            self._kernel32.GlobalUnlock.restype = wintypes.BOOL
            self._user32.GetClipboardData.argtypes = [wintypes.UINT]
            self._user32.GetClipboardData.restype = wintypes.HANDLE
            self._user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
            self._user32.SetClipboardData.restype = wintypes.HANDLE

    def screen_size(self) -> tuple[int, int]:
        vw = int(self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = int(self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if vw > 0 and vh > 0:
            return vw, vh
        return (
            max(640, int(self._user32.GetSystemMetrics(SM_CXSCREEN))),
            max(480, int(self._user32.GetSystemMetrics(SM_CYSCREEN))),
        )

    def pointer_pos(self) -> tuple[int, int]:
        pt = wintypes.POINT()
        if self._user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
        return 100, 100

    def move_pointer_abs(self, x: int, y: int) -> None:
        vx = int(self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        vy = int(self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        vw, vh = self.screen_size()
        norm_x = round(((int(x) - vx) * 65535) / max(1, vw - 1))
        norm_y = round(((int(y) - vy) * 65535) / max(1, vh - 1))
        norm_x = max(0, min(65535, norm_x))
        norm_y = max(0, min(65535, norm_y))

        inp = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=norm_x,
                    dy=norm_y,
                    mouseData=0,
                    dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )
        self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def mouse_button(self, button: str, down: bool) -> None:
        flag_map = {
            ("left", True): MOUSEEVENTF_LEFTDOWN,
            ("left", False): MOUSEEVENTF_LEFTUP,
            ("right", True): MOUSEEVENTF_RIGHTDOWN,
            ("right", False): MOUSEEVENTF_RIGHTUP,
            ("middle", True): MOUSEEVENTF_MIDDLEDOWN,
            ("middle", False): MOUSEEVENTF_MIDDLEUP,
        }
        flag = flag_map.get((button, down), MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP)
        inp = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=0)
            ),
        )
        self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def button_click(self, button: str = "left", clicks: int = 1) -> None:
        count = max(1, min(3, int(clicks)))
        for idx in range(count):
            self.mouse_button(button, True)
            time.sleep(lognormal_delay_s(58.0, sigma=0.28, min_ms=34.0, max_ms=128.0))
            self.mouse_button(button, False)
            if idx < count - 1:
                time.sleep(multi_click_gap_s())

    def scroll_notch(self, direction: str) -> None:
        if direction in ("up", "down"):
            flag = MOUSEEVENTF_WHEEL
            delta = WHEEL_DELTA if direction == "up" else -WHEEL_DELTA
        else:
            flag = MOUSEEVENTF_HWHEEL
            delta = WHEEL_DELTA if direction == "right" else -WHEEL_DELTA
        inp = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=wintypes.DWORD(delta & 0xFFFFFFFF),
                    dwFlags=flag,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )
        self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def _send_vk(self, vk: int, down: bool) -> None:
        scan = int(self._user32.MapVirtualKeyW(vk, 0))
        flags = 0 if down else KEYEVENTF_KEYUP
        if vk in _EXTENDED_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        inp = INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
            ),
        )
        self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def key_chord(self, chord: str) -> bool:
        parsed = parse_key_chord(chord)
        if parsed is None:
            return False
        mod_names, main_name = parsed
        if len(main_name) == 1 and main_name.isalpha() and main_name.isupper():
            if "Shift_L" not in mod_names and "Shift_R" not in mod_names:
                mod_names = [*mod_names, "Shift_L"]
            main_name = main_name.lower()

        mod_vks: list[int] = []
        for m in mod_names:
            vk = resolve_win32_vk(m)
            if vk is None:
                return False
            mod_vks.append(vk)

        main_vk = resolve_win32_vk(main_name)
        if main_vk is None:
            return False

        timings = chord_timing_profile_s()
        pressed: list[int] = []
        try:
            for mvk in mod_vks:
                self._send_vk(mvk, True)
                pressed.append(mvk)
                time.sleep(timings["modifier_lead_s"])
            self._send_vk(main_vk, True)
            time.sleep(timings["key_dwell_s"])
            self._send_vk(main_vk, False)
            if pressed:
                time.sleep(timings["modifier_trail_s"])
        finally:
            for mvk in reversed(pressed):
                self._send_vk(mvk, False)
                if len(pressed) > 1:
                    time.sleep(lognormal_delay_s(16.0, sigma=0.25, min_ms=8.0, max_ms=35.0))
        return True

    def type_ascii_char(self, ch: str) -> bool:
        if len(ch) != 1 or not (0x20 <= ord(ch) <= 0x7E):
            return False
        vk_scan = int(self._user32.VkKeyScanW(ord(ch)))
        if vk_scan == -1:
            return False
        vk = vk_scan & 0xFF
        shift_state = (vk_scan >> 8) & 0xFF
        needs_shift = bool(shift_state & 1)
        timings = chord_timing_profile_s()
        try:
            if needs_shift:
                self._send_vk(0xA0, True)
                time.sleep(timings["modifier_lead_s"])
            self._send_vk(vk, True)
            time.sleep(lognormal_delay_s(38.0, sigma=0.26, min_ms=20.0, max_ms=78.0))
            self._send_vk(vk, False)
            if needs_shift:
                time.sleep(timings["modifier_trail_s"])
        finally:
            if needs_shift:
                self._send_vk(0xA0, False)
        return True

    def get_clipboard_text(self) -> str | None:
        if not self._user32.OpenClipboard(None):
            return None
        try:
            handle = self._user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = self._kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self._kernel32.GlobalUnlock(handle)
        finally:
            self._user32.CloseClipboard()

    def set_clipboard_text(self, text: str) -> bool:
        encoded = text.encode("utf-16-le") + b"\x00\x00"
        for _ in range(5):
            if self._user32.OpenClipboard(None):
                break
            time.sleep(0.02)
        else:
            return False
        try:
            self._user32.EmptyClipboard()
            h_mem = self._kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
            if not h_mem:
                return False
            ptr = self._kernel32.GlobalLock(h_mem)
            if not ptr:
                return False
            ctypes.memmove(ptr, encoded, len(encoded))
            self._kernel32.GlobalUnlock(h_mem)
            return bool(self._user32.SetClipboardData(CF_UNICODETEXT, h_mem))
        finally:
            self._user32.CloseClipboard()

    def paste_text(self, text: str) -> None:
        if not text:
            return
        prev = self.get_clipboard_text()
        self.set_clipboard_text(text)
        time.sleep(lognormal_delay_s(34.0, sigma=0.25, min_ms=20.0, max_ms=70.0))
        self.key_chord("ctrl+v")
        time.sleep(lognormal_delay_s(82.0, sigma=0.25, min_ms=52.0, max_ms=145.0))
        if prev is not None:
            self.set_clipboard_text(prev)

    def _window_class_name(self, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(wintypes.HWND(hwnd), buf, 255)
        return buf.value

    def list_windows(self) -> tuple[int | None, list[dict[str, Any]]]:
        fg_hwnd = int(self._user32.GetForegroundWindow() or 0) or None
        windows: list[dict[str, Any]] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not self._user32.IsWindowVisible(hwnd):
                return True
            length = int(self._user32.GetWindowTextLengthW(hwnd))
            cls_name = self._window_class_name(hwnd)
            if length <= 0 and cls_name != "#32770":
                return True
            t_buf = ctypes.create_unicode_buffer(length + 2)
            self._user32.GetWindowTextW(hwnd, t_buf, length + 1)
            title = t_buf.value.strip()
            rect = wintypes.RECT()
            self._user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = int(rect.right - rect.left)
            h = int(rect.bottom - rect.top)
            if w <= 10 or h <= 10:
                return True
            pid = wintypes.DWORD(0)
            self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            wm_cls = cls_name
            if cls_name.startswith("Chrome_WidgetWin"):
                wm_cls = f"google-chrome.{cls_name}"
            wid = int(hwnd)
            windows.append(
                {
                    "window_id": wid,
                    "hex_id": hex(wid),
                    "workspace": 0,
                    "pid": int(pid.value),
                    "bounds": {"x": int(rect.left), "y": int(rect.top), "width": w, "height": h},
                    "wm_class": wm_cls,
                    "win32_class": cls_name,
                    "title": title,
                    "focused": (fg_hwnd == wid),
                }
            )
            return True

        self._user32.EnumWindows(WNDENUMPROC(_cb), 0)
        return fg_hwnd, windows

    def focus_window(self, window_id: int) -> bool:
        hwnd = wintypes.HWND(int(window_id))
        if not self._user32.IsWindow(hwnd):
            return False
        if self._user32.IsIconic(hwnd):
            self._user32.ShowWindow(hwnd, SW_RESTORE)
        fg = self._user32.GetForegroundWindow()
        cur_tid = self._kernel32.GetCurrentThreadId()
        fg_tid = self._user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached = bool(self._user32.AttachThreadInput(cur_tid, fg_tid, True))
            self._user32.BringWindowToTop(hwnd)
            self._user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                self._user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True

    def close_window(self, window_id: int) -> bool:
        hwnd = wintypes.HWND(int(window_id))
        if not self._user32.IsWindow(hwnd):
            return True
        self._user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return True

    def is_native_file_dialog(self, win: dict[str, Any]) -> bool:
        # Win32 Common Item Dialogs ALWAYS use class `#32770` — 100% deterministic!
        if str(win.get("win32_class", "")) == "#32770":
            return True
        return False

    def select_file_in_open_dialog(
        self, abs_path: str, wait_for_dialog_ms: int = 2500
    ) -> dict[str, Any]:
        win_path = os.path.normpath(abs_path)
        deadline = time.monotonic() + max(0.2, min(10.0, wait_for_dialog_ms / 1000.0))
        dialog_wid: int | None = None
        while time.monotonic() < deadline:
            fg_id, wins = self.list_windows()
            for w in wins:
                if self.is_native_file_dialog(w):
                    dialog_wid = int(w["window_id"])
                    if fg_id != dialog_wid:
                        self.focus_window(dialog_wid)
                    break
            if dialog_wid is not None:
                break
            time.sleep(0.12)

        if dialog_wid is None:
            return {
                "ok": False,
                "action": "select_file_dialog",
                "error": (
                    f"Win32 file dialog (#32770) did not appear within {wait_for_dialog_ms}ms; "
                    "aborted path paste to protect browser address bar."
                ),
                "file_path": win_path,
            }

        time.sleep(lognormal_delay_s(150.0, sigma=0.22, min_ms=105.0, max_ms=230.0))
        # Alt+N focuses the "File name(N):" edit control inside every Windows Open/Upload dialog
        self.key_chord("alt+n")
        time.sleep(lognormal_delay_s(120.0, sigma=0.22, min_ms=85.0, max_ms=190.0))
        self.paste_text(win_path)
        time.sleep(lognormal_delay_s(145.0, sigma=0.22, min_ms=100.0, max_ms=225.0))
        self.key_chord("Return")
        time.sleep(lognormal_delay_s(380.0, sigma=0.20, min_ms=280.0, max_ms=520.0))
        return {
            "ok": True,
            "action": "select_file_dialog",
            "file_path": win_path,
            "detected_dialog_window_id": dialog_wid,
        }
