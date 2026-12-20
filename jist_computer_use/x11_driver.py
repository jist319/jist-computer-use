"""Cross-platform human-trajectory input driver (Linux X11 XTEST, Windows Win32, macOS Quartz)."""

from __future__ import annotations

import getpass
import io
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import mss
from mcp.server.mcpserver import Image
from mcp.types import ImageContent, TextContent
from PIL import Image as PILImage

if sys.platform != "win32":
    import fcntl
else:
    fcntl = None  # type: ignore[assignment]

if sys.platform.startswith("linux"):
    import Xlib.display
    from Xlib import X, XK
    from Xlib.ext import xtest
else:
    Xlib = None  # type: ignore[assignment]
    X = None  # type: ignore[assignment]
    XK = None  # type: ignore[assignment]
    xtest = None  # type: ignore[assignment]

from .backends import PhysicalCursorYieldGuard, current_platform, get_native_backend, translate_shortcut_for_os
from .config import SETTINGS
from .human_kinematics import (
    HumanTrajectoryController,
    aim_settle_delay_s,
    button_dwell_delay_s,
    chord_timing_profile_s,
    lognormal_delay_s,
    multi_click_gap_s,
    parse_key_chord,
    plan_inertial_scroll_strokes,
    plan_micro_overshoot,
    sample_glide_speed_factor,
    sample_idle_breathing_drift,
)
from .logger import TELEMETRY

CoordinateSpace = Literal["auto", "screenshot", "desktop"]
ScreenshotDetail = Literal["standard", "high"]

_BUTTON_MAP: dict[str, int] = {"left": 1, "middle": 2, "right": 3}
_SCROLL_MAP: dict[str, int] = {"up": 4, "down": 5, "left": 6, "right": 7}


class FailSafeTriggeredError(RuntimeError):
    """Raised when the physical cursor is pushed to the top-left corner (0, 0)."""


@dataclass
class CoordinateState:
    last_scale: float = 1.0
    last_image_w: int = 2560
    last_image_h: int = 1600
    has_screenshot: bool = False


COORD_STATE = CoordinateState()
_DPY: Any = None
_DPY_NAME: str | None = None
_CONTROLLER_CACHE: dict[tuple[int, float, float, bool], Any] = {}
_YIELD_GUARD = PhysicalCursorYieldGuard()

_VIRTUAL_DISPLAY_ALIASES = frozenset({"virtual", "agent", "background", "bg", "sandbox", "isolated", "rdp", "vnc"})
_HOST_DISPLAY_ALIASES = frozenset({"host", "main", "primary", "physical", "user", "console"})
_DISPLAY_PATTERN = re.compile(r"^(?::\d+(?:\.\d+)?|(?:win32|macos):[a-z0-9_-]+)$")


def get_active_display() -> str:
    """Return the currently targeted display/session identifier across Linux, Windows, and macOS."""
    if sys.platform == "win32":
        return (os.environ.get("JCU_ACTIVE_DISPLAY") or SETTINGS.default_display or "win32:console").strip()
    if sys.platform == "darwin":
        return (os.environ.get("JCU_ACTIVE_DISPLAY") or SETTINGS.default_display or "macos:console").strip()
    return (os.environ.get("DISPLAY") or SETTINGS.default_display or ":1").strip()


def resolve_display_target(target: str) -> str:
    """Resolve friendly display aliases ('virtual', 'host') or explicit ':N' / 'win32:rdp' / 'macos:vnc' strings."""
    raw = (target or "").strip()
    low = raw.lower()
    if low in _VIRTUAL_DISPLAY_ALIASES:
        if sys.platform == "win32":
            return "win32:rdp"
        if sys.platform == "darwin":
            return "macos:vnc"
        return (
            SETTINGS.default_display
            if (SETTINGS.default_display and SETTINGS.default_display != SETTINGS.host_display)
            else ":99"
        )
    if low in _HOST_DISPLAY_ALIASES:
        if sys.platform == "win32":
            return "win32:console"
        if sys.platform == "darwin":
            return "macos:console"
        return SETTINGS.host_display or ":1"
    if raw.isdigit() and sys.platform.startswith("linux"):
        return f":{raw}"
    if not _DISPLAY_PATTERN.match(raw):
        raise ValueError(
            f"Invalid display '{target}'. Use 'virtual' (isolated background desktop), 'host' (main desktop), "
            "or an explicit identifier like ':99', ':1', 'win32:rdp', 'macos:vnc'."
        )
    return raw


