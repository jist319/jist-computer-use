#!/usr/bin/env python3
"""
High-Speed HumanMoveMouse MCP Server (v2.0.0) for Debian/Linux X11 Desktop.

Key speed & realism architecture:
1. Direct Xlib XTEST trajectory execution with monotonic clock deadline pacing:
   - Preserves 100% of Tomotsugu-dev/HumanMoveMouse's PCA+GMM statistical human
     curvature, non-uniform dt acceleration/deceleration, and micro-jitter.
   - Eliminates PyAutoGUI's per-step blocking X11 round-trips (~5-6x faster glide,
     ~0.20s-0.42s per human stroke).
2. `run_batch`: Execute multi-step UI macros (click -> clear -> paste title ->
   click body -> paste body -> add_hashtags -> scroll -> select_file_dialog) in
   ONE single LLM turn, cutting LLM round-trip latency by 75%-85%.
3. `select_file_dialog`: Instant 1-second GTK/Portal file picker selection via
   Ctrl+L + clipboard path paste + Enter (no visual folder browsing).
4. `open_chrome_tabs` & `switch_chrome_tab`: Open multiple creator platform tabs
   concurrently in the user's running daily Chrome so video uploads run in parallel.
5. Smart 1280x800 default JPEG screenshots (~75% fewer visual tokens) with
   automatic transparent scaling back to native desktop pixels (e.g. 2560x1600).
"""
from __future__ import annotations

import io
import json
import os
import random
import shutil
import subprocess
import time
from typing import Any, Literal

import humanmouse
import mss
import Xlib.display
from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ImageContent, TextContent
from PIL import Image as PILImage
from Xlib import X
from Xlib.ext import xtest

SERVER_INSTRUCTIONS = (
    "High-speed Linux X11 desktop automation powered by HumanMoveMouse (v2.0). "
    "SPEED BEST PRACTICES (CRITICAL): "
    "1) ALWAYS prefer `run_batch` whenever 2 or more consecutive steps can be predicted from the "
    "current screen (e.g., click upload button -> wait 700ms -> select_file_dialog, OR click title -> "
    "type_text(clear_first=true) -> click description -> type_text -> add_hashtags -> scroll). "
    "Batching avoids slow per-step LLM round-trips. "
    "2) When working across multiple websites/platforms, call `open_chrome_tabs` ONCE at the start to "
    "open all target URLs in parallel inside the user's daily Chrome, trigger video/file uploads early "
    "so uploads progress concurrently in background tabs, and use `switch_chrome_tab` to cycle tabs. "
    "3) NEVER visually browse folders inside a Linux GTK file-open dialog: after clicking an upload "
    "button, call `select_file_dialog(file_path='/abs/path/to/file.mp4')` to select the file in 1 second. "
    "4) Coordinates: `screenshot` defaults to 1280x800 (`detail='standard'`) for fast vision inference. "
    "Pass `(x, y)` directly as seen in the latest screenshot image (e.g. 0..1280, 0..800); the server "
    "automatically scales coordinates to the native desktop (e.g. 2560x1600). Use `detail='high'` only "
    "when tiny text cannot be read at 1280x800. "
    "5) Safety boundaries: NEVER attempt to solve, drag, or bypass CAPTCHAs, slider verifications, or "
    "anti-bot challenges; stop and ask the user to complete verification manually. Pause before final "
    "payment, irreversible deletion, or unconfirmed sensitive submission."
)

mcp = MCPServer(
    name="human-computer-use",
    version="2.0.0",
    description="High-speed human-trajectory Linux X11 Computer Use MCP server powered by HumanMoveMouse",
    instructions=SERVER_INSTRUCTIONS,
)

# Persistent X11 connection for sub-millisecond pointer queries & XTEST events
_DPY: Xlib.display.Display | None = None
_LAST_SCALE: float = 1.0
_LAST_IMAGE_W: int = 2560
_LAST_IMAGE_H: int = 1600
_HAS_SCREENSHOT: bool = False
_CONTROLLER_CACHE: dict[tuple[int, float, float, bool], Any] = {}

_BUTTON_MAP: dict[str, int] = {"left": 1, "middle": 2, "right": 3}


