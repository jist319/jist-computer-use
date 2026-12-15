#!/usr/bin/python3
"""Sleek Picture-in-Picture (PiP) live monitor window for isolated background DISPLAY=:99.

Features:
- Opens on host desktop (`DISPLAY=:1`) at `800x500` (16:10) in the bottom-right corner
  with `focus_on_map=False` + `keep_above=True` so it NEVER steals keyboard focus while
  staying visible above maximized IDE/browser windows.
- Strictly read-only (ViewOnly): physical mouse passing over the PiP window never disturbs
  the Agent's cursor on `:99`.
- Draws `:99`'s live virtual cursor and recent `HumanMoveMouse` trajectory curve via Cairo.
- Adaptive frame rate (15 FPS while Agent is active/moving, 3 FPS while idle, 0 FPS minimized).
- HeaderBar controls: `[📌 置顶]` toggle and `[🖱️ 接管操作]` one-click interactive takeover.
"""

from __future__ import annotations

import argparse
import fcntl
import math
import os
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402


def _is_agent_lock_held(agent_display: str) -> bool:
    """Non-intrusively check whether an MCP tool currently holds the `:99` display flock."""
    safe_key = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in agent_display.strip())
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    base = Path(xdg) / "hcu" if (xdg and os.path.isdir(xdg)) else Path(f"/tmp/hcu_uid{os.getuid()}")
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