def is_virtual_display(display: str | None = None) -> bool:
    """Return True when targeting an isolated background X11 display rather than the user's host desktop."""
    dpy = (display or get_active_display()).strip()
    host = (SETTINGS.host_display or ":1").strip()
    return bool(dpy) and dpy != host


def _reset_display_connection() -> None:
    global _DPY, _DPY_NAME
    if _DPY is not None:
        try:
            _DPY.close()
        except Exception:
            pass
    _DPY = None
    _DPY_NAME = None


def ensure_virtual_display_running(display: str | None = None) -> bool:
    """Ensure the isolated background desktop is running (`:99` TigerVNC, Win32 RDP, or macOS VNC)."""
    target = (display or get_active_display()).strip()
    if not is_virtual_display(target):
        return False
    if not sys.platform.startswith("linux"):
        from .isolated_desktop import ensure_isolated_session_running

        return ensure_isolated_session_running(target)
    script_path = SETTINGS.project_root / "scripts" / "agent_desktop.sh"
    if not script_path.is_file():
        return False
    try:
        proc = subprocess.run(
            ["bash", str(script_path), "ensure", "--display", target],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15.0,
            check=False,
        )
        return proc.returncode == 0
    except Exception as exc:
        TELEMETRY.warning("Auto-start virtual display %s failed: %s", target, exc)
        return False


def is_pip_monitor_running(display: str | None = None) -> bool:
    """Fast (<0.03ms) pure-Python check whether `agent_monitor.py` holds its singleton flock."""
    if not sys.platform.startswith("linux") or fcntl is None:
        return False
    target = (display or get_active_display()).strip()
    safe_key = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in target)
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    uid_tag = f"uid{os.getuid()}" if hasattr(os, "getuid") else getpass.getuser()
    base = Path(xdg) / "jcu" if (xdg and os.path.isdir(xdg)) else (Path(tempfile.gettempdir()) / f"jcu_{uid_tag}")
    lock_file = base / f"monitor_{safe_key}.lock"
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


def ensure_virtual_viewer_open(display: str | None = None) -> bool:
    """Auto-open the non-focus-stealing PiP live monitor window on host `:1` if not already open."""
    if not sys.platform.startswith("linux"):
        return False
    if not SETTINGS.auto_open_viewer:
        return False
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    target = (display or get_active_display()).strip()
    if not is_virtual_display(target):
        return False
    if is_pip_monitor_running(target):
        return True

    script_path = SETTINGS.project_root / "scripts" / "agent_desktop.sh"
    if not script_path.is_file():
        return False
    try:
        proc = subprocess.run(
            ["bash", str(script_path), "ensure-monitor", "--display", target],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5.0,
            check=False,
        )
        return proc.returncode == 0
    except Exception as exc:
        TELEMETRY.debug("Auto-open PiP monitor skipped: %s", exc)
        return False