def _get_display() -> Xlib.display.Display:
    global _DPY
    if _DPY is None:
        _DPY = Xlib.display.Display(os.environ.get("DISPLAY"))
    return _DPY


def _screen_size() -> tuple[int, int]:
    s = _get_display().screen()
    return int(s.width_in_pixels), int(s.height_in_pixels)


def _pointer_pos() -> tuple[int, int]:
    qp = _get_display().screen().root.query_pointer()
    return int(qp.root_x), int(qp.root_y)


def _check_failsafe() -> None:
    cx, cy = _pointer_pos()
    if cx <= 1 and cy <= 1:
        raise RuntimeError(
            "Aborted by physical fail-safe: cursor was moved to top-left corner (0, 0)."
        )


def _get_controller(
    num_points: int = 50,
    jitter_amplitude: float = 0.3,
    speed_factor: float = 2.6,
    straight: bool = False,
) -> Any:
    key = (num_points, round(jitter_amplitude, 3), round(speed_factor, 3), straight)
    ctrl = _CONTROLLER_CACHE.get(key)
    if ctrl is None:
        ctrl = humanmouse.create_controller(
            num_points=num_points,
            jitter_amplitude=jitter_amplitude,
            speed_factor=speed_factor,
            straight=straight,
        )
        _CONTROLLER_CACHE[key] = ctrl
    return ctrl


# Pre-warm default PCA+GMM model at import so first move has zero load lag
try:
    _warm = _get_controller()
    _warm._generate_trajectory((10, 10), (200, 200), seed=1)
except Exception:
    pass


def _resolve_xy(
    x: int | float,
    y: int | float,
    coordinate_space: Literal["auto", "screenshot", "desktop"] = "auto",
) -> tuple[int, int]:
    sw, sh = _screen_size()
    fx, fy = float(x), float(y)

    if coordinate_space == "screenshot":
        scale = _LAST_SCALE if _LAST_SCALE > 0 else 1.0
        rx, ry = round(fx / scale), round(fy / scale)
    elif coordinate_space == "desktop":
        rx, ry = round(fx), round(fy)
    else:
        # "auto": if a downscaled screenshot was taken and (x, y) fits inside its bounds,
        # map from screenshot coordinates -> desktop coordinates; otherwise treat as desktop.
        if (
            _HAS_SCREENSHOT
            and _LAST_SCALE < 1.0
            and _LAST_SCALE > 0
            and fx <= (_LAST_IMAGE_W + 4)
            and fy <= (_LAST_IMAGE_H + 4)
        ):
            rx, ry = round(fx / _LAST_SCALE), round(fy / _LAST_SCALE)
        else:
            rx, ry = round(fx), round(fy)

    rx = max(3, min(sw - 3, rx))
    ry = max(3, min(sh - 3, ry))
    return rx, ry


def _xlib_glide(
    target_x: int,
    target_y: int,
    speed_factor: float = 2.6,
    jitter_amplitude: float = 0.3,
    straight: bool = False,
) -> dict[str, Any]:
    """Execute HumanMoveMouse trajectory via direct Xlib XTEST + monotonic deadline pacing."""
    _check_failsafe()
    dpy = _get_display()
    sw, sh = _screen_size()
    sx, sy = _pointer_pos()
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

    # Adaptive point count: fewer samples for short hops, 55 for cross-screen sweeps
    pts = 28 if dist < 180 else (42 if dist < 600 else 55)
    eff_speed = max(0.3, float(speed_factor))
    ctrl = _get_controller(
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
            _check_failsafe()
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
    fx, fy = _pointer_pos()
    return {
        "from": {"x": sx, "y": sy},
        "to": {"x": fx, "y": fy},
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }


def _xlib_button_click(button: str = "left", clicks: int = 1) -> None:
    dpy = _get_display()
    btn_num = _BUTTON_MAP.get(button, 1)
    clicks = max(1, min(3, int(clicks)))
    for i in range(clicks):
        xtest.fake_input(dpy, X.ButtonPress, btn_num)
        dpy.sync()
        time.sleep(random.uniform(0.038, 0.082))
        xtest.fake_input(dpy, X.ButtonRelease, btn_num)
        dpy.sync()
        if i < clicks - 1:
            time.sleep(random.uniform(0.055, 0.120))


def _capture_screen(
    detail: Literal["standard", "high"] = "standard",
    quality: int | None = None,
    max_width: int | None = None,
    max_height: int | None = None,
) -> tuple[ImageContent, dict[str, Any]]:
    global _LAST_SCALE, _LAST_IMAGE_W, _LAST_IMAGE_H, _HAS_SCREENSHOT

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

    with mss.MSS() as sct:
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

    _LAST_SCALE = scale
    _LAST_IMAGE_W = new_w
    _LAST_IMAGE_H = new_h
    _HAS_SCREENSHOT = True

    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=qual)
    jpeg_bytes = buf.getvalue()

    cx, cy = _pointer_pos()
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


