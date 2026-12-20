"""MCP Server definition and tool registrations with full telemetry & Gemini Decision 2 closed-loop."""

from __future__ import annotations

import atexit
import json
import os
import random
import shutil
import threading
import time
from contextlib import nullcontext
from typing import Any, Callable, Literal, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent, TextContent

from . import __version__
from .backends import current_platform, find_chrome_binary, get_native_backend
from .batch import execute_batch_steps
from .concurrency import (
    display_lock,
    get_display_idle_seconds,
    get_other_claimed_windows,
    get_pinned_window,
    touch_display_activity,
    try_nonblocking_display_lock,
)
from .config import SETTINGS, resolve_gemini_api_key
from .desktop_ops import (
    activate_window_impl,
    add_hashtags_impl,
    cleanup_session_ephemeral_windows,
    ensure_chrome_memory_saver_configured,
    ensure_pinned_window_focused,
    hibernate_idle_virtual_chrome,
    list_windows_data,
    open_chrome_tabs_impl,
    press_key_impl,
    reap_stale_ephemeral_chrome_windows,
    select_file_dialog_impl,
    switch_chrome_tab_impl,
    type_text_impl,
)
from .human_kinematics import aim_settle_delay_s, jitter_target_point
from .decision_client import DECISION_CLIENT, capture_native_pil
from .logger import TELEMETRY, read_action_records, summarize_action_records
from .playbooks import CREATOR_PLATFORMS_MD, UNIVERSAL_RULE_MD
from .screen_dom import extract_screen_dom, format_screen_map_payload, prewarm_screen_dom
from .smart_flow import actuate_screen_element, execute_autonomous_goal_loop, execute_smart_flow
from .x11_driver import (
    CoordinateSpace,
    ScreenshotDetail,
    capture_raw_jpeg_bytes,
    capture_screen,
    ensure_virtual_viewer_open,
    format_result,
    get_active_display,
    is_pip_monitor_running,
    is_virtual_display,
    pointer_pos,
    prewarm_controller,
    resolve_xy,
    screen_size,
    switch_display_impl,
    xlib_button_click,
    xlib_drag,
    xlib_glide,
    xlib_scroll,
)

T = TypeVar("T")

SERVER_INSTRUCTIONS = (
    f"Cross-platform (Linux / Windows / macOS) zero-CDP desktop automation powered by Local ONNX Screen DOM + Gemini Decision 2 + Native Human Kinematics (v{__version__}). "
    "0) FIRST-RUN ONBOARDING & MISSING API KEY AUTO-GUIDANCE: If `GEMINI_API_KEY` is missing (`DecisionConfigError` or `api_key_configured: false` in `get_diagnostics`), "
    "proactively guide the user in plain language to create a key at https://aistudio.google.com/apikey and offer to write `GEMINI_API_KEY=<key>` into `.env` "
    "(hot-reloaded dynamically with ZERO MCP restart needed; pure-local `get_screen_map` + `click_element` still works offline!). On macOS, if `macos_permissions` reports false, "
    "guide the user to grant Accessibility & Screen Recording in System Settings -> Privacy & Security. "
    "SPEED BEST PRACTICES (CRITICAL — AVOID 35s/STEP LLM ROUND-TRIPS): "
    "1) ONE-CALL MULTI-STEP SEMANTIC PLAYBOOKS (`run_smart_flow`, ~0.6s/step, ZERO IMAGE UPLOAD IN L1): "
    "Instead of playing single-step `get_screen_map -> think -> click_element` ping-pong across 10 LLM turns, "
    "batch 6-12 semantic steps (`locate_and_click`, `locate_and_fill`, `locate_and_hover`, `wait_until_text`, "
    "`scroll_to_text`) into ONE `run_smart_flow(screenshot_after=False)` call! `locate_and_click`/`locate_and_fill` "
    "automatically run local ONNX RapidOCR + L1 pure-text `gemini-decision-2` (~100ms, ZERO image bytes uploaded!), "
    "auto-escalate unlabeled icons/blank inputs to L2 15x15 two-pass visual grid grounding, and auto-heal transient "
    "loading spinners or popup overlays locally without bouncing back to the main LLM! "
    "2) HYBRID AUTONOMOUS NAVIGATION (`jev_autopilot`): For unfamiliar multi-step navigation or data export, call "
    "`jev_autopilot(goal=..., screenshot_after=False)`. Hybrid RapidOCR + `gemini-decision-2` (L1 pure-text DOM choice "
    "+ L2 15x15 grid fallback) autonomously clicks menus/sub-tabs/export buttons locally, auto-confirms OS GTK `保存(S)` "
    "dialogs (returning `downloaded_files` in `~/下载`), and returns the final `screen_map_rows` text table! "
    "3) INTERACTIVE PURE-TEXT SCREEN DOM (`get_screen_map` + `click_element`, ~0.5s, ZERO IMAGE TOKENS): "
    "Whenever reading creator analytics tables directly, call `get_screen_map()` instead of `screenshot()`. "
    "4) PARALLEL TABS, SINGLE-WINDOW REUSE & 1-SECOND FILE PICKER: Use `open_chrome_tabs` (pass `profile='<name or directory>'` "
    "such as `profile='A学长'` or `profile='Default'` to reuse that Chrome profile's single window without opening extra windows; "
    "NEVER pass `new_window=True` unless explicitly requested — stale >10min windows automatically rotate out old tabs, or pass `replace_tabs=True`) "
    "and ALWAYS use `select_file_dialog` (`Ctrl+L` path paste) instead of browsing GTK folders visually. "
    "5) COORDINATE SCALING & SAFETY: `screenshot` defaults to 1280x800 (`detail='standard'`) with auto-scaling; "
    "`get_screen_map` and `jev_inspect` return native desktop pixels (`coordinate_space='desktop'`). "
    "6) ISOLATED BACKGROUND DESKTOP (`:99`) vs MAIN DESKTOP (`:1`): When `JCU_DISPLAY=:99` is active, all pointer, "
    "focus, clipboard, and Chrome operations run on the isolated background TigerVNC desktop without touching the "
    "user's physical mouse; call `switch_display('host')` ONLY when the user explicitly asks to operate an already-open "
    "window on their main desktop (`:1`), and `switch_display('virtual')` to return to `:99`. "
    "NEVER attempt to solve, drag, or bypass CAPTCHAs/sliders; halt and ask the user. Stop before final "
    "'Publish' / 'Pay' / irreversible delete buttons unless explicitly requested."
)