def get_display() -> Any:
    """Return a persistent X11 Display on Linux (or native backend handle on Windows/macOS)."""
    if not sys.platform.startswith("linux"):
        active = get_active_display()
        if SETTINGS.auto_start_virtual_display and is_virtual_display(active):
            ensure_virtual_display_running(active)
        return get_native_backend()

    global _DPY, _DPY_NAME
    display_env = get_active_display()

    if _DPY is not None and _DPY_NAME != display_env:
        _reset_display_connection()
        COORD_STATE.has_screenshot = False

    if _DPY is not None:
        try:
            _DPY.screen().root.query_pointer()
            return _DPY
        except Exception as exc:
            TELEMETRY.warning("X11 Display connection lost (%s); reconnecting...", exc)
            _reset_display_connection()

    try:
        _DPY = Xlib.display.Display(display_env)
    except Exception as first_exc:
        if SETTINGS.auto_start_virtual_display and is_virtual_display(display_env):
            TELEMETRY.info(
                "Virtual X11 DISPLAY=%s not running yet; auto-starting via agent_desktop.sh...",
                display_env,
            )
            if ensure_virtual_display_running(display_env):
                time.sleep(0.25)
                _DPY = Xlib.display.Display(display_env)
            else:
                raise first_exc
        else:
            raise

    _DPY_NAME = display_env
    sw = int(_DPY.screen().width_in_pixels)
    sh = int(_DPY.screen().height_in_pixels)
    TELEMETRY.info("Connected to X11 DISPLAY=%s (%dx%d)", display_env or "<default>", sw, sh)
    return _DPY


def switch_display_impl(display: str) -> dict[str, Any]:
    """Dynamically switch the active target display between background isolated desktop and host console."""
    prev_display = get_active_display()
    target_display = resolve_display_target(display)

    if sys.platform.startswith("linux"):
        os.environ["DISPLAY"] = target_display
    else:
        os.environ["JCU_ACTIVE_DISPLAY"] = target_display
    _reset_display_connection()
    COORD_STATE.has_screenshot = False
    _YIELD_GUARD.clear()

    try:
        if sys.platform.startswith("linux"):
            dpy = get_display()
            s = dpy.screen()
            sw, sh = int(s.width_in_pixels), int(s.height_in_pixels)
        else:
            if is_virtual_display(target_display):
                ensure_virtual_display_running(target_display)
            sw, sh = screen_size()
        cx, cy = pointer_pos()
    except Exception as exc:
        if sys.platform.startswith("linux"):
            os.environ["DISPLAY"] = prev_display
        else:
            os.environ["JCU_ACTIVE_DISPLAY"] = prev_display
        _reset_display_connection()
        return {
            "ok": False,
            "action": "switch_display",
            "requested_display": target_display,
            "active_display": prev_display,
            "error": f"Failed to connect to display={target_display}: {exc}",
        }

    return {
        "ok": True,
        "action": "switch_display",
        "platform": current_platform(),
        "previous_display": prev_display,
        "active_display": target_display,
        "mode": "virtual_background" if is_virtual_display(target_display) else "host_physical",
        "desktop_width": sw,
        "desktop_height": sh,
        "cursor": {"x": cx, "y": cy},
    }


def screen_size() -> tuple[int, int]:
    if not sys.platform.startswith("linux"):
        return get_native_backend().screen_size()
    s = get_display().screen()
    return int(s.width_in_pixels), int(s.height_in_pixels)


def pointer_pos() -> tuple[int, int]:
    if not sys.platform.startswith("linux"):
        return get_native_backend().pointer_pos()
    qp = get_display().screen().root.query_pointer()
    return int(qp.root_x), int(qp.root_y)


def check_failsafe() -> None:
    cx, cy = pointer_pos()
    if cx <= 1 and cy <= 1:
        raise FailSafeTriggeredError(
            "Aborted by physical fail-safe: cursor was moved to top-left corner (0, 0)."
        )


def get_controller(
    num_points: int = 50,
    jitter_amplitude: float = SETTINGS.default_jitter,
    speed_factor: float = SETTINGS.default_speed_factor,
    straight: bool = False,
) -> HumanTrajectoryController:
    key = (num_points, round(jitter_amplitude, 3), round(speed_factor, 3), straight)
    ctrl = _CONTROLLER_CACHE.get(key)
    if ctrl is None:
        ctrl = HumanTrajectoryController(
            num_points=num_points,
            jitter_amplitude=jitter_amplitude,
            speed_factor=speed_factor,
            straight=straight,
        )
        _CONTROLLER_CACHE[key] = ctrl
    return ctrl