def _format_result(
    payload: dict[str, Any],
    screenshot_after: bool = False,
    settle_ms: int = 160,
    detail: Literal["standard", "high"] = "standard",
) -> list[ImageContent | TextContent]:
    if not screenshot_after:
        return [TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]
    if settle_ms > 0:
        time.sleep(settle_ms / 1000.0)
    img_content, shot_meta = _capture_screen(detail=detail)
    payload["screenshot"] = shot_meta
    return [
        img_content,
        TextContent(type="text", text=json.dumps(payload, ensure_ascii=False)),
    ]


def _paste_clipboard_text(text: str) -> None:
    prev_clip: bytes | None = None
    try:
        prev_clip = subprocess.check_output(
            ["xclip", "-selection", "clipboard", "-o"],
            stderr=subprocess.DEVNULL,
            timeout=1.0,
        )
    except Exception:
        prev_clip = None

    subprocess.run(
        ["xclip", "-selection", "clipboard", "-i"],
        input=text.encode("utf-8"),
        check=True,
        timeout=2.0,
    )
    time.sleep(0.035)
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", "ctrl+v"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.085)
    if prev_clip is not None:
        try:
            subprocess.run(
                ["xclip", "-selection", "clipboard", "-i"],
                input=prev_clip,
                check=False,
                timeout=1.0,
            )
        except Exception:
            pass


def _list_windows_data() -> dict[str, Any]:
    wmctrl_bin = shutil.which("wmctrl") or os.path.expanduser("~/.local/bin/wmctrl")
    active_id: int | None = None
    try:
        out_active = subprocess.check_output(
            ["xdotool", "getactivewindow"], text=True, stderr=subprocess.DEVNULL
        ).strip()
        if out_active:
            active_id = int(out_active)
    except Exception:
        pass

    windows: list[dict[str, Any]] = []
    if os.path.exists(wmctrl_bin):
        raw = subprocess.check_output(
            [wmctrl_bin, "-l", "-p", "-G", "-x"], text=True, stderr=subprocess.DEVNULL
        )
        for line in raw.splitlines():
            parts = line.split(None, 9)
            if len(parts) < 9:
                continue
            hex_id, desk, pid, wx, wy, ww, wh, wm_class = parts[:8]
            title = parts[9] if len(parts) >= 10 else ""
            wid = int(hex_id, 16)
            windows.append(
                {
                    "window_id": wid,
                    "hex_id": hex_id,
                    "workspace": int(desk),
                    "pid": int(pid),
                    "bounds": {"x": int(wx), "y": int(wy), "width": int(ww), "height": int(wh)},
                    "wm_class": wm_class,
                    "title": title,
                    "focused": (active_id == wid),
                }
            )
    return {"active_window_id": active_id, "windows": windows}


