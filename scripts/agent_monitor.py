#!/usr/bin/python3
"""Ultra-fast 120 FPS Zero-Copy XShm Picture-in-Picture monitor & in-place takeover for DISPLAY=:99.

Architecture (eliminates GTK UI-thread stalls & VNC compression lag):
- Captures `2560x1600` frames from `:99` via POSIX MIT-SHM (`XShmGetImage` in `libXext.so.6`,
  ~1.3 ms/frame) mapped zero-copy into a persistent `cairo.ImageSurface` (`FORMAT_RGB24`).
- Frame timer runs at `GLib.PRIORITY_LOW` (below `GDK_PRIORITY_EVENTS` and `GDK_PRIORITY_REDRAW`)
  so GTK mouse/keyboard events and window repaints NEVER queue behind frame grabs!
- In-place takeover (`[🖱️ 接管操作]` -> `[🟢 接管中 (点此退出)]`) injects mouse, wheel, keyboard,
  host Chinese IME (`Gtk.IMMulticontext`), and `:1 <-> :99` clipboard sync directly via C
  `libXtst.so.6` with 250 Hz motion coalescing.
"""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import cairo


def _x11_socket_exists(dpy: str) -> bool:
    """Fast pure-stdlib check whether a local X11 Unix socket exists for `:N`."""
    cleaned = (dpy or "").strip()
    if not cleaned.startswith(":"):
        return False
    num_part = cleaned[1:].split(".", 1)[0]
    if not num_part.isdigit():
        return False
    return os.path.exists(f"/tmp/.X11-unix/X{num_part}")


def _read_systemd_user_env() -> dict[str, str]:
    """Read DISPLAY/XAUTHORITY from `systemctl --user show-environment` when available."""
    out: dict[str, str] = {}
    if not shutil.which("systemctl"):
        return out
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "show-environment"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    if k in ("DISPLAY", "XAUTHORITY"):
                        out[k] = v.strip()
    except Exception:
        pass
    return out


def _resolve_live_host_display(requested: str, agent_display: str) -> str:
    """Resolve a live local X11 host display (`:0` / `:1` / ...) so stale `:1` configs never break GTK init."""
    agent_norm = (agent_display or ":99").strip()
    req = (requested or "").strip()
    if req and req.lower() != "auto" and req != agent_norm and _x11_socket_exists(req):
        return req

    candidates: list[str] = []
    cur_env = os.environ.get("DISPLAY", "").strip()
    if cur_env and cur_env != agent_norm:
        candidates.append(cur_env)

    sys_env = _read_systemd_user_env()
    if not os.environ.get("XAUTHORITY") and sys_env.get("XAUTHORITY"):
        if os.access(sys_env["XAUTHORITY"], os.R_OK):
            os.environ["XAUTHORITY"] = sys_env["XAUTHORITY"]
    sys_dpy = sys_env.get("DISPLAY", "").strip()
    if sys_dpy and sys_dpy != agent_norm:
        candidates.append(sys_dpy)

    uid = os.getuid()
    sock_nums: list[int] = []
    try:
        for entry in Path("/tmp/.X11-unix").iterdir():
            name = entry.name
            if not (name.startswith("X") and name[1:].isdigit()):
                continue
            num = int(name[1:])
            if num >= 90 or f":{num}" == agent_norm:
                continue
            try:
                if entry.stat().st_uid == uid:
                    sock_nums.append(num)
            except OSError:
                continue
    except OSError:
        pass
    for num in sorted(sock_nums):
        candidates.append(f":{num}")

    seen: set[str] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        if _x11_socket_exists(cand):
            return cand

    if req and req.lower() != "auto":
        return req
    return sys_dpy or cur_env or ":0"


def _preinit_x11_display_and_wmclass_env() -> None:
    """Configure DISPLAY & GDK_BACKEND=x11 BEFORE `from gi.repository import Gtk` triggers `gtk_init()`."""
    cli_host_dpy = ""
    cli_agent_dpy = os.environ.get("JCU_DISPLAY", os.environ.get("HCU_DISPLAY", ":99")).strip()
    argv = sys.argv[1:]
    for idx, tok in enumerate(argv):
        if tok == "--host-display" and idx + 1 < len(argv):
            cli_host_dpy = argv[idx + 1].strip()
        elif tok.startswith("--host-display="):
            cli_host_dpy = tok.split("=", 1)[1].strip()
        elif tok == "--agent-display" and idx + 1 < len(argv):
            cli_agent_dpy = argv[idx + 1].strip()
        elif tok.startswith("--agent-display="):
            cli_agent_dpy = tok.split("=", 1)[1].strip()
    requested = cli_host_dpy or os.environ.get(
        "JCU_HOST_DISPLAY", os.environ.get("HCU_HOST_DISPLAY", "auto")
    )
    os.environ["DISPLAY"] = _resolve_live_host_display(requested, cli_agent_dpy)
    os.environ["GDK_BACKEND"] = "x11"


_preinit_x11_display_and_wmclass_env()

import gi  # noqa: E402
from gi.repository import GLib  # noqa: E402

# Must run BEFORE importing Gtk/Gdk so gtk_init() sets WM_CLASS on BOTH WM_CLIENT_LEADER and Gtk.Window.
# Shield custom CLI flags (`--agent-display`, etc.) from `Gtk.init_check(sys.argv)` during import.
GLib.set_prgname("jist-computer-use")
GLib.set_application_name("JistComputerUse")
_saved_argv = list(sys.argv)
sys.argv = ["jist-computer-use"]
try:
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkX11", "3.0")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gdk, GdkPixbuf, GdkX11, Gtk, Pango, PangoCairo  # noqa: E402,F401
finally:
    sys.argv = _saved_argv

GLib.set_prgname("jist-computer-use")
try:
    Gdk.set_program_class("JistComputerUse")
except Exception:
    pass


class _XShmSegmentInfo(ctypes.Structure):
    _fields_ = [
        ("shmseg", ctypes.c_ulong),
        ("shmid", ctypes.c_int),
        ("shmaddr", ctypes.c_void_p),
        ("readOnly", ctypes.c_int),
    ]


class _XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int),
        ("data", ctypes.c_void_p),
        ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int),
        ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
    ]