def prewarm_controller() -> None:
    """Pre-warm default human trajectory synthesizer at startup so first move has zero lag."""
    try:
        warm = get_controller()
        warm.generate_trajectory((10.0, 10.0), (200.0, 200.0), seed=1)
    except Exception as exc:
        TELEMETRY.debug("Controller pre-warm skipped: %s", exc)


def resolve_xy_pure(
    x: int | float,
    y: int | float,
    screen_w: int,
    screen_h: int,
    state: CoordinateState,
    coordinate_space: CoordinateSpace = "auto",
) -> tuple[int, int]:
    """Pure coordinate resolver (screenshot -> desktop scaling + safe screen bounds clamp)."""
    fx, fy = float(x), float(y)

    if coordinate_space == "screenshot":
        scale = state.last_scale if state.last_scale > 0 else 1.0
        rx, ry = round(fx / scale), round(fy / scale)
    elif coordinate_space == "desktop":
        rx, ry = round(fx), round(fy)
    else:
        if (
            state.has_screenshot
            and 0 < state.last_scale < 1.0
            and fx <= (state.last_image_w + 4)
            and fy <= (state.last_image_h + 4)
        ):
            rx, ry = round(fx / state.last_scale), round(fy / state.last_scale)
        else:
            rx, ry = round(fx), round(fy)

    # Clamp >= 3 px from edges so synthetic moves never accidentally trip (0, 0) fail-safe
    rx = max(3, min(screen_w - 3, rx))
    ry = max(3, min(screen_h - 3, ry))
    return rx, ry


def resolve_xy(
    x: int | float,
    y: int | float,
    coordinate_space: CoordinateSpace = "auto",
) -> tuple[int, int]:
    sw, sh = screen_size()
    return resolve_xy_pure(x, y, sw, sh, COORD_STATE, coordinate_space=coordinate_space)


def _emit_pointer_motion(dpy: Any, px: int, py: int, *, sync: bool = False) -> None:
    if sys.platform.startswith("linux"):
        xtest.fake_input(dpy, X.MotionNotify, x=px, y=py)
        if sync:
            dpy.sync()
        else:
            dpy.flush()
    else:
        dpy.move_pointer_abs(px, py)
        if not is_virtual_display():
            _YIELD_GUARD.record_expected(px, py)


def _sync_driver(dpy: Any) -> None:
    if sys.platform.startswith("linux") and hasattr(dpy, "sync"):
        dpy.sync()


def _play_trajectory_segment(
    dpy: Any,
    start_xy: tuple[int, int],
    end_xy: tuple[int, int],
    *,
    sw: int,
    sh: int,
    pts: int,
    base_speed: float,
    sampled_speed: float,
    jitter_amplitude: float,
    straight: bool,
) -> tuple[int, int]:
    ctrl = get_controller(
        num_points=pts,
        jitter_amplitude=jitter_amplitude,
        speed_factor=round(base_speed, 1),
        straight=straight,
    )
    xy, dt = ctrl.generate_trajectory(
        (float(start_xy[0]), float(start_xy[1])),
        (float(end_xy[0]), float(end_xy[1])),
    )
    t_start = time.perf_counter()
    cum_t = 0.0
    last_px, last_py = start_xy
    use_host_yield = (not sys.platform.startswith("linux")) and (not is_virtual_display())

    for i in range(1, len(xy)):
        if (i & 7) == 0:
            check_failsafe()
            if use_host_yield:
                _YIELD_GUARD.check_and_yield_if_human_moved(pointer_pos())
        step_dt = float(dt[i]) / sampled_speed if dt[i] > 0 else 0.0
        cum_t += step_dt
        rem = (t_start + cum_t) - time.perf_counter()
        if rem > 0.0008:
            time.sleep(rem)

        px = max(3, min(sw - 3, int(round(float(xy[i, 0])))))
        py = max(3, min(sh - 3, int(round(float(xy[i, 1])))))
        if px != last_px or py != last_py:
            _emit_pointer_motion(dpy, px, py)
            last_px, last_py = px, py
    return last_px, last_py