mcp = MCPServer(
    name="jist-computer-use",
    version=__version__,
    description="JistComputerUse (JCU) — Stealth human-trajectory Linux X11 Computer Use MCP server with Gemini Decision 2",
    instructions=SERVER_INSTRUCTIONS,
)


def collect_environment_diagnostics(log_tail_limit: int = 200) -> dict[str, Any]:
    """Check OS display/backend, desktop binaries, permissions, Gemini Decision 2 config, and telemetry."""
    plat = current_platform()
    binaries: dict[str, str | None] = {}
    if plat == "linux":
        for cmd in ("xdotool", "wmctrl", "xclip", "xprop", "Xtigervnc", "openbox", "xtigervncviewer"):
            binaries[cmd] = shutil.which(cmd) or (
                os.path.expanduser(f"~/.local/bin/{cmd}")
                if os.path.exists(os.path.expanduser(f"~/.local/bin/{cmd}"))
                else None
            )
    elif plat == "macos":
        for cmd in ("osascript", "pbcopy", "pbpaste", "open"):
            binaries[cmd] = shutil.which(cmd)
    elif plat == "windows":
        for cmd in ("powershell", "mstsc", "qwinsta", "cmdkey"):
            binaries[cmd] = shutil.which(cmd)

    chrome_bin = find_chrome_binary(plat)
    binaries["google-chrome"] = (
        chrome_bin if (os.path.exists(chrome_bin) or shutil.which(chrome_bin)) else None
    )

    active_dpy = get_active_display()
    x11_info: dict[str, Any] = {
        "platform": plat,
        "display": active_dpy,
        "mode": "virtual_background" if is_virtual_display(active_dpy) else "host_physical",
        "configured_default_display": SETTINGS.default_display or None,
        "host_display": SETTINGS.host_display,
        "auto_start_virtual_display": SETTINGS.auto_start_virtual_display,
        "auto_open_viewer": SETTINGS.auto_open_viewer,
        "pip_monitor_running": is_pip_monitor_running(active_dpy),
        "virtual_chrome_user_data_dir": str(SETTINGS.virtual_chrome_user_data_dir),
        "pinned_window_id": get_pinned_window(active_dpy),
        "other_session_window_claims": get_other_claimed_windows(active_dpy),
        "display_idle_seconds": get_display_idle_seconds(active_dpy),
        "window_policy": {
            "single_window_per_profile": SETTINGS.single_window_per_profile,
            "claim_ttl_sec": SETTINGS.window_claim_ttl_sec,
            "stale_window_rotate_sec": SETTINGS.stale_window_rotate_sec,
            "chrome_idle_hibernate_sec": SETTINGS.chrome_idle_hibernate_sec,
        },
    }
    if plat == "macos":
        try:
            x11_info["macos_permissions"] = get_native_backend().check_permissions()
        except Exception:
            pass
    try:
        sw, sh = screen_size()
        cx, cy = pointer_pos()
        x11_info.update(
            {
                "connected": True,
                "desktop_width": sw,
                "desktop_height": sh,
                "cursor": {"x": cx, "y": cy},
            }
        )
    except Exception as exc:
        x11_info.update({"connected": False, "error": str(exc)})

    api_key = resolve_gemini_api_key()
    decision_info = {
        "provider": "google_gemini_decisions",
        "api_key_configured": bool(api_key),
        "api_key_preview": f"{api_key[:6]}...{api_key[-4:]}" if len(api_key) >= 12 else ("set" if api_key else "unset"),
        "base_url": SETTINGS.gemini_base_url,
        "model": SETTINGS.gemini_decision_model,
        "l1_min_confidence": SETTINGS.decision_l1_min_confidence,
        "l2_grid_size": f"{SETTINGS.decision_grid_size}x{SETTINGS.decision_grid_size}",
        "env_file": str(SETTINGS.project_root / ".env"),
        "site_memory_path": str(SETTINGS.site_memory_path),
    }

    records = read_action_records(SETTINGS.action_log_path, limit=log_tail_limit)
    return {
        "version": __version__,
        "platform": plat,
        "session_id": TELEMETRY.session_id,
        "x11": x11_info,
        "gemini_decision": decision_info,
        "jev": decision_info,
        "binaries": binaries,
        "logs": {
            "log_dir": str(SETTINGS.log_dir),
            "server_log": str(SETTINGS.server_log_path),
            "action_log": str(SETTINGS.action_log_path),
            "error_shots_dir": str(SETTINGS.error_shots_dir),
            "current_session_summary": summarize_action_records(
                records, session_id=TELEMETRY.session_id
            ),
            "recent_overall_summary": summarize_action_records(records, session_id=None),
        },
    }