def _is_takeover_viewer_open(agent_display: str) -> bool:
    """Return True when the interactive TigerVNC takeover window is open (yields X11 grab bandwidth)."""
    d_num = agent_display.strip().lstrip(":").split(".", 1)[0]
    if not d_num.isdigit():
        return False
    port = 5900 + int(d_num)
    proc = subprocess.run(
        ["pgrep", "-u", str(os.getuid()), "-f", "--", f"xtigervncviewer.*127.0.0.1::{port}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return proc.returncode == 0


class AgentPiPMonitor(Gtk.Window):
    def __init__(
        self,
        agent_display: str,
        script_path: Path,
        width: int = 800,
        height: int = 500,
        keep_above: bool = True,
    ) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.agent_display_name = agent_display
        self.script_path = script_path
        self._keep_above = keep_above
        self._is_minimized = False

        # Connect read-only to background agent X11 display (:99)
        self._remote_dpy = Gdk.Display.open(agent_display)
        if self._remote_dpy is None:
            raise RuntimeError(f"Cannot connect to background DISPLAY={agent_display}")
        self._remote_root = self._remote_dpy.get_default_screen().get_root_window()
        self._remote_seat = self._remote_dpy.get_default_seat()
        self._remote_w = self._remote_root.get_width()
        self._remote_h = self._remote_root.get_height()

        self._pixbuf: GdkPixbuf.Pixbuf | None = None
        self._cursor_xy: tuple[int, int] = (self._remote_w // 2, self._remote_h // 2)
        self._trail: deque[tuple[int, int, float]] = deque(maxlen=18)
        self._last_motion_ts: float = time.monotonic()
        self._last_viewer_check_ts: float = 0.0
        self._takeover_open: bool = False
        self._agent_busy: bool = False
        self._timer_id: int | None = None
        self._current_interval_ms: int = 0

        # CRITICAL: Do NOT steal keyboard focus from the user's active IDE/browser on map!
        self.set_focus_on_map(False)
        self.set_default_size(width, height)
        self.set_keep_above(self._keep_above)

        # HeaderBar with live status & quick actions
        hbar = Gtk.HeaderBar()
        hbar.set_show_close_button(True)
        hbar.set_title(f"Agent 后台实时画面 ({agent_display})")
        hbar.set_subtitle("只读防误触观察中")
        self._hbar = hbar
        self.set_titlebar(hbar)

        pin_btn = Gtk.ToggleButton(label="📌 置顶")
        pin_btn.set_active(self._keep_above)
        pin_btn.set_tooltip_text("保持画中画小窗悬浮在最前（不抢打字焦点）")
        pin_btn.connect("toggled", self._on_toggle_pin)
        hbar.pack_start(pin_btn)

        takeover_btn = Gtk.Button(label="🖱️ 接管操作")
        takeover_btn.set_tooltip_text("打开完整可交互窗口（用于手动扫码登录或处理验证码）")
        takeover_btn.connect("clicked", self._on_takeover_clicked)
        hbar.pack_end(takeover_btn)

        self._canvas = Gtk.DrawingArea()
        self._canvas.set_size_request(360, 225)
        self._canvas.connect("draw", self._on_draw)
        self.add(self._canvas)

        self.connect("destroy", self._on_destroy)
        self.connect("window-state-event", self._on_window_state)

        self._place_bottom_right(width, height)
        self._capture_tick()
        self._schedule_timer(33)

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

    def _schedule_timer(self, interval_ms: int) -> None:
        if self._current_interval_ms == interval_ms and self._timer_id is not None:
            return
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
        self._current_interval_ms = interval_ms
        self._timer_id = GLib.timeout_add(interval_ms, self._on_timer)

    def _on_toggle_pin(self, btn: Gtk.ToggleButton) -> None:
        self._keep_above = bool(btn.get_active())
        self.set_keep_above(self._keep_above)

    def _on_takeover_clicked(self, _btn: Gtk.Button) -> None:
        if self.script_path.is_file():
            subprocess.Popen(
                ["bash", str(self.script_path), "takeover", "--display", self.agent_display_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

    def _on_window_state(self, _widget: Gtk.Widget, event: Gdk.EventWindowState) -> bool:
        self._is_minimized = bool(event.new_window_state & Gdk.WindowState.ICONIFIED)
        return False

    def _capture_tick(self) -> bool:
        if self._is_minimized:
            return True

        now_mono = time.monotonic()
        if (now_mono - self._last_viewer_check_ts) >= 1.2:
            self._last_viewer_check_ts = now_mono
            self._takeover_open = _is_takeover_viewer_open(self.agent_display_name)

        if self._takeover_open:
            # Yield X11 root-window capture bandwidth while user interacts inside TigerVNC takeover
            self._hbar.set_subtitle("🖱️ 正在交互接管中 (小窗自动让路零抢帧)")
            self._schedule_timer(600)
            return True

        try:
            self._remote_w = self._remote_root.get_width()
            self._remote_h = self._remote_root.get_height()
            pb = Gdk.pixbuf_get_from_window(
                self._remote_root, 0, 0, self._remote_w, self._remote_h
            )
            if pb is None:
                return True
            self._pixbuf = pb

            if self._remote_seat is not None:
                ptr = self._remote_seat.get_pointer()
                if ptr is not None:
                    _, cx, cy = ptr.get_position()
                    now = time.monotonic()
                    if (cx, cy) != self._cursor_xy:
                        self._cursor_xy = (int(cx), int(cy))
                        self._last_motion_ts = now
                        self._trail.append((int(cx), int(cy), now))
                    else:
                        # Prune stale trail points older than 1.1s
                        while self._trail and (now - self._trail[0][2]) > 1.1:
                            self._trail.popleft()
        except Exception:
            # Background X11 server stopped
            Gtk.main_quit()
            return False

        self._agent_busy = _is_agent_lock_held(self.agent_display_name)
        cx, cy = self._cursor_xy
        if self._agent_busy or (time.monotonic() - self._last_motion_ts) < 3.0:
            self._hbar.set_subtitle(f"🟢 Agent 正在操作  |  虚拟光标 ({cx}, {cy})  |  只读防误触")
            self._schedule_timer(33)   # ~30 FPS smooth motion while active
        else:
            self._hbar.set_subtitle(f"⚪ 后台待命中  |  虚拟光标 ({cx}, {cy})  |  只读防误触")
            self._schedule_timer(90)   # ~11 FPS responsive watching while idle

        self._canvas.queue_draw()
        return True

    def _on_timer(self) -> bool:
        return self._capture_tick()

    def _on_draw(self, widget: Gtk.Widget, cr: cairo.Context) -> bool:
        alloc = widget.get_allocation()
        cw, ch = max(1, alloc.width), max(1, alloc.height)

        # Dark slate letterbox background
        cr.set_source_rgb(0.09, 0.11, 0.14)
        cr.paint()

        if self._pixbuf is None or self._remote_w <= 0 or self._remote_h <= 0:
            return False

        scale = min(cw / self._remote_w, ch / self._remote_h)
        draw_w = max(1, int(round(self._remote_w * scale)))
        draw_h = max(1, int(round(self._remote_h * scale)))
        off_x = (cw - draw_w) // 2
        off_y = (ch - draw_h) // 2

        scaled_pb = self._pixbuf.scale_simple(draw_w, draw_h, GdkPixbuf.InterpType.BILINEAR)
        if scaled_pb is not None:
            Gdk.cairo_set_source_pixbuf(cr, scaled_pb, off_x, off_y)
            cr.paint()

        now = time.monotonic()
        # Draw smooth fading HumanMoveMouse trajectory trail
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

        # Draw virtual cursor halo + crisp pointer arrow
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

        # Pointer arrow polygon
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

        return False

    def _on_destroy(self, *_args: object) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        Gtk.main_quit()


def main() -> int:
    parser = argparse.ArgumentParser(description="PiP live monitor for isolated Agent X11 desktop")
    parser.add_argument("--agent-display", default=os.environ.get("HCU_DISPLAY", ":99"))
    parser.add_argument("--host-display", default=os.environ.get("HCU_HOST_DISPLAY", ":1"))
    parser.add_argument("--width", type=int, default=800)
    parser.add_argument("--height", type=int, default=500)
    parser.add_argument("--no-keep-above", action="store_true")
    args = parser.parse_args()

    # Single-instance flock per agent display so auto-open never spawns duplicate PiP windows
    safe_key = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in args.agent_display.strip())
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    lock_base = Path(xdg) / "hcu" if (xdg and os.path.isdir(xdg)) else Path(f"/tmp/hcu_uid{os.getuid()}")
    lock_base.mkdir(parents=True, exist_ok=True)
    pid_lock_path = lock_base / f"monitor_{safe_key}.lock"
    lock_fd = os.open(str(pid_lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # Already running!
        return 0

    os.environ["DISPLAY"] = args.host_display
    os.environ["GDK_BACKEND"] = "x11"

    script_path = Path(__file__).resolve().parent / "agent_desktop.sh"
    win = AgentPiPMonitor(
        agent_display=args.agent_display,
        script_path=script_path,
        width=max(360, args.width),
        height=max(225, args.height),
        keep_above=not args.no_keep_above,
    )
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
