"""Native macOS Quartz / CoreGraphics (`pyobjc-framework-Quartz`) desktop backend for macOS 13+.

Zero CDP, Retina-HiDPI accurate:
- Automatic Retina `backing_scale` reconciliation (`2880x1800` physical OCR pixels <-> `1440x900` Quartz points).
- `CGEventCreateMouseEvent` / `CGEventCreateScrollWheelEvent` / `CGEventCreateKeyboardEvent` HID injection.
- `pbcopy` / `pbpaste` UTF-8 clipboard save, `Cmd+V` paste, and restore.
- `CGWindowListCopyWindowInfo` window discovery + `NSOpenPanel` `Cmd+Shift+G` safe file picker.
- Built-in Accessibility (`AXIsProcessTrusted`) & Screen Recording permission diagnostics.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from typing import Any

from ..human_kinematics import (
    chord_timing_profile_s,
    lognormal_delay_s,
    multi_click_gap_s,
    parse_key_chord,
)

# macOS ANSI Virtual KeyCodes (Events.h)
_MAC_KEYCODES: dict[str, int] = {
    "a": 0x00,
    "s": 0x01,
    "d": 0x02,
    "f": 0x03,
    "h": 0x04,
    "g": 0x05,
    "z": 0x06,
    "x": 0x07,
    "c": 0x08,
    "v": 0x09,
    "b": 0x0B,
    "q": 0x0C,
    "w": 0x0D,
    "e": 0x0E,
    "r": 0x0F,
    "y": 0x10,
    "t": 0x11,
    "1": 0x12,
    "2": 0x13,
    "3": 0x14,
    "4": 0x15,
    "6": 0x16,
    "5": 0x17,
    "equal": 0x18,
    "=": 0x18,
    "9": 0x19,
    "7": 0x1A,
    "minus": 0x1B,
    "-": 0x1B,
    "8": 0x1C,
    "0": 0x1D,
    "]": 0x1E,
    "o": 0x1F,
    "u": 0x20,
    "[": 0x21,
    "i": 0x22,
    "p": 0x23,
    "Return": 0x24,
    "l": 0x25,
    "j": 0x26,
    "'": 0x27,
    "k": 0x28,
    "semicolon": 0x29,
    ";": 0x29,
    "\\": 0x2A,
    "comma": 0x2B,
    ",": 0x2B,
    "slash": 0x2C,
    "/": 0x2C,
    "n": 0x2D,
    "m": 0x2E,
    "period": 0x2F,
    ".": 0x2F,
    "Tab": 0x30,
    "space": 0x31,
    " ": 0x31,
    "grave": 0x32,
    "`": 0x32,
    "BackSpace": 0x33,
    "Escape": 0x35,
    "Super_L": 0x37,  # Command
    "Shift_L": 0x38,
    "Alt_L": 0x3A,  # Option
    "Control_L": 0x3B,
    "Shift_R": 0x3C,
    "Control_R": 0x3E,
    "F5": 0x60,
    "F6": 0x61,
    "F7": 0x62,
    "F3": 0x63,
    "F8": 0x64,
    "F9": 0x65,
    "F11": 0x67,
    "F10": 0x6D,
    "F12": 0x6F,
    "Home": 0x73,
    "Prior": 0x74,
    "Delete": 0x75,
    "F4": 0x76,
    "End": 0x77,
    "F2": 0x78,
    "Next": 0x79,
    "F1": 0x7A,
    "Left": 0x7B,
    "Right": 0x7C,
    "Down": 0x7D,
    "Up": 0x7E,
}

_SHIFTED_ASCII: dict[str, str] = {
    "!": "1",
    "@": "2",
    "#": "3",
    "$": "4",
    "%": "5",
    "^": "6",
    "&": "7",
    "*": "8",
    "(": "9",
    ")": "0",
    "_": "-",
    "+": "=",
    "{": "[",
    "}": "]",
    "|": "\\",
    ":": ";",
    '"': "'",
    "<": ",",
    ">": ".",
    "?": "/",
    "~": "`",
}


def resolve_macos_keycode(key_name: str) -> tuple[int | None, bool]:
    """Resolve semantic key name or ASCII char to `(mac_keycode, implicit_shift)`."""
    if key_name in _MAC_KEYCODES:
        return _MAC_KEYCODES[key_name], False
    if len(key_name) == 1:
        if key_name in _SHIFTED_ASCII:
            base = _SHIFTED_ASCII[key_name]
            return _MAC_KEYCODES.get(base), True
        if key_name.isalpha() and key_name.isupper():
            return _MAC_KEYCODES.get(key_name.lower()), True
        return _MAC_KEYCODES.get(key_name.lower()), False
    return None, False


class MacOSQuartzBackend:
    """Native macOS CoreGraphics / Quartz HID & Window Manager backend."""

    def __init__(self) -> None:
        self._quartz: Any = None
        self._his: Any = None
        self._drag_active: bool = False
        if sys.platform == "darwin":
            import Quartz  # type: ignore[import-not-found]

            self._quartz = Quartz
            try:
                import HIServices  # type: ignore[import-not-found]

                self._his = HIServices
            except Exception:
                self._his = None

    def check_permissions(self) -> dict[str, Any]:
        """Return macOS Accessibility & Screen Recording permission states without blocking."""
        if self._quartz is None:
            return {"accessibility": False, "screen_recording": False}
        ax_ok = True
        if self._his is not None and hasattr(self._his, "AXIsProcessTrusted"):
            try:
                ax_ok = bool(self._his.AXIsProcessTrusted())
            except Exception:
                ax_ok = True
        sr_ok = True
        if hasattr(self._quartz, "CGPreflightScreenCaptureAccess"):
            try:
                sr_ok = bool(self._quartz.CGPreflightScreenCaptureAccess())
            except Exception:
                sr_ok = True
        return {
            "accessibility": ax_ok,
            "screen_recording": sr_ok,
            "grant_hint": (
                "System Settings -> Privacy & Security -> grant Accessibility & Screen Recording "
                "to your Terminal / Agent IDE."
            ),
        }

    def _logical_and_physical_metrics(self) -> tuple[int, int, float]:
        """Return `(physical_px_w, physical_px_h, backing_scale)` for the primary display."""
        Q = self._quartz
        main_id = Q.CGMainDisplayID()
        lw = max(640, int(Q.CGDisplayPixelsWide(main_id)))
        lh = max(480, int(Q.CGDisplayPixelsHigh(main_id)))
        pw, ph = lw, lh
        try:
            mode = Q.CGDisplayCopyDisplayMode(main_id)
            if mode is not None:
                mpw = int(Q.CGDisplayModeGetPixelWidth(mode))
                mph = int(Q.CGDisplayModeGetPixelHeight(mode))
                if mpw >= lw and mph >= lh:
                    pw, ph = mpw, mph
        except Exception:
            pass
        scale = (pw / lw) if lw > 0 else 1.0
        return pw, ph, max(1.0, float(scale))

    def screen_size(self) -> tuple[int, int]:
        pw, ph, _ = self._logical_and_physical_metrics()
        return pw, ph

    def pointer_pos(self) -> tuple[int, int]:
        Q = self._quartz
        _, _, scale = self._logical_and_physical_metrics()
        ev = Q.CGEventCreate(None)
        loc = Q.CGEventGetLocation(ev)
        return round(float(loc.x) * scale), round(float(loc.y) * scale)

    def _to_quartz_point(self, px: int, py: int) -> tuple[float, float]:
        _, _, scale = self._logical_and_physical_metrics()
        return float(px) / scale, float(py) / scale

    def move_pointer_abs(self, x: int, y: int) -> None:
        Q = self._quartz
        lx, ly = self._to_quartz_point(x, y)
        ev_type = Q.kCGEventLeftMouseDragged if self._drag_active else Q.kCGEventMouseMoved
        ev = Q.CGEventCreateMouseEvent(None, ev_type, (lx, ly), Q.kCGMouseButtonLeft)
        Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def mouse_button(self, button: str, down: bool) -> None:
        Q = self._quartz
        px, py = self.pointer_pos()
        lx, ly = self._to_quartz_point(px, py)
        if button == "right":
            ev_type = Q.kCGEventRightMouseDown if down else Q.kCGEventRightMouseUp
            btn = Q.kCGMouseButtonRight
        elif button == "middle":
            ev_type = Q.kCGEventOtherMouseDown if down else Q.kCGEventOtherMouseUp
            btn = Q.kCGMouseButtonCenter
        else:
            ev_type = Q.kCGEventLeftMouseDown if down else Q.kCGEventLeftMouseUp
            btn = Q.kCGMouseButtonLeft
            self._drag_active = down
        ev = Q.CGEventCreateMouseEvent(None, ev_type, (lx, ly), btn)
        Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def button_click(self, button: str = "left", clicks: int = 1) -> None:
        Q = self._quartz
        px, py = self.pointer_pos()
        lx, ly = self._to_quartz_point(px, py)
        if button == "right":
            down_t, up_t, btn = (
                Q.kCGEventRightMouseDown,
                Q.kCGEventRightMouseUp,
                Q.kCGMouseButtonRight,
            )
        elif button == "middle":
            down_t, up_t, btn = (
                Q.kCGEventOtherMouseDown,
                Q.kCGEventOtherMouseUp,
                Q.kCGMouseButtonCenter,
            )
        else:
            down_t, up_t, btn = (
                Q.kCGEventLeftMouseDown,
                Q.kCGEventLeftMouseUp,
                Q.kCGMouseButtonLeft,
            )

        count = max(1, min(3, int(clicks)))
        for idx in range(1, count + 1):
            ev_down = Q.CGEventCreateMouseEvent(None, down_t, (lx, ly), btn)
            Q.CGEventSetIntegerValueField(ev_down, Q.kCGMouseEventClickState, idx)
            Q.CGEventPost(Q.kCGHIDEventTap, ev_down)
            time.sleep(lognormal_delay_s(58.0, sigma=0.28, min_ms=34.0, max_ms=128.0))
            ev_up = Q.CGEventCreateMouseEvent(None, up_t, (lx, ly), btn)
            Q.CGEventSetIntegerValueField(ev_up, Q.kCGMouseEventClickState, idx)
            Q.CGEventPost(Q.kCGHIDEventTap, ev_up)
            if idx < count:
                time.sleep(multi_click_gap_s())

    def scroll_notch(self, direction: str) -> None:
        Q = self._quartz
        if direction in ("up", "down"):
            dy = 3 if direction == "up" else -3
            ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 1, dy)
        else:
            dx = -3 if direction == "right" else 3
            ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 2, 0, dx)
        Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def _modifier_flag(self, mod_name: str) -> int:
        Q = self._quartz
        if mod_name == "Super_L":
            return int(Q.kCGEventFlagMaskCommand)
        if mod_name in ("Control_L", "Control_R"):
            return int(Q.kCGEventFlagMaskControl)
        if mod_name in ("Shift_L", "Shift_R"):
            return int(Q.kCGEventFlagMaskShift)
        if mod_name == "Alt_L":
            return int(Q.kCGEventFlagMaskAlternate)
        return 0

    def key_chord(self, chord: str) -> bool:
        from . import translate_shortcut_for_os

        Q = self._quartz
        eff_chord = translate_shortcut_for_os(chord, platform_name="macos")
        parsed = parse_key_chord(eff_chord)
        if parsed is None:
            return False
        mod_names, main_name = parsed
        main_kc, implicit_shift = resolve_macos_keycode(main_name)
        if main_kc is None:
            return False
        if implicit_shift and "Shift_L" not in mod_names and "Shift_R" not in mod_names:
            mod_names = [*mod_names, "Shift_L"]

        mod_kcs: list[tuple[int, int]] = []
        for m in mod_names:
            mkc = _MAC_KEYCODES.get(m)
            if mkc is None:
                return False
            mod_kcs.append((mkc, self._modifier_flag(m)))

        timings = chord_timing_profile_s()
        active_flags = 0
        pressed: list[tuple[int, int]] = []
        try:
            for mkc, mflag in mod_kcs:
                active_flags |= mflag
                ev_m = Q.CGEventCreateKeyboardEvent(None, mkc, True)
                Q.CGEventSetFlags(ev_m, active_flags)
                Q.CGEventPost(Q.kCGHIDEventTap, ev_m)
                pressed.append((mkc, mflag))
                time.sleep(timings["modifier_lead_s"])

            ev_d = Q.CGEventCreateKeyboardEvent(None, main_kc, True)
            if active_flags:
                Q.CGEventSetFlags(ev_d, active_flags)
            Q.CGEventPost(Q.kCGHIDEventTap, ev_d)
            time.sleep(timings["key_dwell_s"])

            ev_u = Q.CGEventCreateKeyboardEvent(None, main_kc, False)
            if active_flags:
                Q.CGEventSetFlags(ev_u, active_flags)
            Q.CGEventPost(Q.kCGHIDEventTap, ev_u)

            if pressed:
                time.sleep(timings["modifier_trail_s"])
        finally:
            for mkc, mflag in reversed(pressed):
                active_flags &= ~mflag
                ev_mu = Q.CGEventCreateKeyboardEvent(None, mkc, False)
                Q.CGEventSetFlags(ev_mu, active_flags)
                Q.CGEventPost(Q.kCGHIDEventTap, ev_mu)
                if len(pressed) > 1:
                    time.sleep(lognormal_delay_s(16.0, sigma=0.25, min_ms=8.0, max_ms=35.0))
        return True

    def type_ascii_char(self, ch: str) -> bool:
        if len(ch) != 1 or not (0x20 <= ord(ch) <= 0x7E):
            return False
        kc, needs_shift = resolve_macos_keycode(ch)
        if kc is None:
            return False
        if needs_shift:
            return self.key_chord(f"shift+{ch.lower() if ch.isalpha() else _SHIFTED_ASCII.get(ch, ch)}")
        return self.key_chord(ch)

    def paste_text(self, text: str) -> None:
        if not text:
            return
        prev: bytes | None = None
        if shutil.which("pbpaste"):
            try:
                prev = subprocess.check_output(["pbpaste"], stderr=subprocess.DEVNULL, timeout=1.0)
            except Exception:
                prev = None
        subprocess.run(
            ["pbcopy"],
            input=text.encode("utf-8"),
            check=True,
            timeout=2.0,
        )
        time.sleep(lognormal_delay_s(34.0, sigma=0.25, min_ms=20.0, max_ms=70.0))
        self.key_chord("super+v")
        time.sleep(lognormal_delay_s(82.0, sigma=0.25, min_ms=52.0, max_ms=145.0))
        if prev is not None and shutil.which("pbcopy"):
            try:
                subprocess.run(["pbcopy"], input=prev, check=False, timeout=1.0)
            except Exception:
                pass

    def list_windows(self) -> tuple[int | None, list[dict[str, Any]]]:
        Q = self._quartz
        _, _, scale = self._logical_and_physical_metrics()
        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        raw_list = Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []
        windows: list[dict[str, Any]] = []
        active_id: int | None = None

        for entry in raw_list:
            layer = int(entry.get("kCGWindowLayer", 0))
            if layer != 0:
                continue
            b = entry.get("kCGWindowBounds") or {}
            w = round(float(b.get("Width", 0)) * scale)
            h = round(float(b.get("Height", 0)) * scale)
            if w <= 24 or h <= 24:
                continue
            wid = int(entry.get("kCGWindowNumber", 0))
            owner = str(entry.get("kCGWindowOwnerName") or "")
            title = str(entry.get("kCGWindowName") or owner)
            pid = int(entry.get("kCGWindowOwnerPID", 0))
            wm_cls = "google-chrome.Google Chrome" if "chrome" in owner.lower() else owner
            is_front = active_id is None
            if is_front:
                active_id = wid
            windows.append(
                {
                    "window_id": wid,
                    "hex_id": hex(wid),
                    "workspace": 0,
                    "pid": pid,
                    "bounds": {
                        "x": round(float(b.get("X", 0)) * scale),
                        "y": round(float(b.get("Y", 0)) * scale),
                        "width": w,
                        "height": h,
                    },
                    "wm_class": wm_cls,
                    "owner_name": owner,
                    "title": title,
                    "focused": is_front,
                }
            )
        return active_id, windows

    def focus_window(self, window_id: int) -> bool:
        _, wins = self.list_windows()
        target = next((w for w in wins if int(w["window_id"]) == int(window_id)), None)
        if target is None:
            return False
        pid = int(target.get("pid") or 0)
        owner = str(target.get("owner_name") or "").replace('"', '\\"')
        if pid > 0:
            script = (
                f'tell application "System Events" to set frontmost of '
                f"(first process whose unix id is {pid}) to true"
            )
        else:
            script = f'tell application "{owner}" to activate'
        res = subprocess.run(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.5,
            check=False,
        )
        return res.returncode == 0

    def close_window(self, window_id: int) -> bool:
        if not self.focus_window(window_id):
            return True
        time.sleep(0.08)
        return self.key_chord("super+w")

    def _has_open_panel_or_sheet(self) -> bool:
        """Verify via macOS Accessibility AppleScript that an NSOpenPanel/NSSavePanel or AXSheet is active."""
        script = (
            'tell application "System Events"\n'
            "  set fp to first process whose frontmost is true\n"
            "  if (count of windows of fp) > 0 then\n"
            "    set w to window 1 of fp\n"
            "    if (count of sheets of w) > 0 then return \"YES\"\n"
            "    set subr to (subrole of w as text)\n"
            '    if subr contains "Dialog" then return "YES"\n'
            "  end if\n"
            '  return "NO"\n'
            "end tell"
        )
        try:
            out = subprocess.check_output(
                ["osascript", "-e", script],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
            ).strip()
            return out == "YES"
        except Exception:
            return False

    def select_file_in_open_dialog(
        self, abs_path: str, wait_for_dialog_ms: int = 2500
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.2, min(10.0, wait_for_dialog_ms / 1000.0))
        found = False
        while time.monotonic() < deadline:
            if self._has_open_panel_or_sheet():
                found = True
                break
            time.sleep(0.14)

        if not found:
            return {
                "ok": False,
                "action": "select_file_dialog",
                "error": (
                    f"macOS NSOpenPanel / AXSheet did not appear within {wait_for_dialog_ms}ms; "
                    "aborted Cmd+Shift+G to protect active window."
                ),
                "file_path": abs_path,
            }

        time.sleep(lognormal_delay_s(155.0, sigma=0.22, min_ms=110.0, max_ms=235.0))
        # Cmd+Shift+G opens the "Go to Folder / File" path bar inside NSOpenPanel
        self.key_chord("super+shift+g")
        time.sleep(lognormal_delay_s(210.0, sigma=0.22, min_ms=155.0, max_ms=310.0))
        self.paste_text(abs_path)
        time.sleep(lognormal_delay_s(160.0, sigma=0.22, min_ms=115.0, max_ms=245.0))
        self.key_chord("Return")
        time.sleep(lognormal_delay_s(340.0, sigma=0.20, min_ms=250.0, max_ms=470.0))
        self.key_chord("Return")
        time.sleep(lognormal_delay_s(300.0, sigma=0.20, min_ms=220.0, max_ms=420.0))
        return {
            "ok": True,
            "action": "select_file_dialog",
            "file_path": abs_path,
            "detected_dialog_window_id": 1,
        }
