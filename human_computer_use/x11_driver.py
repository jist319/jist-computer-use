"""X11 XTEST human-trajectory mouse driver, screenshot capture, and coordinate scaling."""

from __future__ import annotations

import fcntl
import io
import json
import os
import random
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import mss
import Xlib.display
from mcp.server.mcpserver import Image
from mcp.types import ImageContent, TextContent
from PIL import Image as PILImage
from Xlib import X, XK
from Xlib.ext import xtest

from .config import SETTINGS
from .human_kinematics import (
    aim_settle_delay_s,
    button_dwell_delay_s,
    chord_timing_profile_s,
    lognormal_delay_s,
    multi_click_gap_s,
    parse_key_chord,
    plan_inertial_scroll_strokes,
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
_DPY: Xlib.display.Display | None = None
_DPY_NAME: str | None = None
_CONTROLLER_CACHE: dict[tuple[int, float, float, bool], Any] = {}

_VIRTUAL_DISPLAY_ALIASES = frozenset({"virtual", "agent", "background", "bg", "sandbox"})
_HOST_DISPLAY_ALIASES = frozenset({"host", "main", "primary", "physical", "user"})
_DISPLAY_PATTERN = re.compile(r"^:\d+(?:\.\d+)?$")


def get_active_display() -> str:
    """Return the currently targeted X11 DISPLAY string (e.g. ':99' or ':1')."""
    return (os.environ.get("DISPLAY") or SETTINGS.default_display or ":1").strip()


def resolve_display_target(target: str) -> str:
    """Resolve friendly display aliases ('virtual', 'host') or explicit ':N' display strings."""
    raw = (target or "").strip()
    low = raw.lower()
    if low in _VIRTUAL_DISPLAY_ALIASES:
        return (
            SETTINGS.default_display
            if (SETTINGS.default_display and SETTINGS.default_display != SETTINGS.host_display)
            else ":99"
        )
    if low in _HOST_DISPLAY_ALIASES:
        return SETTINGS.host_display or ":1"
    if raw.isdigit():
        return f":{raw}"
    if not _DISPLAY_PATTERN.match(raw):
        raise ValueError(
            f"Invalid display '{target}'. Use ':99', ':1', 'virtual' (background desktop), or 'host' (main desktop)."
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
    """Ensure the isolated TigerVNC/Openbox background desktop is running (MCP stdio-safe)."""
    target = (display or get_active_display()).strip()
    if not is_virtual_display(target):
        return False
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
    target = (display or get_active_display()).strip()
    safe_key = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in target)
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    base = Path(xdg) / "hcu" if (xdg and os.path.isdir(xdg)) else Path(f"/tmp/hcu_uid{os.getuid()}")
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


def get_display() -> Xlib.display.Display:
    """Return a persistent X11 Display connection with auto-reconnect, display-switch tracking, and `:99` auto-wake."""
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
    """Dynamically switch the active X11 target display between background ':99' and host ':1'."""
    prev_display = get_active_display()
    target_display = resolve_display_target(display)

    os.environ["DISPLAY"] = target_display
    _reset_display_connection()
    COORD_STATE.has_screenshot = False

    try:
        dpy = get_display()
        s = dpy.screen()
        sw, sh = int(s.width_in_pixels), int(s.height_in_pixels)
        cx, cy = pointer_pos()
    except Exception as exc:
        os.environ["DISPLAY"] = prev_display
        _reset_display_connection()
        return {
            "ok": False,
            "action": "switch_display",
            "requested_display": target_display,
            "active_display": prev_display,
            "error": f"Failed to connect to DISPLAY={target_display}: {exc}",
        }

    return {
        "ok": True,
        "action": "switch_display",
        "previous_display": prev_display,
        "active_display": target_display,
        "mode": "virtual_background" if is_virtual_display(target_display) else "host_physical",
        "desktop_width": sw,
        "desktop_height": sh,
        "cursor": {"x": cx, "y": cy},
    }


def screen_size() -> tuple[int, int]:
    s = get_display().screen()
    return int(s.width_in_pixels), int(s.height_in_pixels)


def pointer_pos() -> tuple[int, int]:
    qp = get_display().screen().root.query_pointer()
    return int(qp.root_x), int(qp.root_y)


def check_failsafe() -> None:
    cx, cy = pointer_pos()
    if cx <= 1 and cy <= 1:
        raise FailSafeTriggeredError(
            "Aborted by physical fail-safe: cursor was moved to top-left corner (0, 0)."
        )


def _import_humanmouse() -> Any:
    """Import `humanmouse` safely (its transitive `mouseinfo` dependency connects to DISPLAY at import time)."""
    try:
        import humanmouse as hm

        return hm
    except Exception:
        if SETTINGS.auto_start_virtual_display and is_virtual_display():
            ensure_virtual_display_running()
            time.sleep(0.2)
            import humanmouse as hm

            return hm
        prev = os.environ.get("DISPLAY")
        if prev != SETTINGS.host_display and SETTINGS.host_display:
            try:
                os.environ["DISPLAY"] = SETTINGS.host_display
                import humanmouse as hm

                return hm
            finally:
                if prev is not None:
                    os.environ["DISPLAY"] = prev
        raise


def get_controller(
    num_points: int = 50,
    jitter_amplitude: float = SETTINGS.default_jitter,
    speed_factor: float = SETTINGS.default_speed_factor,
    straight: bool = False,
) -> Any:
    key = (num_points, round(jitter_amplitude, 3), round(speed_factor, 3), straight)
    ctrl = _CONTROLLER_CACHE.get(key)
    if ctrl is None:
        hm = _import_humanmouse()
        ctrl = hm.create_controller(
            num_points=num_points,
            jitter_amplitude=jitter_amplitude,
            speed_factor=speed_factor,
            straight=straight,
        )
        _CONTROLLER_CACHE[key] = ctrl
    return ctrl


def prewarm_controller() -> None:
    """Pre-warm default PCA+GMM model at startup so first move has zero load lag."""
    try:
        warm = get_controller()
        warm._generate_trajectory((10.0, 10.0), (200.0, 200.0), seed=1)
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


def xlib_glide(
    target_x: int,
    target_y: int,
    speed_factor: float = SETTINGS.default_speed_factor,
    jitter_amplitude: float = SETTINGS.default_jitter,
    straight: bool = False,
) -> dict[str, Any]:
    """Execute HumanMoveMouse trajectory via direct Xlib XTEST + monotonic deadline pacing."""
    check_failsafe()
    dpy = get_display()
    sw, sh = screen_size()
    sx, sy = pointer_pos()
    dist = ((target_x - sx) ** 2 + (target_y - sy) ** 2) ** 0.5

    t0 = time.perf_counter()
    if dist <= 2.5:
        xtest.fake_input(dpy, X.MotionNotify, x=int(target_x), y=int(target_y))
        dpy.sync()
        return {
            "from": {"x": sx, "y": sy},
            "to": {"x": target_x, "y": target_y},
            "duration_ms": round((time.perf_counter() - t0) * 1000),
        }

    pts = 28 if dist < 180 else (42 if dist < 600 else 55)
    eff_speed = max(0.3, float(speed_factor))
    ctrl = get_controller(
        num_points=pts,
        jitter_amplitude=jitter_amplitude,
        speed_factor=eff_speed,
        straight=straight,
    )
    xy, dt = ctrl._generate_trajectory((float(sx), float(sy)), (float(target_x), float(target_y)))

    t_start = time.perf_counter()
    cum_t = 0.0
    last_px, last_py = sx, sy

    for i in range(1, len(xy)):
        if (i & 7) == 0:
            check_failsafe()
        step_dt = float(dt[i]) / eff_speed if dt[i] > 0 else 0.0
        cum_t += step_dt
        rem = (t_start + cum_t) - time.perf_counter()
        if rem > 0.0008:
            time.sleep(rem)

        px = max(2, min(sw - 2, int(round(float(xy[i, 0])))))
        py = max(2, min(sh - 2, int(round(float(xy[i, 1])))))
        if px != last_px or py != last_py:
            xtest.fake_input(dpy, X.MotionNotify, x=px, y=py)
            dpy.flush()
            last_px, last_py = px, py

    dpy.sync()
    fx, fy = pointer_pos()
    return {
        "from": {"x": sx, "y": sy},
        "to": {"x": fx, "y": fy},
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }


def xlib_button_click(button: str = "left", clicks: int = 1) -> None:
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
    """Emit a single key or modifier+key chord via XTEST with staggered human finger timings.

    Example (`ctrl+v`):
      Control_L down -> 20..80ms -> v down -> 25..95ms -> v up -> 10..65ms -> Control_L up.
    Returns False if `chord` cannot be mapped directly to X11 keycodes (caller may fallback).
    """
    parsed = parse_key_chord(chord)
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
    xtest.fake_input(dpy, X.ButtonPress, 1)
    dpy.sync()
    time.sleep(lognormal_delay_s(62.0, sigma=0.26, min_ms=36.0, max_ms=115.0))
    try:
        xlib_glide(
            ex,
            ey,
            speed_factor=max(0.5, speed_factor * 0.85),
            jitter_amplitude=jitter_amplitude,
        )
        time.sleep(lognormal_delay_s(58.0, sigma=0.28, min_ms=32.0, max_ms=110.0))
    finally:
        xtest.fake_input(dpy, X.ButtonRelease, 1)
        dpy.sync()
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
            xtest.fake_input(dpy, X.ButtonPress, btn)
            dpy.flush()
            time.sleep(lognormal_delay_s(11.0, sigma=0.20, min_ms=6.0, max_ms=22.0))
            xtest.fake_input(dpy, X.ButtonRelease, btn)
            dpy.sync()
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


def capture_raw_jpeg_bytes(
    max_width: int = 1280,
    max_height: int = 800,
    quality: int = 65,
) -> bytes:
    """Capture a desktop JPEG without mutating COORD_STATE (used for diagnostic error snapshots)."""
    get_display()
    with mss.MSS(display=get_active_display()) as sct:
        mon = sct.monitors[0]
        raw = sct.grab(mon)
        pil_img = PILImage.frombytes("RGB", raw.size, raw.rgb)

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

    get_display()
    with mss.MSS(display=get_active_display()) as sct:
        mon = sct.monitors[0]
        raw = sct.grab(mon)
        pil_img = PILImage.frombytes("RGB", raw.size, raw.rgb)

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