def _invoke_with_telemetry(
    tool_name: str,
    params: dict[str, Any],
    fn: Callable[[int], tuple[T, dict[str, Any]]],
    capture_error_shot: bool = True,
    *,
    use_display_lock: bool = True,
    restore_pinned_window: bool = True,
) -> T:
    call_seq, idle_gap_ms = TELEMETRY.next_call_context()
    t0 = time.perf_counter()
    lock_ctx = display_lock(get_active_display()) if use_display_lock else nullcontext(0)
    try:
        with lock_ctx as lock_wait_ms:
            active_dpy = get_active_display()
            if use_display_lock:
                touch_display_activity(active_dpy)
                ensure_virtual_viewer_open()
                if restore_pinned_window:
                    try:
                        ensure_pinned_window_focused()
                    except Exception as focus_exc:
                        TELEMETRY.debug("Pinned window focus restore skipped: %s", focus_exc)
            ret_val, summary = fn(call_seq)
            if use_display_lock:
                touch_display_activity(get_active_display())
            if lock_wait_ms:
                summary = dict(summary)
                summary["lock_wait_ms"] = lock_wait_ms
            dur_ms = round((time.perf_counter() - t0) * 1000)
            ok = bool(summary.get("ok", True))
            err_msg = summary.get("error")
            err_shot: str | None = None
            if not ok and capture_error_shot:
                err_shot = TELEMETRY.save_error_snapshot(capture_raw_jpeg_bytes, label=tool_name)
        TELEMETRY.record_event(
            event="tool_call",
            tool=tool_name,
            ok=ok,
            duration_ms=dur_ms,
            params=params,
            result=summary,
            error=err_msg,
            call_seq=call_seq,
            idle_gap_ms=idle_gap_ms,
            error_screenshot=err_shot,
        )
        return ret_val
    except Exception as exc:
        dur_ms = round((time.perf_counter() - t0) * 1000)
        err_shot = (
            TELEMETRY.save_error_snapshot(capture_raw_jpeg_bytes, label=tool_name)
            if capture_error_shot
            else None
        )
        TELEMETRY.record_event(
            event="tool_call",
            tool=tool_name,
            ok=False,
            duration_ms=dur_ms,
            params=params,
            result={},
            error=str(exc),
            call_seq=call_seq,
            idle_gap_ms=idle_gap_ms,
            error_screenshot=err_shot,
        )
        TELEMETRY.error("Unhandled exception in tool %s: %s", tool_name, exc, exc_info=True)
        raise
    finally:
        TELEMETRY.mark_call_finished()


@mcp.tool()
def screenshot(
    detail: ScreenshotDetail = "standard",
    quality: int | None = None,
) -> list[ImageContent | TextContent]:
    """Capture the X11 desktop screen. 'standard' (1280x800) is fast & low-token; 'high' is native 2560x1600."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        img_content, meta = capture_screen(detail=detail, quality=quality)
        out: list[ImageContent | TextContent] = [
            img_content,
            TextContent(type="text", text=json.dumps(meta, ensure_ascii=False)),
        ]
        return out, {
            "ok": True,
            "image_size": f"{meta['image_width']}x{meta['image_height']}",
            "scale": meta["scale"],
            "bytes": meta["bytes"],
        }

    return _invoke_with_telemetry(
        "screenshot",
        {"detail": detail, "quality": quality},
        _run,
        capture_error_shot=False,
    )


@mcp.tool()
def get_cursor_position() -> str:
    """Return live X11 cursor position and desktop dimensions."""

    def _run(_seq: int) -> tuple[str, dict[str, Any]]:
        sw, sh = screen_size()
        cx, cy = pointer_pos()
        data = {"ok": True, "x": cx, "y": cy, "desktop_width": sw, "desktop_height": sh}
        return json.dumps(data, ensure_ascii=False), data

    return _invoke_with_telemetry(
        "get_cursor_position",
        {},
        _run,
        capture_error_shot=False,
        restore_pinned_window=False,
    )


@mcp.tool()
def list_windows() -> str:
    """List open X11 desktop windows (window_id, pid, wm_class, title, bounds, focused)."""

    def _run(_seq: int) -> tuple[str, dict[str, Any]]:
        data = list_windows_data()
        return json.dumps(data, ensure_ascii=False), {
            "ok": True,
            "active_window_id": data["active_window_id"],
            "window_count": len(data["windows"]),
        }

    return _invoke_with_telemetry(
        "list_windows",
        {},
        _run,
        capture_error_shot=False,
        restore_pinned_window=False,
    )


@mcp.tool()
def activate_window(
    window_id: int | None = None,
    title: str | None = None,
    wm_class: str | None = None,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Bring a target X11 window to the front by window_id, title substring, or wm_class."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = activate_window_impl(window_id=window_id, title=title, wm_class=wm_class)
        return format_result(res, screenshot_after=screenshot_after, settle_ms=160), res

    return _invoke_with_telemetry(
        "activate_window",
        {
            "window_id": window_id,
            "title": title,
            "wm_class": wm_class,
            "screenshot_after": screenshot_after,
        },
        _run,
        restore_pinned_window=False,
    )


@mcp.tool()
def open_chrome_tabs(
    urls: list[str],
    activate: bool = True,
    wait_ms: int = 1200,
    window_id: int | None = None,
    window_title: str | None = None,
    new_window: bool | None = None,
    profile: str | None = None,
    replace_tabs: bool | None = None,
    screenshot_after: bool = True,
) -> list[ImageContent | TextContent]:
    """Open URLs in Chrome, enforcing 1 window per `profile` (e.g. `'A学长'`, `'Default'`, `'1'`, `'2'`). On `:99` isolated desktop, automatically replaces previous accumulated tabs with ONLY `urls` by default (`replace_tabs=False` to append without closing existing tabs; avoid `new_window=True`)."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = open_chrome_tabs_impl(
            urls=urls,
            activate=activate,
            wait_ms=wait_ms,
            window_id=window_id,
            window_title=window_title,
            new_window=new_window,
            profile=profile,
            replace_tabs=replace_tabs,
        )
        return format_result(res, screenshot_after=screenshot_after, settle_ms=150), res

    return _invoke_with_telemetry(
        "open_chrome_tabs",
        {
            "urls": urls,
            "activate": activate,
            "wait_ms": wait_ms,
            "window_id": window_id,
            "window_title": window_title,
            "new_window": new_window,
            "profile": profile,
            "replace_tabs": replace_tabs,
            "screenshot_after": screenshot_after,
        },
        _run,
        restore_pinned_window=False,
    )