def xlib_glide(
    target_x: int,
    target_y: int,
    speed_factor: float = SETTINGS.default_speed_factor,
    jitter_amplitude: float = SETTINGS.default_jitter,
    straight: bool = False,
    *,
    allow_overshoot: bool = True,
) -> dict[str, Any]:
    """Execute biomechanical human trajectory via direct Xlib XTEST + velocity jitter & micro-overshoot."""
    check_failsafe()
    dpy = get_display()
    sw, sh = screen_size()
    sx, sy = pointer_pos()
    tx = max(3, min(sw - 3, int(target_x)))
    ty = max(3, min(sh - 3, int(target_y)))
    dist = ((tx - sx) ** 2 + (ty - sy) ** 2) ** 0.5

    t0 = time.perf_counter()
    if dist <= 2.5:
        _emit_pointer_motion(dpy, tx, ty, sync=True)
        return {
            "from": {"x": sx, "y": sy},
            "to": {"x": tx, "y": ty},
            "duration_ms": round((time.perf_counter() - t0) * 1000),
        }

    pts = 28 if dist < 180 else (42 if dist < 600 else 55)
    base_speed = max(0.35, float(speed_factor))
    sampled_speed = sample_glide_speed_factor(base_speed)
    overshoot = (
        plan_micro_overshoot((sx, sy), (tx, ty), sw, sh)
        if (allow_overshoot and not straight)
        else None
    )

    if overshoot is not None:
        ox, oy = overshoot["overshoot_xy"]
        _play_trajectory_segment(
            dpy,
            (sx, sy),
            (ox, oy),
            sw=sw,
            sh=sh,
            pts=pts,
            base_speed=base_speed,
            sampled_speed=sampled_speed,
            jitter_amplitude=jitter_amplitude,
            straight=False,
        )
        _sync_driver(dpy)
        check_failsafe()
        time.sleep(overshoot["correction_pause_s"])
        # Smooth 7-step corrective pull-back onto final target
        corr_steps = 7
        corr_step_s = lognormal_delay_s(38.0, sigma=0.20, min_ms=24.0, max_ms=56.0) / corr_steps
        last_cx, last_cy = ox, oy
        for step_i in range(1, corr_steps + 1):
            u = step_i / corr_steps
            eased = u * u * (3.0 - 2.0 * u)
            cx = max(3, min(sw - 3, int(round(ox + (tx - ox) * eased))))
            cy = max(3, min(sh - 3, int(round(oy + (ty - oy) * eased))))
            if cx != last_cx or cy != last_cy:
                _emit_pointer_motion(dpy, cx, cy)
                last_cx, last_cy = cx, cy
            time.sleep(corr_step_s)
    else:
        _play_trajectory_segment(
            dpy,
            (sx, sy),
            (tx, ty),
            sw=sw,
            sh=sh,
            pts=pts,
            base_speed=base_speed,
            sampled_speed=sampled_speed,
            jitter_amplitude=jitter_amplitude,
            straight=straight,
        )

    _sync_driver(dpy)
    fx, fy = pointer_pos()
    res_glide: dict[str, Any] = {
        "from": {"x": sx, "y": sy},
        "to": {"x": fx, "y": fy},
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }
    if overshoot is not None:
        res_glide["micro_overshoot_px"] = overshoot["overshoot_px"]
    return res_glide