class X11ShmAndXTestEngine:
    """Zero-copy MIT-SHM `2560x1600` frame grabber (~1.3ms) + C `libXtst` input injector."""

    XK_Shift_L = 0xFFE1
    XK_Control_L = 0xFFE3
    ZPIXMAP = 2
    IPC_PRIVATE = 0
    IPC_CREAT = 0o1000
    IPC_RMID = 0
    ALL_PLANES = 0xFFFFFFFF

    def __init__(self, display_name: str) -> None:
        self.display_name = display_name
        self._libc = ctypes.CDLL("libc.so.6")
        self._x11 = ctypes.CDLL("libX11.so.6")
        self._xext = ctypes.CDLL("libXext.so.6")
        self._xtst = ctypes.CDLL("libXtst.so.6")
        self._bind_signatures()

        self._dpy = self._x11.XOpenDisplay(display_name.encode("utf-8"))
        if not self._dpy:
            raise RuntimeError(f"XOpenDisplay failed for {display_name}")

        self._screen = int(self._x11.XDefaultScreen(self._dpy))
        self._root = int(self._x11.XRootWindow(self._dpy, self._screen))
        self._visual = self._x11.XDefaultVisual(self._dpy, self._screen)
        self._depth = int(self._x11.XDefaultDepth(self._dpy, self._screen))
        self.width = int(self._x11.XDisplayWidth(self._dpy, self._screen))
        self.height = int(self._x11.XDisplayHeight(self._dpy, self._screen))

        self._shminfo = _XShmSegmentInfo()
        self._ximg = None
        self._raw_buf = None
        self.surface: cairo.ImageSurface | None = None
        self._init_shm_surface(self.width, self.height)

        self._shift_kc = int(self._x11.XKeysymToKeycode(self._dpy, self.XK_Shift_L))
        self._ctrl_kc = int(self._x11.XKeysymToKeycode(self._dpy, self.XK_Control_L))
        self._v_kc = int(self._x11.XKeysymToKeycode(self._dpy, ord("v")))
        self._pressed_keys: set[int] = set()
        self._pressed_buttons: set[int] = set()
        self._last_sent_xy: tuple[int, int] = (-1, -1)
        self._last_motion_flush_ts: float = 0.0

    def _bind_signatures(self) -> None:
        x11 = self._x11
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
        x11.XDefaultScreen.restype = ctypes.c_int
        x11.XRootWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XRootWindow.restype = ctypes.c_ulong
        x11.XDefaultVisual.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XDefaultVisual.restype = ctypes.c_void_p
        x11.XDefaultDepth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XDefaultDepth.restype = ctypes.c_int
        x11.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XDisplayWidth.restype = ctypes.c_int
        x11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XDisplayHeight.restype = ctypes.c_int
        x11.XQueryPointer.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint),
        ]
        x11.XQueryPointer.restype = ctypes.c_int
        x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        x11.XkbKeycodeToKeysym.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ubyte,
            ctypes.c_int,
            ctypes.c_int,
        ]
        x11.XkbKeycodeToKeysym.restype = ctypes.c_ulong

        xext = self._xext
        xext.XShmCreateImage.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(_XShmSegmentInfo),
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        xext.XShmCreateImage.restype = ctypes.POINTER(_XImage)
        xext.XShmAttach.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XShmSegmentInfo)]
        xext.XShmAttach.restype = ctypes.c_int
        xext.XShmDetach.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XShmSegmentInfo)]
        xext.XShmGetImage.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(_XImage),
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        xext.XShmGetImage.restype = ctypes.c_int

        xtst = self._xtst
        xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]

        libc = self._libc
        libc.shmget.argtypes = [ctypes.c_int, ctypes.c_size_t, ctypes.c_int]
        libc.shmget.restype = ctypes.c_int
        libc.shmat.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        libc.shmat.restype = ctypes.c_void_p
        libc.shmdt.argtypes = [ctypes.c_void_p]
        libc.shmctl.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]

    def _init_shm_surface(self, w: int, h: int) -> None:
        ximg = self._xext.XShmCreateImage(
            self._dpy,
            self._visual,
            self._depth,
            self.ZPIXMAP,
            None,
            ctypes.byref(self._shminfo),
            w,
            h,
        )
        if not ximg:
            raise RuntimeError("XShmCreateImage failed")
        stride = int(ximg.contents.bytes_per_line)
        size = stride * int(ximg.contents.height)
        shmid = int(self._libc.shmget(self.IPC_PRIVATE, size, self.IPC_CREAT | 0o600))
        if shmid < 0:
            raise RuntimeError("shmget failed")
        shmaddr = self._libc.shmat(shmid, None, 0)
        if not shmaddr or shmaddr == ctypes.c_void_p(-1).value:
            raise RuntimeError("shmat failed")

        self._shminfo.shmid = shmid
        self._shminfo.shmaddr = shmaddr
        self._shminfo.readOnly = 0
        ximg.contents.data = shmaddr
        if not self._xext.XShmAttach(self._dpy, ctypes.byref(self._shminfo)):
            raise RuntimeError("XShmAttach failed")
        self._x11.XFlush(self._dpy)
        # Mark segment for automatic kernel cleanup as soon as processes detach/exit
        self._libc.shmctl(shmid, self.IPC_RMID, None)

        buf_type = ctypes.c_char * size
        self._raw_buf = buf_type.from_address(shmaddr)
        self._ximg = ximg
        self.surface = cairo.ImageSurface.create_for_data(
            memoryview(self._raw_buf),
            cairo.FORMAT_RGB24,
            w,
            h,
            stride,
        )

    def grab_frame(self) -> bool:
        """Grab full `2560x1600` desktop into shared memory (~1.3 ms, zero allocations)."""
        if not self._dpy or not self._ximg or self.surface is None:
            return False
        ok = int(
            self._xext.XShmGetImage(
                self._dpy, self._root, self._ximg, 0, 0, self.ALL_PLANES
            )
        )
        if not ok:
            return False
        self.surface.mark_dirty()
        return True

    def query_pointer(self) -> tuple[int, int] | None:
        if not self._dpy:
            return None
        root_ret = ctypes.c_ulong()
        child_ret = ctypes.c_ulong()
        rx = ctypes.c_int()
        ry = ctypes.c_int()
        wx = ctypes.c_int()
        wy = ctypes.c_int()
        mask = ctypes.c_uint()
        ok = self._x11.XQueryPointer(
            self._dpy,
            self._root,
            ctypes.byref(root_ret),
            ctypes.byref(child_ret),
            ctypes.byref(rx),
            ctypes.byref(ry),
            ctypes.byref(wx),
            ctypes.byref(wy),
            ctypes.byref(mask),
        )
        if not ok:
            return None
        return int(rx.value), int(ry.value)

    def move(self, x: int, y: int, *, force_flush: bool = False) -> None:
        if not self._dpy:
            return
        pt = (int(x), int(y))
        if pt == self._last_sent_xy and not force_flush:
            return
        now = time.monotonic()
        if not force_flush and (now - self._last_motion_flush_ts) < 0.004:
            # Coalesce 1000Hz gaming mouse bursts to 250Hz to avoid flooding X11 queue
            return
        self._last_sent_xy = pt
        self._last_motion_flush_ts = now
        self._xtst.XTestFakeMotionEvent(self._dpy, -1, pt[0], pt[1], 0)
        self._x11.XFlush(self._dpy)

    def button(self, btn: int, pressed: bool) -> None:
        if not self._dpy:
            return
        b = int(btn)
        self._xtst.XTestFakeButtonEvent(self._dpy, b, 1 if pressed else 0, 0)
        self._x11.XFlush(self._dpy)
        if pressed:
            self._pressed_buttons.add(b)
        else:
            self._pressed_buttons.discard(b)

    def wheel_click(self, btn: int) -> None:
        if not self._dpy:
            return
        b = int(btn)
        self._xtst.XTestFakeButtonEvent(self._dpy, b, 1, 0)
        self._xtst.XTestFakeButtonEvent(self._dpy, b, 0, 0)
        self._x11.XFlush(self._dpy)

    def keyval_event(self, keyval: int, pressed: bool) -> bool:
        if not self._dpy:
            return False
        kc = int(self._x11.XKeysymToKeycode(self._dpy, int(keyval)))
        if kc == 0:
            return False
        self._xtst.XTestFakeKeyEvent(self._dpy, kc, 1 if pressed else 0, 0)
        self._x11.XFlush(self._dpy)
        if pressed:
            self._pressed_keys.add(kc)
        else:
            self._pressed_keys.discard(kc)
        return True

    def tap_ascii_char(self, ch: str) -> bool:
        if not self._dpy or len(ch) != 1:
            return False
        kv = int(Gdk.unicode_to_keyval(ord(ch)))
        kc = int(self._x11.XKeysymToKeycode(self._dpy, kv))
        if kc == 0:
            return False
        ks_unshifted = int(self._x11.XkbKeycodeToKeysym(self._dpy, kc, 0, 0))
        ks_shifted = int(self._x11.XkbKeycodeToKeysym(self._dpy, kc, 0, 1))
        need_shift = (kv != ks_unshifted and kv == ks_shifted) and (
            self._shift_kc not in self._pressed_keys
        )
        if need_shift and self._shift_kc:
            self._xtst.XTestFakeKeyEvent(self._dpy, self._shift_kc, 1, 0)
        self._xtst.XTestFakeKeyEvent(self._dpy, kc, 1, 0)
        self._xtst.XTestFakeKeyEvent(self._dpy, kc, 0, 0)
        if need_shift and self._shift_kc:
            self._xtst.XTestFakeKeyEvent(self._dpy, self._shift_kc, 0, 0)
        self._x11.XFlush(self._dpy)
        return True

    def paste_utf8_text(self, text: str) -> None:
        if not self._dpy or not text:
            return
        self.set_remote_clipboard(text)
        if self._ctrl_kc and self._v_kc:
            ctrl_already = self._ctrl_kc in self._pressed_keys
            if not ctrl_already:
                self._xtst.XTestFakeKeyEvent(self._dpy, self._ctrl_kc, 1, 0)
            self._xtst.XTestFakeKeyEvent(self._dpy, self._v_kc, 1, 0)
            self._xtst.XTestFakeKeyEvent(self._dpy, self._v_kc, 0, 0)
            if not ctrl_already:
                self._xtst.XTestFakeKeyEvent(self._dpy, self._ctrl_kc, 0, 0)
            self._x11.XFlush(self._dpy)

    def set_remote_clipboard(self, text: str) -> None:
        env = dict(os.environ)
        env["DISPLAY"] = self.display_name
        try:
            subprocess.run(
                ["xclip", "-selection", "clipboard", "-i"],
                input=text.encode("utf-8"),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=0.5,
                check=False,
            )
        except Exception:
            pass

    def get_remote_clipboard(self) -> str | None:
        env = dict(os.environ)
        env["DISPLAY"] = self.display_name
        try:
            out = subprocess.check_output(
                ["xclip", "-selection", "clipboard", "-o"],
                env=env,
                stderr=subprocess.DEVNULL,
                timeout=0.5,
            )
            return out.decode("utf-8", errors="replace")
        except Exception:
            return None

    def release_all(self) -> None:
        if not self._dpy:
            return
        for b in list(self._pressed_buttons):
            self._xtst.XTestFakeButtonEvent(self._dpy, b, 0, 0)
        self._pressed_buttons.clear()
        for kc in list(self._pressed_keys):
            self._xtst.XTestFakeKeyEvent(self._dpy, kc, 0, 0)
        self._pressed_keys.clear()
        self._x11.XFlush(self._dpy)

    def close(self) -> None:
        if self._dpy:
            self.release_all()
            if self._shminfo.shmaddr:
                try:
                    self._xext.XShmDetach(self._dpy, ctypes.byref(self._shminfo))
                except Exception:
                    pass
                self.surface = None
                self._raw_buf = None
                try:
                    self._libc.shmdt(self._shminfo.shmaddr)
                except Exception:
                    pass
                self._shminfo.shmaddr = None
            self._x11.XCloseDisplay(self._dpy)
            self._dpy = None