@mcp.tool()
def switch_chrome_tab(
    tab_index: int | None = None,
    direction: Literal["next", "prev"] | None = "next",
    screenshot_after: bool = True,
) -> list[ImageContent | TextContent]:
    """Switch Chrome tabs quickly: tab_index (1-8, or 9 for last tab) or direction ('next'/'prev')."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = switch_chrome_tab_impl(tab_index=tab_index, direction=direction)
        return format_result(res, screenshot_after=screenshot_after, settle_ms=160), res

    return _invoke_with_telemetry(
        "switch_chrome_tab",
        {"tab_index": tab_index, "direction": direction, "screenshot_after": screenshot_after},
        _run,
    )


@mcp.tool()
def select_file_dialog(
    file_path: str,
    wait_for_dialog_ms: int = 2500,
    screenshot_after: bool = True,
) -> list[ImageContent | TextContent]:
    """Instantly select a local file (e.g. .mp4 video or cover image) in an open Linux GTK/Chrome file dialog via Ctrl+L."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = select_file_dialog_impl(file_path=file_path, wait_for_dialog_ms=wait_for_dialog_ms)
        return format_result(res, screenshot_after=screenshot_after, settle_ms=250), res

    return _invoke_with_telemetry(
        "select_file_dialog",
        {
            "file_path": file_path,
            "wait_for_dialog_ms": wait_for_dialog_ms,
            "screenshot_after": screenshot_after,
        },
        _run,
    )