def xlib_micro_drift() -> bool:
    """Emit a subtle 1..3 px passive hand-rest drift during long reading waits (no clicks)."""
    check_failsafe()
    dpy = get_display()
    sw, sh = screen_size()
    cx, cy = pointer_pos()
    target = sample_idle_breathing_drift(cx, cy, sw, sh)
    if target is None:
        return False
    nx, ny = target
    mx = max(4, min(sw - 4, round((cx + nx) * 0.5)))
    my = max(4, min(sh - 4, round((cy + ny) * 0.5)))
    if mx != cx or my != cy:
        _emit_pointer_motion(dpy, mx, my)
        time.sleep(lognormal_delay_s(14.0, sigma=0.20, min_ms=8.0, max_ms=24.0))
    _emit_pointer_motion(dpy, nx, ny, sync=True)
    return True


def xlib_button_click(button: str = "left", clicks: int = 1) -> None:
    if not sys.platform.startswith("linux"):
        get_native_backend().button_click(button=button, clicks=clicks)
        return
    dpy = get_display()
    btn_num = _BUTTON_MAP.get(button, 1)
    clicks = max(1, min(3, int(clicks)))
    for i in range(clicks):
        xtest.fake_input(dpy, X.ButtonPress, btn_num)
        dpy.sync()
        time.sleep(button_dwell_delay_s())
        xtest.fake_input(dpy, X.ButtonRelease, btn_num)
        dpy.sync()
        if i < clicks - 1:
            time.sleep(multi_click_gap_s())


def xlib_key_chord(chord: str) -> bool:
    """Emit a single key or modifier+key chord with staggered human finger timings across Linux/Win/macOS."""
    eff_chord = translate_shortcut_for_os(chord)
    if not sys.platform.startswith("linux"):
        return bool(get_native_backend().key_chord(eff_chord))
    parsed = parse_key_chord(eff_chord)
    if parsed is None:
        return False

    mod_names, main_name = parsed
    dpy = get_display()

    # If single uppercase letter without explicit Shift, add Shift_L naturally
    if len(main_name) == 1 and main_name.isalpha() and main_name.isupper():
        if "Shift_L" not in mod_names and "Shift_R" not in mod_names:
            mod_names = [*mod_names, "Shift_L"]
        main_name = main_name.lower()

    mod_keycodes: list[int] = []
    for m_name in mod_names:
        ks = XK.string_to_keysym(m_name)
        kc = dpy.keysym_to_keycode(ks) if ks else 0
        if not kc:
            return False
        mod_keycodes.append(kc)

    main_ks = XK.string_to_keysym(main_name)
    main_kc = dpy.keysym_to_keycode(main_ks) if main_ks else 0
    if not main_kc:
        return False

    timings = chord_timing_profile_s()
    pressed_mods: list[int] = []
    try:
        for mkc in mod_keycodes:
            xtest.fake_input(dpy, X.KeyPress, mkc)
            dpy.sync()
            pressed_mods.append(mkc)
            time.sleep(timings["modifier_lead_s"])

        xtest.fake_input(dpy, X.KeyPress, main_kc)
        dpy.sync()
        time.sleep(timings["key_dwell_s"])
        xtest.fake_input(dpy, X.KeyRelease, main_kc)
        dpy.sync()

        if pressed_mods:
            time.sleep(timings["modifier_trail_s"])
    finally:
        for mkc in reversed(pressed_mods):
            try:
                xtest.fake_input(dpy, X.KeyRelease, mkc)
                dpy.sync()
            except Exception:
                pass
            if len(pressed_mods) > 1:
                time.sleep(lognormal_delay_s(16.0, sigma=0.25, min_ms=8.0, max_ms=35.0))

    return True