def _is_agent_lock_held(agent_display: str) -> bool:
    safe_key = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in agent_display.strip())
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    base = Path(xdg) / "jcu" if (xdg and os.path.isdir(xdg)) else Path(f"/tmp/jcu_uid{os.getuid()}")
    lock_file = base / f"display_{safe_key}.lock"
    if not lock_file.is_file():
        return False
    fd = -1
    try:
        fd = os.open(str(lock_file), os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    except OSError:
        return False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


_DIRECT_PASSTHROUGH_KEYVALS = {
    Gdk.KEY_BackSpace,
    Gdk.KEY_Tab,
    Gdk.KEY_ISO_Left_Tab,
    Gdk.KEY_Return,
    Gdk.KEY_KP_Enter,
    Gdk.KEY_Escape,
    Gdk.KEY_Delete,
    Gdk.KEY_Insert,
    Gdk.KEY_Home,
    Gdk.KEY_End,
    Gdk.KEY_Page_Up,
    Gdk.KEY_Page_Down,
    Gdk.KEY_Left,
    Gdk.KEY_Up,
    Gdk.KEY_Right,
    Gdk.KEY_Down,
    Gdk.KEY_Shift_L,
    Gdk.KEY_Shift_R,
    Gdk.KEY_Control_L,
    Gdk.KEY_Control_R,
    Gdk.KEY_Alt_L,
    Gdk.KEY_Alt_R,
    Gdk.KEY_Meta_L,
    Gdk.KEY_Meta_R,
    Gdk.KEY_Super_L,
    Gdk.KEY_Super_R,
    Gdk.KEY_Caps_Lock,
    Gdk.KEY_F1,
    Gdk.KEY_F2,
    Gdk.KEY_F3,
    Gdk.KEY_F4,
    Gdk.KEY_F5,
    Gdk.KEY_F6,
    Gdk.KEY_F7,
    Gdk.KEY_F8,
    Gdk.KEY_F9,
    Gdk.KEY_F10,
    Gdk.KEY_F11,
    Gdk.KEY_F12,
}


_MONITOR_CSS = b"""
headerbar.jcu-hbar {
    background-image: linear-gradient(to bottom, #1a1f2b, #131720);
    background-color: #151923;
    border-bottom: 1px solid rgba(255, 255, 255, 0.09);
    box-shadow: none;
    min-height: 38px;
    padding: 0 8px;
}

headerbar.jcu-hbar label {
    color: #e6edf7;
}

.jcu-title {
    color: #f0f5fc;
    font-weight: 700;
    font-size: 12.5px;
    letter-spacing: 0.2px;
}

.jcu-badge {
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 999px;
    padding: 2px 10px 2px 8px;
}

.jcu-badge-busy {
    background-color: rgba(16, 185, 129, 0.15);
    border-color: rgba(52, 211, 153, 0.36);
}

.jcu-badge-takeover {
    background-color: rgba(16, 185, 129, 0.22);
    border-color: rgba(52, 211, 153, 0.50);
}

.jcu-badge-text {
    color: #9fb0c7;
    font-size: 11.5px;
    font-weight: 500;
}

.jcu-badge-busy .jcu-badge-text,
.jcu-badge-takeover .jcu-badge-text {
    color: #6ee7b7;
    font-weight: 600;
}

.jcu-dot {
    min-width: 7px;
    min-height: 7px;
    border-radius: 999px;
    background-color: #60a5fa;
}

.jcu-badge-busy .jcu-dot,
.jcu-badge-takeover .jcu-dot {
    background-color: #34d399;
}

button.jcu-pill {
    background-image: none;
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 999px;
    box-shadow: none;
    color: #d5dfee;
    min-height: 26px;
    padding: 0 11px;
    margin: 5px 2px;
    font-size: 12px;
    font-weight: 600;
    transition: all 140ms ease;
}

button.jcu-pill label,
button.jcu-pill image {
    color: inherit;
}

button.jcu-pill:hover {
    background-color: rgba(255, 255, 255, 0.13);
    border-color: rgba(255, 255, 255, 0.24);
    color: #ffffff;
}

button.jcu-pill:active {
    background-color: rgba(255, 255, 255, 0.18);
}

button.jcu-pin:checked {
    background-image: none;
    background-color: rgba(59, 130, 246, 0.22);
    border-color: rgba(96, 165, 250, 0.52);
    color: #93c5fd;
}

button.jcu-pin:checked:hover {
    background-color: rgba(59, 130, 246, 0.30);
    color: #bfdbfe;
}

button.jcu-takeover {
    background-image: linear-gradient(to bottom, #2f72f0, #2159c9);
    border: 1px solid rgba(128, 179, 255, 0.40);
    color: #ffffff;
    padding: 0 13px;
}

button.jcu-takeover:hover {
    background-image: linear-gradient(to bottom, #3e7ff7, #2a65db);
    border-color: rgba(160, 200, 255, 0.62);
    color: #ffffff;
}

button.jcu-takeover:checked {
    background-image: linear-gradient(to bottom, #159e68, #0f7e52);
    border-color: rgba(110, 231, 183, 0.55);
    color: #ffffff;
}

button.jcu-takeover:checked:hover {
    background-image: linear-gradient(to bottom, #19b377, #128f5d);
    color: #ffffff;
}

headerbar.jcu-hbar button.titlebutton {
    background-image: none;
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 999px;
    box-shadow: none;
    color: #9aa7bc;
    min-width: 24px;
    min-height: 24px;
    padding: 0;
    margin: 0 1px;
}

headerbar.jcu-hbar button.titlebutton:hover {
    background-color: rgba(255, 255, 255, 0.12);
    color: #ffffff;
}

headerbar.jcu-hbar button.titlebutton.close:hover {
    background-color: #e04848;
    color: #ffffff;
}
"""


def _install_monitor_css() -> None:
    gtk_settings = Gtk.Settings.get_default()
    if gtk_settings is not None:
        gtk_settings.set_property("gtk-application-prefer-dark-theme", True)
    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_MONITOR_CSS)
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def _make_pill_content(icon_name: str, text: str) -> tuple[Gtk.Box, Gtk.Image, Gtk.Label]:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    box.set_valign(Gtk.Align.CENTER)
    img = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
    img.set_pixel_size(13)
    lbl = Gtk.Label(label=text)
    box.pack_start(img, False, False, 0)
    box.pack_start(lbl, False, False, 0)
    return box, img, lbl


def _touch_takeover_activity(display_name: str, now_ts: float) -> None:
    """Refresh `:99` activity file during human PiP takeover so idle Chrome hibernation never interrupts the user."""
    safe_key = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in (display_name or ":99").strip())
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    base = Path(xdg) / "jcu" if (xdg and os.path.isdir(xdg)) else Path(f"/tmp/jcu_uid{os.getuid()}")
    act_path = base / f"activity_{safe_key or '_default'}.json"
    try:
        base.mkdir(parents=True, exist_ok=True)
        state: dict = {}
        if act_path.is_file():
            loaded = json.loads(act_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state = loaded
        state["last_active_ts"] = float(now_ts)
        state["last_takeover_ts"] = float(now_ts)
        tmp_path = act_path.with_suffix(f".{os.getpid()}.tmp")
        tmp_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, act_path)
    except Exception:
        pass