def _activate_window_impl(
    window_id: int | None = None,
    title: str | None = None,
    wm_class: str | None = None,
) -> dict[str, Any]:
    target_wid = window_id
    matched_win: dict[str, Any] | None = None
    for w in _list_windows_data()["windows"]:
        if target_wid is not None and w["window_id"] == target_wid:
            matched_win = w
            break
        if target_wid is None:
            if wm_class and wm_class.lower() not in w["wm_class"].lower():
                continue
            if title and title.lower() not in w["title"].lower():
                continue
            if wm_class or title:
                matched_win = w
                target_wid = w["window_id"]
                break

    if target_wid is None:
        return {"ok": False, "error": "No matching window found"}

    subprocess.run(
        ["xdotool", "windowactivate", "--sync", str(target_wid)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"ok": True, "activated_window_id": target_wid, "window": matched_win}


def _type_text_impl(
    text: str,
    method: Literal["paste", "keys"] = "paste",
    clear_first: bool = False,
    press_enter: bool = False,
) -> dict[str, Any]:
    if clear_first:
        subprocess.run(
            ["xdotool", "key", "--clearmodifiers", "ctrl+a", "BackSpace"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.06)

    effective_method = "paste" if (method == "paste" or not text.isascii()) else "keys"
    if effective_method == "paste":
        _paste_clipboard_text(text)
    else:
        for ch in text:
            if ch == "\n":
                subprocess.run(["xdotool", "key", "Return"], check=False)
            else:
                subprocess.run(["xdotool", "type", "--delay", "0", "--", ch], check=False)
            time.sleep(random.uniform(0.025, 0.065))

    if press_enter:
        time.sleep(random.uniform(0.05, 0.11))
        subprocess.run(
            ["xdotool", "key", "--clearmodifiers", "Return"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return {
        "ok": True,
        "action": "type_text",
        "method": effective_method,
        "length": len(text),
        "cleared_first": clear_first,
        "pressed_enter": press_enter,
    }


def _add_hashtags_impl(
    tags: list[str],
    confirm_key: Literal["Return", "space", "Tab"] = "Return",
    wait_ms: int = 420,
) -> dict[str, Any]:
    wait_s = max(0.1, min(3.0, wait_ms / 1000.0))
    added: list[str] = []
    for raw_tag in tags:
        clean = raw_tag.strip().lstrip("#")
        if not clean:
            continue
        _paste_clipboard_text(f"#{clean}")
        time.sleep(wait_s)
        subprocess.run(
            ["xdotool", "key", "--clearmodifiers", confirm_key],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.10)
        if confirm_key != "space":
            subprocess.run(
                ["xdotool", "key", "--clearmodifiers", "space"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.05)
        added.append(f"#{clean}")
    return {"ok": True, "action": "add_hashtags", "added": added}


def _select_file_dialog_impl(
    file_path: str,
    wait_for_dialog_ms: int = 2500,
) -> dict[str, Any]:
    abs_path = os.path.abspath(os.path.expanduser(file_path))
    if not os.path.exists(abs_path):
        return {"ok": False, "error": f"File does not exist: {abs_path}"}

    # Wait up to wait_for_dialog_ms for a GTK / portal file dialog to become active
    dialog_wid: int | None = None
    deadline = time.monotonic() + max(0.2, min(10.0, wait_for_dialog_ms / 1000.0))
    dialog_keywords = ("打开", "选择", "上传", "文件", "open", "choose", "select", "upload", "portal")

    while time.monotonic() < deadline:
        wdata = _list_windows_data()
        act_id = wdata["active_window_id"]
        for w in wdata["windows"]:
            title_l = w["title"].lower()
            cls_l = w["wm_class"].lower()
            is_picker = (
                "xdg-desktop-portal" in cls_l
                or any(k in title_l for k in dialog_keywords)
                and ("chrome" not in title_l or w["bounds"]["width"] < 2400)
            )
            if is_picker:
                dialog_wid = w["window_id"]
                if act_id != dialog_wid:
                    subprocess.run(
                        ["xdotool", "windowactivate", "--sync", str(dialog_wid)],
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                break
        if dialog_wid is not None:
            break
        time.sleep(0.12)

    time.sleep(0.15)
    # In GTK3/GTK4 FileChooser, Ctrl+L opens/focuses the direct Location path entry
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", "ctrl+l"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.16)
    _paste_clipboard_text(abs_path)
    time.sleep(0.16)
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", "Return"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.42)

    # If GTK4 autocomplete popup absorbed the first Return and dialog is still open, press Return once more
    if dialog_wid is not None:
        still_open = any(w["window_id"] == dialog_wid for w in _list_windows_data()["windows"])
        if still_open:
            subprocess.run(
                ["xdotool", "key", "--clearmodifiers", "Return"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.25)

    return {
        "ok": True,
        "action": "select_file_dialog",
        "file_path": abs_path,
        "detected_dialog_window_id": dialog_wid,
    }


def _open_chrome_tabs_impl(urls: list[str], activate: bool = True, wait_ms: int = 900) -> dict[str, Any]:
    clean_urls = [u.strip() for u in urls if u and u.strip()]
    if not clean_urls:
        return {"ok": False, "error": "No valid URLs provided"}

    chrome_bin = "/opt/google/chrome/chrome"
    if not os.path.exists(chrome_bin):
        chrome_bin = shutil.which("google-chrome") or "google-chrome"

    subprocess.Popen(
        [chrome_bin, *clean_urls],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    if wait_ms > 0:
        time.sleep(min(8.0, wait_ms / 1000.0))
    if activate:
        _activate_window_impl(wm_class="google-chrome")
    return {"ok": True, "action": "open_chrome_tabs", "opened_count": len(clean_urls), "urls": clean_urls}


def _switch_chrome_tab_impl(
    tab_index: int | None = None,
    direction: Literal["next", "prev"] | None = None,
) -> dict[str, Any]:
    if tab_index is not None:
        idx = max(1, min(9, int(tab_index)))
        chord = f"ctrl+{idx}"
    elif direction == "prev":
        chord = "ctrl+shift+Tab"
    else:
        chord = "ctrl+Tab"
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", chord],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"ok": True, "action": "switch_chrome_tab", "chord": chord}


@mcp.tool()
def screenshot(
    detail: Literal["standard", "high"] = "standard",
    quality: int | None = None,
) -> list[ImageContent | TextContent]:
    """Capture the X11 desktop screen. 'standard' (1280x800) is fast & low-token; 'high' is native 2560x1600."""
    img_content, meta = _capture_screen(detail=detail, quality=quality)
    return [img_content, TextContent(type="text", text=json.dumps(meta, ensure_ascii=False))]


@mcp.tool()
def get_cursor_position() -> str:
    """Return live X11 cursor position and desktop dimensions."""
    sw, sh = _screen_size()
    cx, cy = _pointer_pos()
    return json.dumps(
        {"x": cx, "y": cy, "desktop_width": sw, "desktop_height": sh}, ensure_ascii=False
    )


@mcp.tool()
def list_windows() -> str:
    """List open X11 desktop windows (window_id, pid, wm_class, title, bounds, focused)."""
    return json.dumps(_list_windows_data(), ensure_ascii=False)


@mcp.tool()
def activate_window(
    window_id: int | None = None,
    title: str | None = None,
    wm_class: str | None = None,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Bring a target X11 window to the front by window_id, title substring, or wm_class."""
    res = _activate_window_impl(window_id=window_id, title=title, wm_class=wm_class)
    return _format_result(res, screenshot_after=screenshot_after, settle_ms=160)


@mcp.tool()
def open_chrome_tabs(
    urls: list[str],
    activate: bool = True,
    wait_ms: int = 1200,
    screenshot_after: bool = True,
) -> list[ImageContent | TextContent]:
    """Open multiple URLs concurrently in the user's running daily Chrome (ideal for parallel multi-platform uploads)."""
    res = _open_chrome_tabs_impl(urls=urls, activate=activate, wait_ms=wait_ms)
    return _format_result(res, screenshot_after=screenshot_after, settle_ms=150)


@mcp.tool()
def switch_chrome_tab(
    tab_index: int | None = None,
    direction: Literal["next", "prev"] | None = "next",
    screenshot_after: bool = True,
) -> list[ImageContent | TextContent]:
    """Switch Chrome tabs quickly: tab_index (1-8, or 9 for last tab) or direction ('next'/'prev')."""
    res = _switch_chrome_tab_impl(tab_index=tab_index, direction=direction)
    return _format_result(res, screenshot_after=screenshot_after, settle_ms=160)


@mcp.tool()
def select_file_dialog(
    file_path: str,
    wait_for_dialog_ms: int = 2500,
    screenshot_after: bool = True,
) -> list[ImageContent | TextContent]:
    """Instantly select a local file (e.g. .mp4 video or cover image) in an open Linux GTK/Chrome file dialog via Ctrl+L."""
    res = _select_file_dialog_impl(file_path=file_path, wait_for_dialog_ms=wait_for_dialog_ms)
    return _format_result(res, screenshot_after=screenshot_after, settle_ms=250)


@mcp.tool()
def move_mouse(
    x: int,
    y: int,
    speed_factor: float = 2.6,
    jitter_amplitude: float = 0.3,
    straight: bool = False,
    coordinate_space: Literal["auto", "screenshot", "desktop"] = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Move cursor smoothly along a HumanMoveMouse trajectory to (x, y)."""
    tx, ty = _resolve_xy(x, y, coordinate_space)
    glide = _xlib_glide(
        tx, ty, speed_factor=speed_factor, jitter_amplitude=jitter_amplitude, straight=straight
    )
    return _format_result(
        {"ok": True, "action": "move_mouse", "requested": {"x": tx, "y": ty}, **glide},
        screenshot_after=screenshot_after,
        settle_ms=100,
    )


@mcp.tool()
def click(
    x: int,
    y: int,
    button: Literal["left", "right", "middle"] = "left",
    clicks: int = 1,
    speed_factor: float = 2.6,
    jitter_amplitude: float = 0.3,
    straight: bool = False,
    coordinate_space: Literal["auto", "screenshot", "desktop"] = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Glide smoothly via HumanMoveMouse to (x, y) and click with realistic finger press timing."""
    tx, ty = _resolve_xy(x, y, coordinate_space)
    t0 = time.perf_counter()
    glide = _xlib_glide(
        tx, ty, speed_factor=speed_factor, jitter_amplitude=jitter_amplitude, straight=straight
    )
    time.sleep(random.uniform(0.035, 0.085))
    _xlib_button_click(button=button, clicks=clicks)
    total_ms = round((time.perf_counter() - t0) * 1000)
    return _format_result(
        {
            "ok": True,
            "action": "click",
            "button": button,
            "clicks": clicks,
            "from": glide["from"],
            "clicked_at": glide["to"],
            "duration_ms": total_ms,
        },
        screenshot_after=screenshot_after,
        settle_ms=180,
    )


@mcp.tool()
def drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    speed_factor: float = 2.2,
    jitter_amplitude: float = 0.3,
    coordinate_space: Literal["auto", "screenshot", "desktop"] = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Glide to (start_x, start_y) and drag smoothly to (end_x, end_y). Never use for CAPTCHA sliders."""
    sx, sy = _resolve_xy(start_x, start_y, coordinate_space)
    ex, ey = _resolve_xy(end_x, end_y, coordinate_space)
    t0 = time.perf_counter()
    _xlib_glide(sx, sy, speed_factor=speed_factor, jitter_amplitude=jitter_amplitude)
    time.sleep(random.uniform(0.04, 0.09))
    dpy = _get_display()
    xtest.fake_input(dpy, X.ButtonPress, 1)
    dpy.sync()
    time.sleep(random.uniform(0.04, 0.08))
    try:
        _xlib_glide(ex, ey, speed_factor=max(0.5, speed_factor * 0.85), jitter_amplitude=jitter_amplitude)
        time.sleep(random.uniform(0.04, 0.09))
    finally:
        xtest.fake_input(dpy, X.ButtonRelease, 1)
        dpy.sync()
    return _format_result(
        {
            "ok": True,
            "action": "drag",
            "from": {"x": sx, "y": sy},
            "to": {"x": ex, "y": ey},
            "duration_ms": round((time.perf_counter() - t0) * 1000),
        },
        screenshot_after=screenshot_after,
        settle_ms=180,
    )


@mcp.tool()
def scroll(
    direction: Literal["down", "up", "left", "right"] = "down",
    notches: int = 5,
    x: int | None = None,
    y: int | None = None,
    speed_factor: float = 2.8,
    coordinate_space: Literal["auto", "screenshot", "desktop"] = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Optionally move smoothly to (x, y), then scroll mouse wheel notches with natural cadence."""
    notches = max(1, min(40, int(notches)))
    if x is not None and y is not None:
        tx, ty = _resolve_xy(x, y, coordinate_space)
        _xlib_glide(tx, ty, speed_factor=speed_factor)
        time.sleep(random.uniform(0.03, 0.06))

    dpy = _get_display()
    btn_map = {"up": 4, "down": 5, "left": 6, "right": 7}
    btn = btn_map[direction]
    for i in range(notches):
        xtest.fake_input(dpy, X.ButtonPress, btn)
        xtest.fake_input(dpy, X.ButtonRelease, btn)
        dpy.sync()
        if i < notches - 1:
            time.sleep(random.uniform(0.020, 0.048))

    return _format_result(
        {"ok": True, "action": "scroll", "direction": direction, "notches": notches},
        screenshot_after=screenshot_after,
        settle_ms=160,
    )


@mcp.tool()
def type_text(
    text: str,
    method: Literal["paste", "keys"] = "paste",
    clear_first: bool = False,
    press_enter: bool = False,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Input text into the focused field. Set clear_first=true to replace existing text (Ctrl+A + BackSpace)."""
    res = _type_text_impl(
        text=text, method=method, clear_first=clear_first, press_enter=press_enter
    )
    return _format_result(res, screenshot_after=screenshot_after, settle_ms=160)


@mcp.tool()
def add_hashtags(
    tags: list[str],
    confirm_key: Literal["Return", "space", "Tab"] = "Return",
    wait_ms: int = 420,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Paste multiple #hashtags into creator studio editors (pauses wait_ms per tag for autocomplete popup, then confirms)."""
    res = _add_hashtags_impl(tags=tags, confirm_key=confirm_key, wait_ms=wait_ms)
    return _format_result(res, screenshot_after=screenshot_after, settle_ms=160)


@mcp.tool()
def press_key(
    key: str,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Send a keyboard key or shortcut chord via xdotool (e.g. 'Return', 'Escape', 'Tab', 'ctrl+a', 'ctrl+w')."""
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", key],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return _format_result(
        {"ok": True, "action": "press_key", "key": key},
        screenshot_after=screenshot_after,
        settle_ms=150,
    )


@mcp.tool()
def run_batch(
    steps: list[dict[str, Any]],
    coordinate_space: Literal["auto", "screenshot", "desktop"] = "auto",
    speed_factor: float = 2.6,
    screenshot_after: bool = True,
    detail: Literal["standard", "high"] = "standard",
) -> list[ImageContent | TextContent]:
    """
    Execute an ordered sequence of UI steps in ONE single turn to avoid slow per-step LLM round-trips.

    Each item in `steps` is an object with `"action"` set to one of:
    - `"activate_window"`: {"action": "activate_window", "window_id"?, "title"?, "wm_class"?}
    - `"open_chrome_tabs"`: {"action": "open_chrome_tabs", "urls": [...], "wait_ms": 1200}
    - `"switch_tab"`: {"action": "switch_tab", "tab_index"?: 1..9, "direction"?: "next"|"prev"}
    - `"move_mouse"`: {"action": "move_mouse", "x": int, "y": int}
    - `"click"`: {"action": "click", "x": int, "y": int, "button"?: "left", "clicks"?: 1}
    - `"scroll"`: {"action": "scroll", "direction"?: "down"|"up", "notches"?: 5, "x"?: int, "y"?: int}
    - `"type_text"`: {"action": "type_text", "text": str, "clear_first"?: bool, "press_enter"?: bool}
    - `"add_hashtags"`: {"action": "add_hashtags", "tags": ["tag1", "tag2"], "confirm_key"?: "Return", "wait_ms"?: 420}
    - `"press_key"`: {"action": "press_key", "key": str}
    - `"select_file_dialog"`: {"action": "select_file_dialog", "file_path": "/abs/path/video.mp4", "wait_for_dialog_ms"?: 2500}
    - `"wait"`: {"action": "wait", "ms": 500}  (clamped 10..15000 ms)

    Stops immediately on the first failing step or physical top-left (0,0) fail-safe.
    """
    results: list[dict[str, Any]] = []
    t_batch = time.perf_counter()

    for idx, step in enumerate(steps):
        act = str(step.get("action", "")).strip()
        step_space = step.get("coordinate_space", coordinate_space)
        step_speed = float(step.get("speed_factor", speed_factor))

        try:
            if act == "activate_window":
                r = _activate_window_impl(
                    window_id=step.get("window_id"),
                    title=step.get("title"),
                    wm_class=step.get("wm_class"),
                )
            elif act == "open_chrome_tabs":
                r = _open_chrome_tabs_impl(
                    urls=step.get("urls", []),
                    activate=bool(step.get("activate", True)),
                    wait_ms=int(step.get("wait_ms", 1000)),
                )
            elif act in ("switch_tab", "switch_chrome_tab"):
                r = _switch_chrome_tab_impl(
                    tab_index=step.get("tab_index"),
                    direction=step.get("direction", "next"),
                )
            elif act == "move_mouse":
                tx, ty = _resolve_xy(step["x"], step["y"], step_space)
                g = _xlib_glide(tx, ty, speed_factor=step_speed)
                r = {"ok": True, "action": "move_mouse", **g}
            elif act == "click":
                tx, ty = _resolve_xy(step["x"], step["y"], step_space)
                g = _xlib_glide(
                    tx,
                    ty,
                    speed_factor=step_speed,
                    straight=bool(step.get("straight", False)),
                )
                time.sleep(random.uniform(0.035, 0.080))
                _xlib_button_click(
                    button=str(step.get("button", "left")),
                    clicks=int(step.get("clicks", 1)),
                )
                r = {"ok": True, "action": "click", "clicked_at": g["to"], "duration_ms": g["duration_ms"]}
            elif act == "scroll":
                notches = max(1, min(40, int(step.get("notches", 5))))
                if step.get("x") is not None and step.get("y") is not None:
                    tx, ty = _resolve_xy(step["x"], step["y"], step_space)
                    _xlib_glide(tx, ty, speed_factor=step_speed)
                    time.sleep(0.03)
                dpy = _get_display()
                btn = {"up": 4, "down": 5, "left": 6, "right": 7}[str(step.get("direction", "down"))]
                for i in range(notches):
                    xtest.fake_input(dpy, X.ButtonPress, btn)
                    xtest.fake_input(dpy, X.ButtonRelease, btn)
                    dpy.sync()
                    if i < notches - 1:
                        time.sleep(random.uniform(0.018, 0.042))
                r = {"ok": True, "action": "scroll", "notches": notches}
            elif act == "type_text":
                r = _type_text_impl(
                    text=str(step.get("text", "")),
                    method=step.get("method", "paste"),
                    clear_first=bool(step.get("clear_first", False)),
                    press_enter=bool(step.get("press_enter", False)),
                )
            elif act in ("add_hashtags", "type_tag"):
                tags = step.get("tags") or ([step["tag"]] if "tag" in step else [])
                r = _add_hashtags_impl(
                    tags=tags,
                    confirm_key=step.get("confirm_key", "Return"),
                    wait_ms=int(step.get("wait_ms", 420)),
                )
            elif act == "press_key":
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", str(step["key"])],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                r = {"ok": True, "action": "press_key", "key": step["key"]}
            elif act == "select_file_dialog":
                r = _select_file_dialog_impl(
                    file_path=str(step["file_path"]),
                    wait_for_dialog_ms=int(step.get("wait_for_dialog_ms", 2500)),
                )
            elif act == "wait":
                ms = max(10, min(15000, int(step.get("ms", 500))))
                time.sleep(ms / 1000.0)
                r = {"ok": True, "action": "wait", "ms": ms}
            else:
                r = {"ok": False, "error": f"Unknown batch action: {act}"}
        except Exception as exc:
            r = {"ok": False, "action": act, "error": str(exc)}

        r["step_index"] = idx
        results.append(r)
        if not r.get("ok", True):
            return _format_result(
                {
                    "ok": False,
                    "completed_steps": idx,
                    "total_steps": len(steps),
                    "total_duration_ms": round((time.perf_counter() - t_batch) * 1000),
                    "results": results,
                },
                screenshot_after=screenshot_after,
                settle_ms=180,
                detail=detail,
            )
        time.sleep(0.06)

    return _format_result(
        {
            "ok": True,
            "completed_steps": len(steps),
            "total_steps": len(steps),
            "total_duration_ms": round((time.perf_counter() - t_batch) * 1000),
            "results": results,
        },
        screenshot_after=screenshot_after,
        settle_ms=180,
        detail=detail,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