def xlib_type_ascii_char(ch: str) -> bool:
    """Emit a single printable ASCII character (`0x20..0x7E`) with accurate Shift & human dwell."""
    if not sys.platform.startswith("linux"):
        return bool(get_native_backend().type_ascii_char(ch))
    if len(ch) != 1:
        return False
    code = ord(ch)
    if code < 0x20 or code > 0x7E:
        return False
    dpy = get_display()
    kc = dpy.keysym_to_keycode(code)
    if not kc:
        return False
    unshifted = dpy.keycode_to_keysym(kc, 0)
    shifted = dpy.keycode_to_keysym(kc, 1)
    needs_shift = (code != unshifted) and (code == shifted)
    if code != unshifted and not needs_shift:
        return False

    shift_kc = 0
    if needs_shift:
        shift_ks = XK.string_to_keysym("Shift_L")
        shift_kc = dpy.keysym_to_keycode(shift_ks) if shift_ks else 0
        if not shift_kc:
            return False

    timings = chord_timing_profile_s()
    try:
        if shift_kc:
            xtest.fake_input(dpy, X.KeyPress, shift_kc)
            dpy.sync()
            time.sleep(timings["modifier_lead_s"])
        xtest.fake_input(dpy, X.KeyPress, kc)
        dpy.sync()
        time.sleep(lognormal_delay_s(38.0, sigma=0.26, min_ms=20.0, max_ms=78.0))
        xtest.fake_input(dpy, X.KeyRelease, kc)
        dpy.sync()
        if shift_kc:
            time.sleep(timings["modifier_trail_s"])
    finally:
        if shift_kc:
            try:
                xtest.fake_input(dpy, X.KeyRelease, shift_kc)
                dpy.sync()
            except Exception:
                pass
    return True