def _set_x11_gtk_app_id(gtk_win: Gtk.Window, app_id: str) -> None:
    """Set `_GTK_APPLICATION_ID` on the realized X11 window for GNOME Shell 46+/48 exact `.desktop` matching."""
    gdk_win = gtk_win.get_window()
    if gdk_win is None or not hasattr(gdk_win, "get_xid"):
        return
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XChangeProperty.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        dpy_obj = gdk_win.get_display()
        dpy_name = (
            dpy_obj.get_name().encode("utf-8")
            if dpy_obj is not None
            else os.environ.get("DISPLAY", ":0").encode("utf-8")
        )
        dpy = x11.XOpenDisplay(dpy_name)
        if not dpy:
            return
        try:
            atom_prop = x11.XInternAtom(dpy, b"_GTK_APPLICATION_ID", 0)
            atom_utf8 = x11.XInternAtom(dpy, b"UTF8_STRING", 0)
            raw = app_id.encode("utf-8")
            x11.XChangeProperty(
                dpy, int(gdk_win.get_xid()), atom_prop, atom_utf8, 8, 0, raw, len(raw)
            )
            x11.XFlush(dpy)
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        pass


def _ensure_desktop_entry() -> bool:
    """Install/sync XDG `.desktop` + `hicolor` brand icons for GNOME Shell Overview/Dock/Alt-Tab.

    Returns True if `.desktop` or icon files were newly created or updated.
    """
    changed = False
    try:
        proj_root = Path(__file__).resolve().parent.parent
        icon_png = proj_root / "assets" / "icon.png"
        icon_svg = proj_root / "assets" / "icon.svg"
        if not icon_png.is_file():
            return False

        hicolor_base = Path.home() / ".local" / "share" / "icons" / "hicolor"
        hicolor_png = hicolor_base / "256x256" / "apps" / "jist-computer-use.png"
        if (not hicolor_png.is_file()) or (hicolor_png.stat().st_size != icon_png.stat().st_size):
            hicolor_png.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(icon_png, hicolor_png)
            changed = True

        if icon_svg.is_file():
            hicolor_svg = hicolor_base / "scalable" / "apps" / "jist-computer-use.svg"
            if (not hicolor_svg.is_file()) or (
                hicolor_svg.stat().st_size != icon_svg.stat().st_size
            ):
                hicolor_svg.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(icon_svg, hicolor_svg)
                changed = True

        desktop_dst = Path.home() / ".local" / "share" / "applications" / "jist-computer-use.desktop"
        expected_desktop = (
            "[Desktop Entry]\n"
            "Version=1.0\n"
            "Type=Application\n"
            "Name=JistComputerUse (:99 后台桌面)\n"
            "GenericName=AI Desktop Autopilot Monitor\n"
            "Comment=120FPS Picture-in-Picture Live Monitor & Takeover for JistComputerUse (:99)\n"
            f'Exec="{proj_root / "scripts" / "agent_desktop.sh"}" monitor\n'
            f"Icon={hicolor_png}\n"
            "Terminal=false\n"
            "Categories=Development;Utility;\n"
            "StartupNotify=false\n"
            "StartupWMClass=JistComputerUse\n"
        )
        current_desktop = (
            desktop_dst.read_text(encoding="utf-8", errors="replace")
            if desktop_dst.is_file()
            else ""
        )
        if current_desktop != expected_desktop:
            desktop_dst.parent.mkdir(parents=True, exist_ok=True)
            desktop_dst.write_text(expected_desktop, encoding="utf-8")
            changed = True

        if changed and shutil.which("update-desktop-database"):
            subprocess.run(
                ["update-desktop-database", "-q", str(desktop_dst.parent)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                check=False,
            )
    except Exception:
        pass
    return changed


class AgentPiPMonitor(Gtk.Window):
    def __init__(
        self,
        agent_display: str,
        width: int = 800,
        height: int = 500,
        keep_above: bool = True,
        initial_takeover: bool = False,
        rebind_desktop_after_map: bool = False,
    ) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self._rebind_desktop_after_map = rebind_desktop_after_map
        self.agent_display_name = agent_display
        self._keep_above = keep_above
        self._takeover_active = False
        self._is_fullscreen = False
        self._is_minimized = False
        self._fs_enter_ts: float = 0.0
        self._fs_hud_visible: bool = False
        self._fs_hud_Takeover_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self._fs_hud_Switch_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self._fs_hud_Exit_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self._last_esc_ts: float = 0.0

        self._engine = X11ShmAndXTestEngine(agent_display)
        self._remote_w = self._engine.width
        self._remote_h = self._engine.height

        self._view_rect: tuple[int, int, int, int, float] = (0, 0, width, height, 1.0)
        self._scaled_buf: cairo.ImageSurface | None = None
        self._scaled_buf_size: tuple[int, int] = (0, 0)
        self._cursor_xy: tuple[int, int] = (self._remote_w // 2, self._remote_h // 2)
        self._trail: deque[tuple[int, int, float]] = deque(maxlen=18)
        self._last_motion_ts: float = 0.0
        self._last_user_input_ts: float = 0.0
        self._last_scroll_ts: float = 0.0
        self._last_subtitle_text: str = ""
        self._status_mode: str = "idle"
        self._agent_busy: bool = False
        self._timer_id: int | None = None
        self._current_interval_ms: int = 0
        self._scroll_acc_y: float = 0.0
        self._scroll_acc_x: float = 0.0

        self.set_title(f"JistComputerUse ({agent_display})")
        assets_dir = Path(__file__).resolve().parent.parent / "assets"
        icon_file = assets_dir / "icon.png"
        icon_svg = assets_dir / "icon.svg"
        if icon_file.is_file():
            try:
                Gtk.Window.set_default_icon_from_file(str(icon_file))
                icons = [
                    GdkPixbuf.Pixbuf.new_from_file_at_scale(str(icon_file), sz, sz, True)
                    for sz in (16, 24, 32, 48, 64, 128)
                ]
                Gtk.Window.set_default_icon_list(icons)
                self.set_icon_list(icons)
            except Exception:
                pass
        self.set_focus_on_map(initial_takeover)
        self.set_default_size(width, height)
        self.set_keep_above(self._keep_above)
        _install_monitor_css()

        hbar = Gtk.HeaderBar()
        hbar.get_style_context().add_class("jcu-hbar")
        hbar.set_show_close_button(True)
        hbar.set_decoration_layout(":minimize,maximize,close")
        hbar.set_custom_title(Gtk.Box())  # Keep center clear for effortless window dragging
        self._hbar = hbar
        self.set_titlebar(hbar)

        # Left: Brand Icon + Title + glowing status badge (never collides with right action pills)
        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_row.set_valign(Gtk.Align.CENTER)
        title_row.set_margin_start(4)
        hbar_icon_src = icon_file if icon_file.is_file() else icon_svg
        if hbar_icon_src.is_file():
            try:
                pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(hbar_icon_src), 22, 22, True)
                brand_img = Gtk.Image.new_from_pixbuf(pix)
                brand_img.set_valign(Gtk.Align.CENTER)
                title_row.pack_start(brand_img, False, False, 0)
            except Exception:
                pass
        title_lbl = Gtk.Label(label=f"JCU · 后台 ({agent_display})")
        title_lbl.get_style_context().add_class("jcu-title")

        self._badge_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._badge_box.set_valign(Gtk.Align.CENTER)
        self._badge_box.get_style_context().add_class("jcu-badge")
        self._dot_area = Gtk.DrawingArea()
        self._dot_area.set_size_request(10, 10)
        self._dot_area.set_valign(Gtk.Align.CENTER)
        self._dot_area.connect("draw", self._on_draw_status_dot)
        self._status_lbl = Gtk.Label(label="待命 · 只读")
        self._status_lbl.get_style_context().add_class("jcu-badge-text")
        self._badge_box.pack_start(self._dot_area, False, False, 0)
        self._badge_box.pack_start(self._status_lbl, False, False, 0)

        title_row.pack_start(title_lbl, False, False, 0)
        title_row.pack_start(self._badge_box, False, False, 0)
        hbar.pack_start(title_row)

        # Right action group (pack_end runs right-to-left before window controls):
        # Visual order left->right: [置顶]  [1:1 全屏]  [接管操作]   - □ ×
        self._takeover_btn = Gtk.ToggleButton()
        tk_box, self._takeover_icon, self._takeover_lbl = _make_pill_content(
            "input-mouse-symbolic", "接管操作"
        )
        self._takeover_btn.add(tk_box)
        self._takeover_btn.get_style_context().add_class("jcu-pill")
        self._takeover_btn.get_style_context().add_class("jcu-takeover")
        self._takeover_btn.set_margin_end(6)
        self._takeover_btn.set_tooltip_text("直接在此窗口内用鼠标、键盘和中文输入法实时操作后台桌面")
        self._takeover_btn.connect("toggled", self._on_toggle_takeover)
        hbar.pack_end(self._takeover_btn)

        fs_btn = Gtk.Button()
        fs_box, _, _ = _make_pill_content("view-fullscreen-symbolic", "1:1 全屏")
        fs_btn.add(fs_box)
        fs_btn.get_style_context().add_class("jcu-pill")
        fs_btn.set_tooltip_text("进入 2560x1600 原生 1:1 全屏（鼠标移到屏幕顶部中间、双击 Esc 或按 F11 均可退出）")
        fs_btn.connect("clicked", self._on_toggle_fullscreen)
        hbar.pack_end(fs_btn)

        pin_btn = Gtk.ToggleButton()
        pin_box, _, _ = _make_pill_content("view-pin-symbolic", "置顶")
        pin_btn.add(pin_box)
        pin_btn.get_style_context().add_class("jcu-pill")
        pin_btn.get_style_context().add_class("jcu-pin")
        pin_btn.set_active(self._keep_above)
        pin_btn.set_tooltip_text("保持小窗悬浮在最前")
        pin_btn.connect("toggled", self._on_toggle_pin)
        hbar.pack_end(pin_btn)

        win_btn = Gtk.Button()
        win_box, _, _ = _make_pill_content("focus-windows-symbolic", "窗口")
        win_btn.add(win_box)
        win_btn.get_style_context().add_class("jcu-pill")
        win_btn.set_tooltip_text("切换后台打开的软件与 Chrome 窗口（接管时也可按 Ctrl + ` 快速轮换）")
        win_btn.connect("clicked", self._on_open_window_menu)
        hbar.pack_end(win_btn)

        self._canvas = Gtk.DrawingArea()
        self._canvas.set_size_request(360, 225)
        self._canvas.add_events(
            Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
            | Gdk.EventMask.KEY_RELEASE_MASK
            | Gdk.EventMask.FOCUS_CHANGE_MASK
        )
        self._canvas.connect("draw", self._on_draw)
        self._canvas.connect("motion-notify-event", self._on_motion)
        self._canvas.connect("button-press-event", self._on_button_press)
        self._canvas.connect("button-release-event", self._on_button_release)
        self._canvas.connect("scroll-event", self._on_scroll)
        self._canvas.connect("focus-out-event", self._on_focus_out)
        # Attach keyboard handlers to the top-level Window so F11 / Esc ALWAYS work even when canvas isn't focused!
        self.connect("key-press-event", self._on_key_press)
        self.connect("key-release-event", self._on_key_release)
        self.add(self._canvas)

        self._im = Gtk.IMMulticontext()
        self._im_preedit_active = False
        self._im.connect("commit", self._on_im_commit)
        self._im.connect("preedit-changed", self._on_im_preedit_changed)
        self._canvas.connect("realize", self._on_canvas_realize)
        self.connect("realize", self._on_window_realize)

        self.connect("destroy", self._on_destroy)
        self.connect("window-state-event", self._on_window_state)

        pt0 = self._engine.query_pointer()
        if pt0 is not None:
            self._cursor_xy = pt0
        self._place_bottom_right(width, height)
        self._engine.grab_frame()
        self._schedule_timer(33)

        if initial_takeover:
            GLib.idle_add(lambda: self._takeover_btn.set_active(True) or False)

    def _on_window_realize(self, _widget: Gtk.Widget) -> None:
        _set_x11_gtk_app_id(self, "jist-computer-use")
        if self._rebind_desktop_after_map:
            # GNOME Shell GFileMonitor debounces new `.desktop` files (~800ms); pulse _GTK_APPLICATION_ID once indexed
            def _pulse_app_id() -> bool:
                if self.get_window() is not None:
                    _set_x11_gtk_app_id(self, "")
                    _set_x11_gtk_app_id(self, "jist-computer-use")
                return False

            GLib.timeout_add(1150, _pulse_app_id)

    def _on_canvas_realize(self, widget: Gtk.Widget) -> None:
        gdk_win = widget.get_window()
        if gdk_win is not None:
            self._im.set_client_window(gdk_win)

    def _place_bottom_right(self, win_w: int, win_h: int) -> None:
        try:
            host_dpy = Gdk.Display.get_default()
            if host_dpy is not None:
                mon = host_dpy.get_primary_monitor() or host_dpy.get_monitor(0)
                if mon is not None:
                    wa = mon.get_workarea()
                    target_x = max(wa.x + 16, wa.x + wa.width - win_w - 24)
                    target_y = max(wa.y + 16, wa.y + wa.height - win_h - 56)
                    self.move(target_x, target_y)
        except Exception:
            pass

    def _canvas_to_remote_xy(self, ex: float, ey: float) -> tuple[int, int] | None:
        off_x, off_y, draw_w, draw_h, scale = self._view_rect
        if scale <= 0 or draw_w <= 0 or draw_h <= 0:
            return None
        rx = int(round((ex - off_x) / scale))
        ry = int(round((ey - off_y) / scale))
        rx = max(3, min(self._remote_w - 3, rx))
        ry = max(3, min(self._remote_h - 3, ry))
        return rx, ry

    def _schedule_timer(self, interval_ms: int) -> None:
        if self._current_interval_ms == interval_ms and self._timer_id is not None:
            return
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
        self._current_interval_ms = interval_ms
        # CRITICAL: GLib.PRIORITY_LOW ensures input events & GTK redraws ALWAYS run first!
        self._timer_id = GLib.timeout_add(
            interval_ms, self._on_timer, priority=GLib.PRIORITY_LOW
        )

    def _list_remote_windows(self) -> tuple[int | None, list[dict[str, object]]]:
        env = dict(os.environ)
        env["DISPLAY"] = self.agent_display_name
        wmctrl_bin = shutil.which("wmctrl") or os.path.expanduser("~/.local/bin/wmctrl")
        active_wid: int | None = None
        try:
            act_out = subprocess.check_output(
                ["xdotool", "getactivewindow"],
                env=env,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.8,
            ).strip()
            if act_out:
                active_wid = int(act_out)
        except Exception:
            pass

        safe_key = "".join(
            c if (c.isalnum() or c in "_.-") else "_" for c in self.agent_display_name.strip()
        )
        xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
        base = Path(xdg) / "jcu" if (xdg and os.path.isdir(xdg)) else Path(f"/tmp/jcu_uid{os.getuid()}")
        prof_map: dict[int, str] = {}
        prof_file = base / f"profile_windows_{safe_key}.json"
        if prof_file.is_file():
            try:
                raw_p = json.loads(prof_file.read_text(encoding="utf-8"))
                if isinstance(raw_p, dict):
                    for k, v in raw_p.items():
                        if isinstance(v, dict) and v.get("name"):
                            prof_map[int(k)] = str(v["name"])
            except Exception:
                pass

        wins: list[dict[str, object]] = []
        if wmctrl_bin and os.path.exists(wmctrl_bin):
            try:
                raw = subprocess.check_output(
                    [wmctrl_bin, "-l", "-x"],
                    env=env,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=1.2,
                )
                for line in raw.splitlines():
                    parts = line.split(None, 4)
                    if len(parts) < 4:
                        continue
                    hex_id, _desk, wm_class = parts[0], parts[1], parts[2]
                    title = parts[4].strip() if len(parts) >= 5 else wm_class
                    wid = int(hex_id, 16)
                    cls_l = wm_class.lower()
                    if "google-chrome" in cls_l:
                        p_name = prof_map.get(wid)
                        app_tag = f"Chrome · {p_name}" if p_name else "Chrome"
                        clean_title = title.replace(" - Google Chrome", "").strip() or "新标签页"
                    elif "wechat" in cls_l:
                        app_tag = "微信"
                        clean_title = title or "微信"
                    elif "wps" in cls_l or "et" in cls_l or "wpp" in cls_l:
                        app_tag = "WPS"
                        clean_title = title
                    else:
                        app_tag = wm_class.split(".")[-1]
                        clean_title = title
                    if len(clean_title) > 42:
                        clean_title = clean_title[:41] + "…"
                    wins.append(
                        {
                            "wid": wid,
                            "hex_id": hex_id,
                            "app_tag": app_tag,
                            "title": clean_title,
                            "active": (wid == active_wid),
                        }
                    )
            except Exception:
                pass
        return active_wid, wins

    def _activate_remote_window(self, target_wid: int) -> None:
        env = dict(os.environ)
        env["DISPLAY"] = self.agent_display_name
        wmctrl_bin = shutil.which("wmctrl") or os.path.expanduser("~/.local/bin/wmctrl")
        if wmctrl_bin and os.path.exists(wmctrl_bin):
            subprocess.run(
                [wmctrl_bin, "-i", "-a", hex(int(target_wid))],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        subprocess.run(
            ["xdotool", "windowraise", str(target_wid), "windowactivate", str(target_wid)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        subprocess.run(
            ["xdotool", "mousemove_relative", "--", "1", "0"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        subprocess.run(
            ["xdotool", "mousemove_relative", "--", "-1", "0"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        self._last_user_input_ts = time.monotonic()
        self._schedule_timer(8)
        if self._engine.grab_frame():
            self._canvas.queue_draw()
        if self._takeover_active:
            self._canvas.grab_focus()

    def _cycle_remote_window(self) -> None:
        active_wid, wins = self._list_remote_windows()
        if len(wins) <= 1:
            if len(wins) == 1:
                self._activate_remote_window(int(wins[0]["wid"]))
            return
        cur_idx = 0
        for i, w in enumerate(wins):
            if int(w["wid"]) == active_wid:
                cur_idx = i
                break
        next_w = wins[(cur_idx + 1) % len(wins)]
        self._activate_remote_window(int(next_w["wid"]))

    def _popup_window_menu(self, anchor_widget: Gtk.Widget | None = None, trigger_event: Gdk.Event | None = None) -> None:
        _active_wid, wins = self._list_remote_windows()
        menu = Gtk.Menu()
        if not wins:
            empty_item = Gtk.MenuItem(label="后台暂无打开的软件窗口")
            empty_item.set_sensitive(False)
            menu.append(empty_item)
        else:
            for idx, w in enumerate(wins, start=1):
                prefix = "● " if w["active"] else "    "
                lbl = f"{prefix}{idx}. [{w['app_tag']}]  {w['title']}"
                item = Gtk.MenuItem(label=lbl)
                wid = int(w["wid"])
                item.connect("activate", lambda _mi, target=wid: self._activate_remote_window(target))
                menu.append(item)
            if len(wins) >= 2:
                menu.append(Gtk.SeparatorMenuItem())
                hint = Gtk.MenuItem(label="快捷键：接管状态下按 Ctrl + ` 循环切换窗口")
                hint.set_sensitive(False)
                menu.append(hint)
        menu.show_all()
        if anchor_widget is not None:
            menu.popup_at_widget(
                anchor_widget,
                Gdk.Gravity.SOUTH_WEST,
                Gdk.Gravity.NORTH_WEST,
                trigger_event,
            )
        else:
            menu.popup_at_pointer(trigger_event)

    def _on_open_window_menu(self, btn: Gtk.Button) -> None:
        self._popup_window_menu(anchor_widget=btn, trigger_event=None)

    def _on_toggle_pin(self, btn: Gtk.ToggleButton) -> None:
        self._keep_above = bool(btn.get_active())
        if not self._is_fullscreen:
            self.set_keep_above(self._keep_above)

    def _on_toggle_fullscreen(self, *_args: object) -> None:
        if self._is_fullscreen:
            self.unfullscreen()
        else:
            self._fs_enter_ts = time.monotonic()
            self._fs_hud_visible = True
            self.set_keep_above(False)
            self.fullscreen()

    def _on_toggle_takeover(self, btn: Gtk.ToggleButton) -> None:
        active = bool(btn.get_active())
        self._takeover_active = active
        if active:
            self._takeover_lbl.set_text("接管中 · 退出")
            self._trail.clear()
            self._last_user_input_ts = time.monotonic()
            self._canvas.set_can_focus(True)
            self.present()
            self._canvas.grab_focus()
            self._im.focus_in()
            self._schedule_timer(8)  # 120 FPS burst during active user input!
        else:
            self._takeover_lbl.set_text("接管操作")
            self._engine.release_all()
            self._im.focus_out()
            self._im.reset()
            self._im_preedit_active = False
            self._canvas.set_can_focus(False)
            self._schedule_timer(33)
        self._update_subtitle()
        self._canvas.queue_draw()

    @staticmethod
    def _point_in_rect(px: float, py: float, rect: tuple[float, float, float, float]) -> bool:
        rx, ry, rw, rh = rect
        return rw > 0 and rh > 0 and (rx <= px <= rx + rw) and (ry <= py <= ry + rh)

    def _update_fs_hud_hover(self, ex: float, ey: float) -> bool:
        if not self._is_fullscreen:
            self._fs_hud_visible = False
            return False
        cw = max(1, self._canvas.get_allocated_width())
        near_top_center = abs(ex - cw * 0.5) <= 300.0
        was_visible = self._fs_hud_visible
        if ey <= 6.0 and near_top_center:
            self._fs_hud_visible = True
        elif was_visible and ey <= 58.0 and near_top_center:
            self._fs_hud_visible = True
        elif (time.monotonic() - self._fs_enter_ts) < 2.8:
            self._fs_hud_visible = True
        else:
            self._fs_hud_visible = False
        if self._fs_hud_visible != was_visible:
            self._canvas.queue_draw()
        return self._fs_hud_visible

    def _on_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        hud_active = self._update_fs_hud_hover(event.x, event.y)
        if not self._takeover_active:
            return False
        if hud_active and (
            self._point_in_rect(event.x, event.y, self._fs_hud_Exit_rect)
            or self._point_in_rect(event.x, event.y, self._fs_hud_Switch_rect)
            or self._point_in_rect(event.x, event.y, self._fs_hud_Takeover_rect)
        ):
            return True
        self._last_user_input_ts = time.monotonic()
        self._schedule_timer(8)
        pt = self._canvas_to_remote_xy(event.x, event.y)
        if pt is not None:
            self._engine.move(pt[0], pt[1])
            self._cursor_xy = pt
        return True

    def _on_button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if self._is_fullscreen and event.type == Gdk.EventType.BUTTON_PRESS:
            self._update_fs_hud_hover(event.x, event.y)
            if self._fs_hud_visible:
                if self._point_in_rect(event.x, event.y, self._fs_hud_Exit_rect):
                    self.unfullscreen()
                    return True
                if self._point_in_rect(event.x, event.y, self._fs_hud_Switch_rect):
                    self._popup_window_menu(anchor_widget=None, trigger_event=event)
                    return True
                if self._point_in_rect(event.x, event.y, self._fs_hud_Takeover_rect):
                    self._takeover_btn.set_active(not self._takeover_active)
                    return True
        if not self._takeover_active:
            return False
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return True
        self._last_user_input_ts = time.monotonic()
        self._schedule_timer(8)
        self._canvas.grab_focus()
        pt = self._canvas_to_remote_xy(event.x, event.y)
        if pt is not None:
            self._engine.move(pt[0], pt[1], force_flush=True)
            self._cursor_xy = pt
        if event.button in (1, 2, 3):
            self._engine.button(event.button, True)
        return True

    def _on_button_release(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if not self._takeover_active:
            return False
        pt = self._canvas_to_remote_xy(event.x, event.y)
        if pt is not None:
            self._engine.move(pt[0], pt[1], force_flush=True)
            self._cursor_xy = pt
        if event.button in (1, 2, 3):
            self._engine.button(event.button, False)
        return True

    def _on_scroll(self, _widget: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        if not self._takeover_active:
            return False
        now = time.monotonic()
        self._last_user_input_ts = now
        self._last_scroll_ts = now
        self._schedule_timer(8)
        pt = self._canvas_to_remote_xy(event.x, event.y)
        if pt is not None:
            self._engine.move(pt[0], pt[1])
        d = event.direction
        if d == Gdk.ScrollDirection.UP:
            self._engine.wheel_click(4)
        elif d == Gdk.ScrollDirection.DOWN:
            self._engine.wheel_click(5)
        elif d == Gdk.ScrollDirection.LEFT:
            self._engine.wheel_click(6)
        elif d == Gdk.ScrollDirection.RIGHT:
            self._engine.wheel_click(7)
        elif d == Gdk.ScrollDirection.SMOOTH:
            ok_d, dx, dy = event.get_scroll_deltas()
            if ok_d:
                self._scroll_acc_y += dy
                self._scroll_acc_x += dx
                while self._scroll_acc_y >= 0.85:
                    self._engine.wheel_click(5)
                    self._scroll_acc_y -= 0.85
                while self._scroll_acc_y <= -0.85:
                    self._engine.wheel_click(4)
                    self._scroll_acc_y += 0.85
                while self._scroll_acc_x >= 0.85:
                    self._engine.wheel_click(7)
                    self._scroll_acc_x -= 0.85
                while self._scroll_acc_x <= -0.85:
                    self._engine.wheel_click(6)
                    self._scroll_acc_x += 0.85
        return True

    def _sync_host_clipboard_to_remote(self) -> None:
        host_dpy = Gdk.Display.get_default()
        if host_dpy is None:
            return
        cb = Gtk.Clipboard.get_for_display(host_dpy, Gdk.SELECTION_CLIPBOARD)
        txt = cb.wait_for_text()
        if txt:
            self._engine.set_remote_clipboard(txt)

    def _pull_remote_clipboard_to_host(self) -> bool:
        txt = self._engine.get_remote_clipboard()
        if txt is not None:
            host_dpy = Gdk.Display.get_default()
            if host_dpy is not None:
                cb = Gtk.Clipboard.get_for_display(host_dpy, Gdk.SELECTION_CLIPBOARD)
                cb.set_text(txt, -1)
        return False

    def _on_im_preedit_changed(self, im: Gtk.IMContext) -> None:
        preedit_str, _, _ = im.get_preedit_string()
        self._im_preedit_active = bool(preedit_str)

    def _on_im_commit(self, _im: Gtk.IMContext, text: str) -> None:
        if not self._takeover_active or not text:
            return
        if len(text) == 1 and text.isascii() and text.isprintable():
            self._engine.tap_ascii_char(text)
        else:
            self._engine.paste_utf8_text(text)

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        kv = int(event.keyval)
        now = time.monotonic()
        # 1. F11 ALWAYS toggles fullscreen regardless of focus or takeover state
        if kv == Gdk.KEY_F11:
            self._on_toggle_fullscreen()
            return True
        # 2. Esc exits fullscreen immediately in view-only mode, or on double-Esc (<0.45s) in takeover mode
        if kv == Gdk.KEY_Escape and self._is_fullscreen:
            if not self._takeover_active:
                self.unfullscreen()
                return True
            if (now - self._last_esc_ts) <= 0.45:
                self._last_esc_ts = 0.0
                self.unfullscreen()
                return True
            self._last_esc_ts = now
        if not self._takeover_active:
            return False
        self._last_user_input_ts = now
        self._schedule_timer(8)

        kv = int(event.keyval)
        ctrl_held = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        alt_or_super = bool(
            event.state & (Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK)
        )

        # Ctrl + ` (Ctrl + Grave/Tilde) cycles windows inside :99 (since host GNOME eats Alt+Tab!)
        if ctrl_held and kv in (Gdk.KEY_grave, Gdk.KEY_asciitilde):
            self._im.reset()
            self._cycle_remote_window()
            return True

        if ctrl_held or alt_or_super:
            if not self._im_preedit_active:
                self._im.reset()
                if ctrl_held and kv in (Gdk.KEY_v, Gdk.KEY_V):
                    self._sync_host_clipboard_to_remote()
                self._engine.keyval_event(kv, True)
                if ctrl_held and kv in (Gdk.KEY_c, Gdk.KEY_C, Gdk.KEY_x, Gdk.KEY_X):
                    GLib.timeout_add(75, self._pull_remote_clipboard_to_host)
                return True

        if not self._im_preedit_active and kv in _DIRECT_PASSTHROUGH_KEYVALS:
            self._engine.keyval_event(kv, True)
            return True

        if self._im.filter_keypress(event):
            return True

        self._engine.keyval_event(kv, True)
        return True

    def _on_key_release(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if not self._takeover_active:
            return False
        kv = int(event.keyval)
        self._engine.keyval_event(kv, False)
        self._im.filter_keypress(event)
        return True

    def _on_focus_out(self, _widget: Gtk.Widget, _event: Gdk.EventFocus) -> bool:
        self._engine.release_all()
        if self._takeover_active:
            self._im.focus_out()
        return False

    def _on_window_state(self, _widget: Gtk.Widget, event: Gdk.EventWindowState) -> bool:
        self._is_minimized = bool(event.new_window_state & Gdk.WindowState.ICONIFIED)
        was_fs = self._is_fullscreen
        self._is_fullscreen = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
        if self._is_fullscreen and not was_fs:
            self._fs_enter_ts = time.monotonic()
            self._fs_hud_visible = True
            # Never force keep-above while fullscreen so Alt+Tab / Super works normally!
            self.set_keep_above(False)
        elif not self._is_fullscreen and was_fs:
            self._fs_hud_visible = False
            self.set_keep_above(self._keep_above)
        return False

    def _on_draw_status_dot(self, widget: Gtk.Widget, cr: cairo.Context) -> bool:
        alloc = widget.get_allocation()
        cx = alloc.width * 0.5
        cy = alloc.height * 0.5
        if self._status_mode in ("busy", "takeover"):
            r, g, b = (0.20, 0.83, 0.60)
        else:
            r, g, b = (0.38, 0.65, 0.98)
        cr.set_source_rgba(r, g, b, 0.28)
        cr.arc(cx, cy, 4.8, 0.0, 2.0 * math.pi)
        cr.fill()
        cr.set_source_rgba(r, g, b, 0.98)
        cr.arc(cx, cy, 2.8, 0.0, 2.0 * math.pi)
        cr.fill()
        return False

    def _update_subtitle(self) -> None:
        badge_ctx = self._badge_box.get_style_context()
        if self._takeover_active:
            sub = "120FPS 极速接管中"
            mode = "takeover"
        else:
            cx, cy = self._cursor_xy
            if self._agent_busy or (
                self._last_motion_ts > 0.0 and (time.monotonic() - self._last_motion_ts) < 3.0
            ):
                sub = f"AI 操作中 ({cx}, {cy})"
                mode = "busy"
            else:
                sub = "待命 · 只读"
                mode = "idle"
        if sub != self._last_subtitle_text or mode != self._status_mode:
            self._last_subtitle_text = sub
            self._status_mode = mode
            self._status_lbl.set_text(sub)
            badge_ctx.remove_class("jcu-badge-busy")
            badge_ctx.remove_class("jcu-badge-takeover")
            if mode == "busy":
                badge_ctx.add_class("jcu-badge-busy")
            elif mode == "takeover":
                badge_ctx.add_class("jcu-badge-takeover")
            self._dot_area.queue_draw()

    def _capture_tick(self) -> bool:
        if self._is_minimized:
            return True

        if not self._engine.grab_frame():
            Gtk.main_quit()
            return False

        if self._takeover_active:
            now_wall = time.time()
            if (now_wall - getattr(self, "_last_activity_touch_ts", 0.0)) >= 15.0:
                self._last_activity_touch_ts = now_wall
                _touch_takeover_activity(self.agent_display_name, now_wall)
            # Burst 120 FPS (8ms) while user moves/scrolls/types; relax to 30 FPS (33ms) when reading still
            if (time.monotonic() - self._last_user_input_ts) < 1.5:
                self._schedule_timer(8)
            else:
                self._schedule_timer(33)
        else:
            pt = self._engine.query_pointer()
            if pt is not None:
                now = time.monotonic()
                if pt != self._cursor_xy:
                    self._cursor_xy = pt
                    self._last_motion_ts = now
                    self._trail.append((pt[0], pt[1], now))
                else:
                    while self._trail and (now - self._trail[0][2]) > 1.1:
                        self._trail.popleft()

            self._agent_busy = _is_agent_lock_held(self.agent_display_name)
            if self._agent_busy or (time.monotonic() - self._last_motion_ts) < 3.0:
                self._schedule_timer(33)
            else:
                self._schedule_timer(90)

        self._update_subtitle()
        self._canvas.queue_draw()
        return True

    def _on_timer(self) -> bool:
        return self._capture_tick()

    def _on_draw(self, widget: Gtk.Widget, cr: cairo.Context) -> bool:
        alloc = widget.get_allocation()
        cw, ch = max(1, alloc.width), max(1, alloc.height)

        cr.set_source_rgb(0.09, 0.11, 0.14)
        cr.paint()

        surf = self._engine.surface
        if surf is None or self._remote_w <= 0 or self._remote_h <= 0:
            return False

        scale = min(cw / self._remote_w, ch / self._remote_h)
        draw_w = max(1, int(round(self._remote_w * scale)))
        draw_h = max(1, int(round(self._remote_h * scale)))
        off_x = (cw - draw_w) // 2
        off_y = (ch - draw_h) // 2
        self._view_rect = (off_x, off_y, draw_w, draw_h, scale)

        # Optimal zero-bottleneck paint:
        # - For PiP / medium sizes (scale < 0.85): pre-scale in RAM (~2ms, crisp BILINEAR) and blit 1:1
        #   so we only upload 1.6MB instead of 16.4MB to host :1 Xorg!
        # - For large / maximized sizes (scale >= 0.85): direct XRender paint (~5.5ms)!
        if scale < 0.85:
            if self._scaled_buf is None or self._scaled_buf_size != (draw_w, draw_h):
                self._scaled_buf = cairo.ImageSurface(cairo.FORMAT_RGB24, draw_w, draw_h)
                self._scaled_buf_size = (draw_w, draw_h)
            cr_s = cairo.Context(self._scaled_buf)
            cr_s.scale(scale, scale)
            cr_s.set_source_surface(surf, 0.0, 0.0)
            cr_s.get_source().set_filter(cairo.FILTER_BILINEAR)
            cr_s.paint()
            cr.set_source_surface(self._scaled_buf, off_x, off_y)
            cr.paint()
        else:
            cr.save()
            cr.translate(off_x, off_y)
            cr.scale(scale, scale)
            cr.set_source_surface(surf, 0.0, 0.0)
            # Use NEAREST only at true 1.000x (1:1 fullscreen) for razor-sharp native pixels;
            # use smooth BILINEAR at any non-1:1 window scale (e.g. 0.946x maximized) to prevent jagged text!
            cr.get_source().set_filter(
                cairo.FILTER_NEAREST if abs(scale - 1.0) < 0.004 else cairo.FILTER_BILINEAR
            )
            cr.paint()
            cr.restore()

        if self._takeover_active:
            cr.set_source_rgba(0.16, 0.85, 0.55, 0.85)
            cr.set_line_width(2.5)
            cr.rectangle(off_x + 1.25, off_y + 1.25, max(1, draw_w - 2.5), max(1, draw_h - 2.5))
            cr.stroke()
            self._draw_fullscreen_hud(cr, cw)
            return False

        now = time.monotonic()
        valid_pts = [(px, py, ts) for (px, py, ts) in self._trail if (now - ts) <= 1.1]
        if len(valid_pts) >= 2:
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            for i in range(1, len(valid_pts)):
                x0, y0, _ = valid_pts[i - 1]
                x1, y1, ts1 = valid_pts[i]
                age = max(0.0, min(1.0, (now - ts1) / 1.1))
                alpha = (1.0 - age) * 0.78
                cr.set_source_rgba(0.16, 0.85, 0.62, alpha)
                cr.set_line_width(2.6)
                cr.move_to(off_x + x0 * scale, off_y + y0 * scale)
                cr.line_to(off_x + x1 * scale, off_y + y1 * scale)
                cr.stroke()

        sx = off_x + self._cursor_xy[0] * scale
        sy = off_y + self._cursor_xy[1] * scale

        halo_color = (0.16, 0.86, 0.55) if self._agent_busy else (0.35, 0.68, 0.98)
        cr.set_source_rgba(halo_color[0], halo_color[1], halo_color[2], 0.28)
        cr.arc(sx, sy, 11.0, 0.0, 2.0 * math.pi)
        cr.fill()

        cr.set_source_rgba(halo_color[0], halo_color[1], halo_color[2], 0.92)
        cr.set_line_width(1.8)
        cr.arc(sx, sy, 11.0, 0.0, 2.0 * math.pi)
        cr.stroke()

        cr.move_to(sx, sy)
        cr.line_to(sx, sy + 15)
        cr.line_to(sx + 4.2, sy + 11.5)
        cr.line_to(sx + 7.4, sy + 17.5)
        cr.line_to(sx + 9.8, sy + 16.2)
        cr.line_to(sx + 6.6, sy + 10.2)
        cr.line_to(sx + 11.2, sy + 10.2)
        cr.close_path()
        cr.set_source_rgba(0.08, 0.10, 0.13, 0.92)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.98)
        cr.set_line_width(1.3)
        cr.stroke()

        self._draw_fullscreen_hud(cr, cw)
        return False

    @staticmethod
    def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    @staticmethod
    def _draw_pango_centered(
        cr: cairo.Context,
        font_desc: Pango.FontDescription,
        text: str,
        bx: float,
        by: float,
        bw: float,
        bh: float,
    ) -> None:
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(font_desc)
        layout.set_text(text, -1)
        tw, th = layout.get_pixel_size()
        cr.move_to(bx + (bw - tw) * 0.5, by + (bh - th) * 0.5)
        PangoCairo.show_layout(cr, layout)

    def _draw_fullscreen_hud(self, cr: cairo.Context, cw: int) -> None:
        if not self._is_fullscreen:
            self._fs_hud_Takeover_rect = (0.0, 0.0, 0.0, 0.0)
            self._fs_hud_Switch_rect = (0.0, 0.0, 0.0, 0.0)
            self._fs_hud_Exit_rect = (0.0, 0.0, 0.0, 0.0)
            return
        if not self._fs_hud_visible and (time.monotonic() - self._fs_enter_ts) >= 2.8:
            self._fs_hud_Takeover_rect = (0.0, 0.0, 0.0, 0.0)
            self._fs_hud_Switch_rect = (0.0, 0.0, 0.0, 0.0)
            self._fs_hud_Exit_rect = (0.0, 0.0, 0.0, 0.0)
            return

        bar_w, bar_h = 496.0, 40.0
        bx = (cw - bar_w) * 0.5
        by = 10.0

        cr.save()
        self._rounded_rect(cr, bx, by, bar_w, bar_h, 20.0)
        cr.set_source_rgba(0.08, 0.10, 0.14, 0.92)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.16)
        cr.set_line_width(1.0)
        cr.stroke()

        font_desc = Pango.FontDescription("Sans Semibold 9.5")

        # Button 1: Toggle Takeover
        b1_x, b1_y, b1_w, b1_h = bx + 6.0, by + 5.0, 168.0, 30.0
        self._fs_hud_Takeover_rect = (b1_x, b1_y, b1_w, b1_h)
        self._rounded_rect(cr, b1_x, b1_y, b1_w, b1_h, 15.0)
        if self._takeover_active:
            cr.set_source_rgba(0.08, 0.62, 0.41, 0.96)
            t1 = "● 接管中 · 点击释放"
        else:
            cr.set_source_rgba(0.18, 0.44, 0.92, 0.96)
            t1 = "接管后台桌面"
        cr.fill()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.98)
        self._draw_pango_centered(cr, font_desc, t1, b1_x, b1_y, b1_w, b1_h)

        # Button 2: Switch Window
        bs_x, bs_y, bs_w, bs_h = bx + 180.0, by + 5.0, 126.0, 30.0
        self._fs_hud_Switch_rect = (bs_x, bs_y, bs_w, bs_h)
        self._rounded_rect(cr, bs_x, bs_y, bs_w, bs_h, 15.0)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.20)
        cr.set_line_width(1.0)
        cr.stroke()
        cr.set_source_rgba(0.92, 0.95, 1.0, 0.98)
        self._draw_pango_centered(cr, font_desc, "切换窗口 ▾", bs_x, bs_y, bs_w, bs_h)

        # Button 3: Exit Fullscreen
        b2_x, b2_y, b2_w, b2_h = bx + 312.0, by + 5.0, 178.0, 30.0
        self._fs_hud_Exit_rect = (b2_x, b2_y, b2_w, b2_h)
        self._rounded_rect(cr, b2_x, b2_y, b2_w, b2_h, 15.0)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.20)
        cr.set_line_width(1.0)
        cr.stroke()
        t2 = "退出全屏 (双击 Esc)"
        cr.set_source_rgba(0.92, 0.95, 1.0, 0.98)
        self._draw_pango_centered(cr, font_desc, t2, b2_x, b2_y, b2_w, b2_h)

        cr.restore()

    def _on_destroy(self, *_args: object) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        self._engine.close()
        Gtk.main_quit()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="120FPS Zero-Copy XShm PiP monitor & in-place takeover for Agent X11 desktop"
    )
    parser.add_argument(
        "--agent-display",
        default=os.environ.get("JCU_DISPLAY", os.environ.get("HCU_DISPLAY", ":99")),
    )
    parser.add_argument(
        "--host-display",
        default=os.environ.get("JCU_HOST_DISPLAY", os.environ.get("HCU_HOST_DISPLAY", "auto")),
    )
    parser.add_argument("--width", type=int, default=800)
    parser.add_argument("--height", type=int, default=500)
    parser.add_argument("--no-keep-above", action="store_true")
    parser.add_argument(
        "--takeover",
        action="store_true",
        help="Start directly in interactive takeover mode",
    )
    args = parser.parse_args()

    safe_key = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in args.agent_display.strip())
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    lock_base = Path(xdg) / "jcu" if (xdg and os.path.isdir(xdg)) else Path(f"/tmp/jcu_uid{os.getuid()}")
    lock_base.mkdir(parents=True, exist_ok=True)
    pid_lock_path = lock_base / f"monitor_{safe_key}.lock"
    lock_fd = os.open(str(pid_lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0

    os.environ["DISPLAY"] = _resolve_live_host_display(args.host_display, args.agent_display)
    os.environ["GDK_BACKEND"] = "x11"
    desktop_updated = _ensure_desktop_entry()

    win = AgentPiPMonitor(
        agent_display=args.agent_display,
        width=max(360, args.width),
        height=max(225, args.height),
        keep_above=not args.no_keep_above,
        initial_takeover=args.takeover,
        rebind_desktop_after_map=desktop_updated,
    )
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