@mcp.tool()
def move_mouse(
    x: int,
    y: int,
    speed_factor: float = 1.9,
    jitter_amplitude: float = 0.3,
    straight: bool = False,
    coordinate_space: CoordinateSpace = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Move cursor smoothly along a biomechanical human trajectory to (x, y)."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        tx, ty = resolve_xy(x, y, coordinate_space)
        glide = xlib_glide(
            tx,
            ty,
            speed_factor=speed_factor,
            jitter_amplitude=jitter_amplitude,
            straight=straight,
        )
        payload = {"ok": True, "action": "move_mouse", "requested": {"x": tx, "y": ty}, **glide}
        return format_result(payload, screenshot_after=screenshot_after, settle_ms=100), payload

    return _invoke_with_telemetry(
        "move_mouse",
        {
            "x": x,
            "y": y,
            "speed_factor": speed_factor,
            "coordinate_space": coordinate_space,
            "screenshot_after": screenshot_after,
        },
        _run,
    )


@mcp.tool()
def click(
    x: int,
    y: int,
    button: Literal["left", "right", "middle"] = "left",
    clicks: int = 1,
    speed_factor: float = 1.9,
    jitter_amplitude: float = 0.3,
    straight: bool = False,
    coordinate_space: CoordinateSpace = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Glide smoothly along a human kinematics trajectory to (x, y) and click with realistic finger press timing."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        tx, ty = resolve_xy(x, y, coordinate_space)
        sw, sh = screen_size()
        tx, ty = jitter_target_point(tx, ty, sw, sh)
        t0 = time.perf_counter()
        glide = xlib_glide(
            tx,
            ty,
            speed_factor=speed_factor,
            jitter_amplitude=jitter_amplitude,
            straight=straight,
        )
        time.sleep(aim_settle_delay_s())
        xlib_button_click(button=button, clicks=clicks)
        payload = {
            "ok": True,
            "action": "click",
            "button": button,
            "clicks": clicks,
            "from": glide["from"],
            "clicked_at": glide["to"],
            "duration_ms": round((time.perf_counter() - t0) * 1000),
        }
        return format_result(payload, screenshot_after=screenshot_after, settle_ms=180), payload

    return _invoke_with_telemetry(
        "click",
        {
            "x": x,
            "y": y,
            "button": button,
            "clicks": clicks,
            "speed_factor": speed_factor,
            "coordinate_space": coordinate_space,
            "screenshot_after": screenshot_after,
        },
        _run,
    )


@mcp.tool()
def drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    speed_factor: float = 2.2,
    jitter_amplitude: float = 0.3,
    coordinate_space: CoordinateSpace = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Glide to (start_x, start_y) and drag smoothly to (end_x, end_y). Never use for CAPTCHA sliders."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        sx, sy = resolve_xy(start_x, start_y, coordinate_space)
        ex, ey = resolve_xy(end_x, end_y, coordinate_space)
        payload = xlib_drag(
            sx,
            sy,
            ex,
            ey,
            speed_factor=speed_factor,
            jitter_amplitude=jitter_amplitude,
        )
        return format_result(payload, screenshot_after=screenshot_after, settle_ms=180), payload

    return _invoke_with_telemetry(
        "drag",
        {
            "start_x": start_x,
            "start_y": start_y,
            "end_x": end_x,
            "end_y": end_y,
            "speed_factor": speed_factor,
            "coordinate_space": coordinate_space,
        },
        _run,
    )


@mcp.tool()
def scroll(
    direction: Literal["down", "up", "left", "right"] = "down",
    notches: int = 5,
    x: int | None = None,
    y: int | None = None,
    speed_factor: float = 2.8,
    coordinate_space: CoordinateSpace = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Optionally move smoothly to (x, y), then scroll mouse wheel notches with natural cadence."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        target_xy = resolve_xy(x, y, coordinate_space) if (x is not None and y is not None) else None
        payload = xlib_scroll(
            direction=direction,
            notches=notches,
            target_xy=target_xy,
            speed_factor=speed_factor,
        )
        return format_result(payload, screenshot_after=screenshot_after, settle_ms=160), payload

    return _invoke_with_telemetry(
        "scroll",
        {
            "direction": direction,
            "notches": notches,
            "x": x,
            "y": y,
            "coordinate_space": coordinate_space,
        },
        _run,
    )


@mcp.tool()
def type_text(
    text: str,
    method: Literal["paste", "keys", "auto"] = "auto",
    clear_first: bool = False,
    press_enter: bool = False,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Input text into the focused field (`auto` types short <=28-char ASCII/numbers with human burst cadence and pastes CJK/long text). Set clear_first=true to replace existing text."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = type_text_impl(
            text=text,
            method=method,
            clear_first=clear_first,
            press_enter=press_enter,
        )
        return format_result(res, screenshot_after=screenshot_after, settle_ms=160), res

    return _invoke_with_telemetry(
        "type_text",
        {
            "text": text,
            "method": method,
            "clear_first": clear_first,
            "press_enter": press_enter,
        },
        _run,
    )


@mcp.tool()
def add_hashtags(
    tags: list[str],
    confirm_key: Literal["Return", "space", "Tab", "auto"] = "auto",
    wait_ms: int = 420,
    site: str | None = None,
    prefix_hash: bool = True,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Paste multiple #hashtags (or Bilibili tag pills when `prefix_hash=False`) with strict single-space separation (`site='channels'` / `confirm_key='space'` confirms each tag with 1 space and zero newlines)."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = add_hashtags_impl(
            tags=tags,
            confirm_key=confirm_key,
            wait_ms=wait_ms,
            site=site,
            prefix_hash=prefix_hash,
        )
        return format_result(res, screenshot_after=screenshot_after, settle_ms=160), res

    return _invoke_with_telemetry(
        "add_hashtags",
        {
            "tags": tags,
            "confirm_key": confirm_key,
            "wait_ms": wait_ms,
            "site": site,
            "prefix_hash": prefix_hash,
        },
        _run,
    )


@mcp.tool()
def press_key(
    key: str,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Send a keyboard key or shortcut chord via xdotool (e.g. 'Return', 'Escape', 'Tab', 'ctrl+a', 'ctrl+w')."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = press_key_impl(key)
        return format_result(res, screenshot_after=screenshot_after, settle_ms=150), res

    return _invoke_with_telemetry("press_key", {"key": key}, _run)


@mcp.tool()
def run_batch(
    steps: list[dict[str, Any]],
    coordinate_space: CoordinateSpace = "auto",
    speed_factor: float = 1.9,
    screenshot_after: bool = True,
    detail: ScreenshotDetail = "standard",
) -> list[ImageContent | TextContent]:
    """
    Execute an ordered sequence of coordinate, `[#ID]` Screen DOM, or keyboard UI steps in ONE turn.

    Actions: "activate_window", "open_chrome_tabs", "switch_tab", "close_tab", "close_window",
    "click_element", "fill_element", "move_mouse", "click", "drag", "scroll", "type_text",
    "add_hashtags", "press_key", "select_file_dialog", "wait".
    """

    def _run(call_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        payload = execute_batch_steps(
            steps=steps,
            coordinate_space=coordinate_space,
            speed_factor=speed_factor,
            call_seq=call_seq,
        )
        out = format_result(
            payload,
            screenshot_after=screenshot_after,
            settle_ms=180,
            detail=detail,
        )
        summary = {
            "ok": payload["ok"],
            "completed_steps": payload["completed_steps"],
            "total_steps": payload["total_steps"],
            "total_duration_ms": payload["total_duration_ms"],
            "error": payload.get("error"),
        }
        return out, summary

    return _invoke_with_telemetry(
        "run_batch",
        {
            "step_count": len(steps),
            "actions": [s.get("action") for s in steps],
            "coordinate_space": coordinate_space,
            "speed_factor": speed_factor,
        },
        _run,
        capture_error_shot=False,
    )


@mcp.tool()
def get_screen_map(
    detail: ScreenshotDetail = "standard",
    query_filter: str | None = None,
    extra_icon_targets: list[str] | None = None,
    include_boxes: bool = False,
) -> str:
    """
    Convert the live X11 screen into a compact, structured text map with `[#ID]` coordinates (~0.5s, ZERO image token cost!).

    Instead of returning a heavy screenshot that takes 40-85s for the main LLM to squint at,
    extracts all visible buttons, menus, tabs, and data-table rows locally via ONNX RapidOCR
    (plus optional JEV `box` localization for unlabeled graphical `extra_icon_targets`),
    assigns `#1..#N` IDs sorted in row-aligned reading order, and caches them for `click_element(id)`.
    """

    def _run(_seq: int) -> tuple[str, dict[str, Any]]:
        frame = capture_native_pil()
        extra_icons: list[dict[str, Any]] = []
        jev_ms = 0
        if extra_icon_targets:
            t_specs = [
                {"id": f"icon_{i}", "description": desc}
                for i, desc in enumerate(extra_icon_targets)
            ]
            insp = DECISION_CLIENT.inspect_desktop_frame(frame, targets=t_specs)
            jev_ms = int(insp.get("jev_latency_ms", 0))
            for t_val in (insp.get("targets") or {}).values():
                if t_val.get("visible"):
                    extra_icons.append(
                        {
                            "text": t_val["description"],
                            "confidence": t_val["confidence"],
                            "box": t_val["pixel_box"],
                        }
                    )

        snap = extract_screen_dom(
            frame,
            detail=detail,
            extra_icon_elements=extra_icons,
            update_cache=True,
        )
        payload = format_screen_map_payload(
            snap,
            query_filter=query_filter,
            include_boxes=include_boxes,
        )
        if jev_ms:
            payload["jev_icon_latency_ms"] = jev_ms
        return json.dumps(payload, ensure_ascii=False), {
            "ok": True,
            "element_count": payload["element_count"],
            "matched_count": payload["matched_count"],
            "ocr_latency_ms": snap.ocr_ms,
            "jev_icon_latency_ms": jev_ms,
        }

    return _invoke_with_telemetry(
        "get_screen_map",
        {
            "detail": detail,
            "query_filter": query_filter,
            "extra_icon_targets": extra_icon_targets,
        },
        _run,
        capture_error_shot=False,
    )


@mcp.tool()
def click_element(
    element_id: int,
    button: Literal["left", "right", "middle"] = "left",
    clicks: int = 1,
    speed_factor: float = 1.9,
    offset_x: int = 0,
    offset_y: int = 0,
    hover_ms: int = 0,
    then_type_text: str | None = None,
    clear_first: bool = True,
    press_enter: bool = False,
    hashtags: list[str] | None = None,
    confirm_key: Literal["Return", "space", "Tab", "auto"] | None = None,
    site: str | None = None,
    then_select_file: str | None = None,
    refresh_map_after: bool = True,
    screenshot_after: bool = False,
    allow_final_submit: bool = False,
) -> list[ImageContent | TextContent]:
    """
    Click (and optionally hover/fill/upload/save) `[#element_id]` from `get_screen_map` via 2D Gaussian human kinematics!

    - Zero pixel-guessing errors: lands inside `#element_id`'s exact native bounding box.
    - Use `offset_y` / `offset_x` when clicking an icon/thumbnail/switch adjacent to its text caption.
    - Pass `site="channels"` (or `confirm_key="space"`) when filling WeChat Channels `#hashtags` so tags are confirmed with strictly 1 space and zero newlines.
    - When `refresh_map_after=True` and `screenshot_after=False` (default), returns the updated
      structured text Screen Map in ~0.5s so the LLM can keep acting in pure text without 60s image waits!
    """

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = actuate_screen_element(
            element_id,
            button=button,
            clicks=clicks,
            speed_factor=speed_factor,
            offset_x=offset_x,
            offset_y=offset_y,
            hover_ms=hover_ms,
            then_type_text=then_type_text,
            clear_first=clear_first,
            press_enter=press_enter,
            hashtags=hashtags,
            confirm_key=confirm_key,
            site=site,
            then_select_file=then_select_file,
            allow_final_submit=allow_final_submit,
        )
        if res.get("ok") and refresh_map_after:
            time.sleep(0.45)
            new_snap = extract_screen_dom()
            res["updated_screen_map"] = format_screen_map_payload(new_snap, include_hint=False)
        return format_result(res, screenshot_after=screenshot_after, settle_ms=150), res

    return _invoke_with_telemetry(
        "click_element",
        {
            "element_id": element_id,
            "button": button,
            "clicks": clicks,
            "offset_x": offset_x,
            "offset_y": offset_y,
            "hover_ms": hover_ms,
            "site": site,
            "has_text": then_type_text is not None,
            "refresh_map_after": refresh_map_after,
            "screenshot_after": screenshot_after,
        },
        _run,
    )


@mcp.tool()
def jev_inspect(
    targets: list[dict[str, str]] | None = None,
    checks: dict[str, str] | None = None,
    choices: dict[str, dict[str, Any]] | None = None,
    refine_low_confidence: bool = True,
) -> str:
    """
    Fast System-One visual localization & screen state check via TypeSafe JEV (`jev-1.14.0`).

    Captures the X11 desktop in RAM (zero browser CDP!) and evaluates ALL targets & questions
    in parallel in ~200-500ms without returning a large image to the main LLM.

    - `targets`: e.g. `[{"id": "upload_btn", "description": "上传视频按钮"}, {"id": "title", "description": "标题输入框"}]`.
      Returns native desktop `center: {"x": ..., "y": ...}` (`coordinate_space="desktop"`), `visible_prob`, and `confidence`.
    - `checks`: Yes/No questions `{check_id: "question"}` -> returns probability `0.0..1.0`.
    - `choices`: `{choice_id: {"instructions": "...", "criteria": {"opt_a": "desc", "opt_b": "desc"}}}`.
    """

    def _run(_seq: int) -> tuple[str, dict[str, Any]]:
        frame = capture_native_pil()
        res = DECISION_CLIENT.inspect_desktop_frame(
            frame,
            targets=targets,
            checks=checks,
            choices=choices,
            refine_low_confidence=refine_low_confidence,
        )
        return json.dumps(res, ensure_ascii=False), {
            "ok": True,
            "jev_latency_ms": res["jev_latency_ms"],
            "l1_text_calls": res.get("l1_text_calls", 0),
            "l2_vision_calls": res.get("l2_vision_calls", 0),
            "target_count": len(res["targets"]),
            "safety_blocked": res["safety"]["blocked"],
        }

    return _invoke_with_telemetry(
        "jev_inspect",
        {
            "targets": targets,
            "checks": list((checks or {}).keys()),
            "choices": list((choices or {}).keys()),
        },
        _run,
        capture_error_shot=False,
    )


@mcp.tool()
def run_smart_flow(
    steps: list[dict[str, Any]],
    site: str | None = None,
    speed_factor: float = 1.9,
    screenshot_after: bool = True,
    detail: ScreenshotDetail = "standard",
    allow_final_submit: bool = False,
) -> list[ImageContent | TextContent]:
    """
    Execute an entire multi-step semantic UI workflow locally in ONE turn via Gemini Decision 2 + native human kinematics.

    Eliminates 20-45s per-step LLM screenshot thinking loops while preserving 100% zero-CDP physical X11 stealth!
    Consecutive `locate_and_fill` steps on the same form automatically share a SINGLE JEV screenshot call.

    Semantic JEV & Screen DOM actions supported in `steps` (any step may include `"optional": true` to continue on missing elements):
    - `{"action": "extract_screen_map", "label"?: "xhs_overview", "query_filter"?: "曝光 观看 点赞"}`
      (Runs local ONNX RapidOCR in ~0.5s to return row-aligned text + `[#ID]`s without returning heavy images; set `screenshot_after=False` on `run_smart_flow` for pure-text multi-tab scraping!)
    - `{"action": "wait_until_text", "any_of"?: ["重新上传", "上传完成"], "absent"?: ["上传中"], "timeout_ms"?: 30000, "poll_ms"?: 850}`
      (Polls locally via RapidOCR with ZERO JEV calls and ZERO LLM round-trips!)
    - `{"action": "scroll_to_text", "text": "定时发布", "exact"?: false, "direction"?: "down", "notches"?: 5, "max_scrolls"?: 8, "x"?: 1400, "y"?: 900, "then_click"?: true}`
      (Scrolls locally & scans via RapidOCR to find/click form sections or time-picker wheel numbers like `"18"` / `"07"` near `(x, y)` in 1 local step!)
    - `{"action": "hover_element", "id": 48, "hover_ms"?: 380, "refresh_map"?: true}` / `{"action": "locate_and_hover", "target": "视频封面预览框", "hover_ms"?: 400, "refresh_map"?: true}`
      (Glides onto hover-triggered cover cards on Xiaohongshu/Kuaishou to reveal `"更换封面"` / `"设置封面"`!)
    - `{"action": "click_element", "id": 14, "offset_x"?: 0, "offset_y"?: 0, "then_select_file"?: "/abs/a.mp4", "then_confirm_save"?: true}`
    - `{"action": "fill_element", "id": 22, "text": "标题", "clear_first"?: true, "hashtags"?: ["话题1"], "confirm_key"?: "auto", "prefix_hash"?: true}`
      (`site="channels"` auto-uses `confirm_key="space"` with strictly 1 space between `#tag1 #tag2` and zero newlines; `site="bilibili"` with `prefix_hash=false` enters Return-separated tag pills!)
    - `{"action": "autonomous_goal", "goal": "进入单篇作品数据明细列表，如有导出/下载表格按钮则点击并保存", "max_steps"?: 8}`
      (Hybrid Screen DOM + JEV `choice + box` autonomously inspects the screen every ~0.8s, picks exact `[#ID]` boxes or visual icons, and returns `screen_map_rows` + `downloaded_files`!)
    - `{"action": "dismiss_popup", "target"?: "遮挡弹窗的关闭按钮(×)或我知道了按钮"}` (clicks if visible, skips if absent)
    - `{"action": "wait_until", "condition": "作品标题输入框已出现", "timeout_ms"?: 12000, "poll_ms"?: 900}`
    - `{"action": "locate_and_click", "target": "上传视频按钮或导出数据按钮", "then_select_file"?: "/abs/path/video.mp4", "then_confirm_save"?: true, "optional"?: true}`
      (Matches functional synonyms automatically, e.g. `导出数据` <-> `下载表格`, `笔记数据` <-> `内容分析`, and auto-confirms OS GTK save dialogs!)
    - `{"action": "locate_and_fill", "target": "作品标题输入框", "target_id"?: "title_input", "text": "标题", "clear_first"?: true, "hashtags"?: ["话题1", "话题2"]}`
    - `{"action": "confirm_save_dialog", "wait_for_dialog_ms"?: 1800}` (presses Return on OS GTK file-save dialog & reports saved file path in `~/下载`)

    Also accepts all deterministic actions in the same list:
    `"open_chrome_tabs"`, `"switch_tab"`, `"close_tab"`, `"close_window"`, `"activate_window"`,
    `"click"`, `"move_mouse"`, `"drag"`, `"scroll"`, `"type_text"`, `"add_hashtags"`,
    `"press_key"`, `"select_file_dialog"`, `"wait"`.

    Automatically halts if JEV detects a CAPTCHA/slider/login wall, if confidence is too low,
    before final Publish/Pay buttons (unless `allow_final_submit=True`), or on physical (0,0) fail-safe.
    """

    def _run(call_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        payload = execute_smart_flow(
            steps=steps,
            site=site,
            speed_factor=speed_factor,
            allow_final_submit=allow_final_submit,
            call_seq=call_seq,
        )
        out = format_result(
            payload,
            screenshot_after=screenshot_after,
            settle_ms=200,
            detail=detail,
        )
        summary = {
            "ok": payload["ok"],
            "completed_steps": payload["completed_steps"],
            "total_steps": payload["total_steps"],
            "jev_calls": payload["jev_calls"],
            "jev_total_ms": payload["jev_total_ms"],
            "total_duration_ms": payload["total_duration_ms"],
            "halted_reason": payload.get("halted_reason"),
            "error": payload.get("error"),
        }
        return out, summary

    return _invoke_with_telemetry(
        "run_smart_flow",
        {
            "site": site,
            "step_count": len(steps),
            "actions": [s.get("action") for s in steps],
            "allow_final_submit": allow_final_submit,
        },
        _run,
        capture_error_shot=False,
    )


@mcp.tool()
def jev_autopilot(
    goal: str,
    max_steps: int = 8,
    window_id: int | None = None,
    window_title: str | None = None,
    speed_factor: float = 1.9,
    screenshot_after: bool = False,
    detail: ScreenshotDetail = "high",
    allow_final_submit: bool = False,
) -> list[ImageContent | TextContent]:
    """
    Let Hybrid Screen DOM (`RapidOCR`) + TypeSafe JEV (`choice + box`) autonomously navigate toward `goal` locally!

    Instead of guessing exact menu names (`笔记数据` vs `内容分析`, `导出数据` vs `下载表格`) and bouncing screenshots
    back to the main LLM on every click, inspects the live X11 screen in a local ~0.8s/step loop:
    extracts exact `[#ID]` text boxes via ONNX RapidOCR + JEV visual boxes for unlabeled icons,
    dismisses popups, expands menus, switches sub-tabs, scrolls, clicks export/download, auto-confirms
    OS GTK `保存(S)` file dialogs (returning `downloaded_files` in `~/下载`), and returns the final
    structured text `screen_map_rows` directly (`screenshot_after=False` by default for zero LLM image latency!).
    """

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        if window_id is not None or window_title is not None:
            activate_window_impl(window_id=window_id, title=window_title)
            time.sleep(0.2)
        payload = execute_autonomous_goal_loop(
            goal=goal,
            max_steps=max_steps,
            speed_factor=speed_factor,
            allow_final_submit=allow_final_submit,
        )
        out = format_result(
            payload,
            screenshot_after=screenshot_after,
            settle_ms=200,
            detail=detail,
        )
        summary = {
            "ok": payload["ok"],
            "status": payload.get("status"),
            "jev_calls": payload.get("jev_calls"),
            "jev_total_ms": payload.get("jev_total_ms"),
            "sub_steps": len(payload.get("sub_steps") or []),
            "downloaded_files": payload.get("downloaded_files"),
            "error": payload.get("error"),
        }
        return out, summary

    return _invoke_with_telemetry(
        "jev_autopilot",
        {
            "goal": goal,
            "max_steps": max_steps,
            "window_id": window_id,
            "window_title": window_title,
        },
        _run,
        capture_error_shot=False,
    )


@mcp.tool()
def switch_display(display: str = "virtual") -> str:
    """
    Dynamically switch the active X11 desktop between the isolated background virtual desktop (`'virtual'` / `':99'`,
    zero interference with the user's physical mouse/focus/clipboard) and the user's physical main desktop (`'host'` / `':1'`).
    """

    def _run(_seq: int) -> tuple[str, dict[str, Any]]:
        res = switch_display_impl(display)
        return json.dumps(res, ensure_ascii=False, indent=2), res

    return _invoke_with_telemetry(
        "switch_display",
        {"display": display},
        _run,
        capture_error_shot=False,
        use_display_lock=False,
        restore_pinned_window=False,
    )


@mcp.tool()
def get_diagnostics(log_tail_limit: int = 200) -> str:
    """Return cross-platform display/permission status, Gemini Decision 2 status, binary checks, and telemetry."""
    diag = collect_environment_diagnostics(log_tail_limit=max(10, min(2000, log_tail_limit)))
    return json.dumps(diag, ensure_ascii=False, indent=2)


@mcp.resource("jcu://playbook/quickstart")
def resource_quickstart_playbook() -> str:
    """Universal high-speed zero-CDP batching rules for JistComputerUse across Linux, Windows, and macOS."""
    return UNIVERSAL_RULE_MD


@mcp.resource("jcu://playbook/creator-platforms")
def resource_creator_platforms_playbook() -> str:
    """5-platform creator publishing & analytics reference (抖音, 小红书, 快手, B站, 视频号)."""
    return CREATOR_PLATFORMS_MD


@mcp.prompt()
def jcu_high_speed_playbook(task_goal: str = "") -> str:
    """Load JistComputerUse high-speed `run_smart_flow` batching rules for any MCP Agent client."""
    goal_line = f"\nCurrent user task: {task_goal}\n" if task_goal else ""
    return UNIVERSAL_RULE_MD + "\n" + CREATOR_PLATFORMS_MD + goal_line


def _idle_chrome_watchdog_loop(poll_interval_sec: float = 45.0) -> None:
    """Background daemon that reaps expired ephemeral windows (>3m) and hibernates idle `:99` Chrome (>25m)."""
    while True:
        time.sleep(max(10.0, float(poll_interval_sec)))
        try:
            dpy = (SETTINGS.default_display or get_active_display()).strip()
            if not is_virtual_display(dpy):
                continue
            # 1) If total `:99` display inactivity exceeds threshold (default 25m), hibernate Chrome completely
            if SETTINGS.chrome_idle_hibernate_sec > 0.0:
                h_res = hibernate_idle_virtual_chrome(dpy)
                if h_res.get("hibernated"):
                    continue
            # 2) Otherwise, reap any expired (>3m) temporary concurrency windows while non-blocking
            with try_nonblocking_display_lock(dpy) as got_lock:
                if got_lock:
                    reaped = reap_stale_ephemeral_chrome_windows(dpy)
                    if reaped:
                        TELEMETRY.info(
                            "Reaped stale ephemeral Chrome windows on DISPLAY=%s: %s",
                            dpy,
                            reaped,
                        )
        except Exception as exc:
            TELEMETRY.debug("Idle Chrome watchdog tick skipped: %s", exc)


def run_stdio_server() -> None:
    """Initialize trajectory model, pre-warm ONNX Screen DOM in background, and start MCP stdio loop."""
    atexit.register(cleanup_session_ephemeral_windows)
    ensure_chrome_memory_saver_configured(SETTINGS.virtual_chrome_user_data_dir)
    touch_display_activity(SETTINGS.default_display or get_active_display())
    watchdog = threading.Thread(
        target=_idle_chrome_watchdog_loop,
        name="jcu-idle-chrome-watchdog",
        daemon=True,
    )
    watchdog.start()

    prewarm_controller()
    prewarm_screen_dom(background=True)
    has_key = bool(resolve_gemini_api_key(SETTINGS.project_root / ".env"))
    TELEMETRY.info(
        "Starting jist-computer-use MCP server v%s (pid=%d, DISPLAY=%s, gemini_key=%s, model=%s, log_dir=%s)",
        __version__,
        os.getpid(),
        os.environ.get("DISPLAY") or "<unset>",
        "configured" if has_key else "unset",
        SETTINGS.gemini_decision_model,
        SETTINGS.log_dir,
    )
    mcp.run(transport="stdio")