def xlib_drag(
    sx: int,
    sy: int,
    ex: int,
    ey: int,
    speed_factor: float = 2.2,
    jitter_amplitude: float = SETTINGS.default_jitter,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    xlib_glide(sx, sy, speed_factor=speed_factor, jitter_amplitude=jitter_amplitude)
    time.sleep(aim_settle_delay_s())
    dpy = get_display()
    if sys.platform.startswith("linux"):
        xtest.fake_input(dpy, X.ButtonPress, 1)
        dpy.sync()
    else:
        dpy.mouse_button("left", True)
    time.sleep(lognormal_delay_s(62.0, sigma=0.26, min_ms=36.0, max_ms=115.0))
    try:
        xlib_glide(
            ex,
            ey,
            speed_factor=max(0.5, speed_factor * 0.85),
            jitter_amplitude=jitter_amplitude,
            allow_overshoot=False,
        )
        time.sleep(lognormal_delay_s(58.0, sigma=0.28, min_ms=32.0, max_ms=110.0))
    finally:
        if sys.platform.startswith("linux"):
            xtest.fake_input(dpy, X.ButtonRelease, 1)
            dpy.sync()
        else:
            dpy.mouse_button("left", False)
    return {
        "ok": True,
        "action": "drag",
        "from": {"x": sx, "y": sy},
        "to": {"x": ex, "y": ey},
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }


def xlib_scroll(
    direction: Literal["down", "up", "left", "right"] = "down",
    notches: int = 5,
    target_xy: tuple[int, int] | None = None,
    speed_factor: float = 2.8,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    notches = max(1, min(60, int(notches)))
    if target_xy is not None:
        xlib_glide(target_xy[0], target_xy[1], speed_factor=speed_factor)
        time.sleep(aim_settle_delay_s())

    dpy = get_display()
    btn = _SCROLL_MAP.get(direction, 5)
    strokes = plan_inertial_scroll_strokes(notches)

    for stroke in strokes:
        k = stroke["notches"]
        delays = stroke["inter_notch_delays_s"]
        for i in range(k):
            if sys.platform.startswith("linux"):
                xtest.fake_input(dpy, X.ButtonPress, btn)
                dpy.flush()
                time.sleep(lognormal_delay_s(11.0, sigma=0.20, min_ms=6.0, max_ms=22.0))
                xtest.fake_input(dpy, X.ButtonRelease, btn)
                dpy.sync()
            else:
                dpy.scroll_notch(direction)
            if i < len(delays):
                time.sleep(delays[i])
        if stroke["post_stroke_pause_s"] > 0:
            time.sleep(stroke["post_stroke_pause_s"])

    return {
        "ok": True,
        "action": "scroll",
        "direction": direction,
        "notches": notches,
        "strokes": len(strokes),
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }


def grab_desktop_pil() -> PILImage.Image:
    """Capture the active desktop across Linux X11, Windows DXGI/GDI, and macOS CoreGraphics."""
    get_display()
    mss_kwargs: dict[str, Any] = (
        {"display": get_active_display()} if sys.platform.startswith("linux") else {}
    )
    with mss.mss(**mss_kwargs) as sct:
        mon = sct.monitors[0]
        raw = sct.grab(mon)
        return PILImage.frombytes("RGB", raw.size, raw.rgb)


def capture_raw_jpeg_bytes(
    max_width: int = 1280,
    max_height: int = 800,
    quality: int = 65,
) -> bytes:
    """Capture a desktop JPEG without mutating COORD_STATE (used for diagnostic error snapshots)."""
    pil_img = grab_desktop_pil()

    orig_w, orig_h = pil_img.size
    scale = min(1.0, max_width / orig_w, max_height / orig_h)
    if scale < 1.0:
        pil_img = pil_img.resize(
            (max(1, round(orig_w * scale)), max(1, round(orig_h * scale))),
            PILImage.Resampling.BILINEAR,
        )
    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=max(25, min(95, quality)))
    return buf.getvalue()


def capture_screen(
    detail: ScreenshotDetail = "standard",
    quality: int | None = None,
    max_width: int | None = None,
    max_height: int | None = None,
) -> tuple[ImageContent, dict[str, Any]]:
    if detail == "high":
        mw = max_width or 2560
        mh = max_height or 1600
        qual = quality or 78
    else:
        mw = max_width or 1280
        mh = max_height or 800
        qual = quality or 68

    qual = max(25, min(95, int(qual)))
    mw = max(320, int(mw))
    mh = max(240, int(mh))

    pil_img = grab_desktop_pil()

    orig_w, orig_h = pil_img.size
    scale = min(1.0, mw / orig_w, mh / orig_h)
    if scale < 1.0:
        new_w = max(1, round(orig_w * scale))
        new_h = max(1, round(orig_h * scale))
        pil_img = pil_img.resize((new_w, new_h), PILImage.Resampling.BILINEAR)
    else:
        scale = 1.0
        new_w, new_h = orig_w, orig_h

    COORD_STATE.last_scale = scale
    COORD_STATE.last_image_w = new_w
    COORD_STATE.last_image_h = new_h
    COORD_STATE.has_screenshot = True

    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=qual)
    jpeg_bytes = buf.getvalue()

    cx, cy = pointer_pos()
    meta = {
        "image_width": new_w,
        "image_height": new_h,
        "desktop_width": orig_w,
        "desktop_height": orig_h,
        "scale": round(scale, 6),
        "detail": detail,
        "bytes": len(jpeg_bytes),
        "cursor_in_image": {"x": round(cx * scale), "y": round(cy * scale)},
        "cursor_desktop": {"x": cx, "y": cy},
        "coordinate_note": (
            f"Pass (x, y) directly from this {new_w}x{new_h} image; "
            f"server auto-maps to {orig_w}x{orig_h} desktop."
        ),
    }
    return Image(data=jpeg_bytes, format="jpeg").to_image_content(), meta


def format_result(
    payload: dict[str, Any],
    screenshot_after: bool = False,
    settle_ms: int = 160,
    detail: ScreenshotDetail = "standard",
) -> list[ImageContent | TextContent]:
    if not screenshot_after:
        return [TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]
    if settle_ms > 0:
        time.sleep(settle_ms / 1000.0)
    img_content, shot_meta = capture_screen(detail=detail)
    payload["screenshot"] = shot_meta
    return [
        img_content,
        TextContent(type="text", text=json.dumps(payload, ensure_ascii=False)),
    ]
