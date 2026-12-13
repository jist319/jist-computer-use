"""MCP Server definition and tool registrations with full telemetry & TypeSafe JEV closed-loop."""

from __future__ import annotations

import json
import os
import random
import shutil
import time
from typing import Any, Callable, Literal, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent, TextContent

from . import __version__
from .batch import execute_batch_steps
from .config import SETTINGS, resolve_typesafe_api_key
from .desktop_ops import (
    activate_window_impl,
    add_hashtags_impl,
    list_windows_data,
    open_chrome_tabs_impl,
    press_key_impl,
    select_file_dialog_impl,
    switch_chrome_tab_impl,
    type_text_impl,
)
from .human_kinematics import aim_settle_delay_s, jitter_target_point
from .jev_client import JEV_CLIENT, capture_native_pil
from .logger import TELEMETRY, read_action_records, summarize_action_records
from .smart_flow import execute_autonomous_goal_loop, execute_smart_flow
from .x11_driver import (
    CoordinateSpace,
    ScreenshotDetail,
    capture_raw_jpeg_bytes,
    capture_screen,
    format_result,
    pointer_pos,
    prewarm_controller,
    resolve_xy,
    screen_size,
    xlib_button_click,
    xlib_drag,
    xlib_glide,
    xlib_scroll,
)

T = TypeVar("T")

SERVER_INSTRUCTIONS = (
    f"High-speed Linux X11 desktop automation powered by HumanMoveMouse + TypeSafe JEV (v{__version__}). "
    "SPEED BEST PRACTICES (CRITICAL): "
    "1) ZERO-ROUND-TRIP SEMANTIC PIPELINE (`run_smart_flow`): When `TYPESAFE_API_KEY` is configured, "
    "ALWAYS prefer `run_smart_flow` to dispatch an entire multi-step UI workflow in ONE single turn "
    "(e.g. open_chrome_tabs -> dismiss_popup -> locate_and_click('上传视频按钮', then_select_file='/path/a.mp4') -> "
    "wait_until('作品标题输入框已出现') -> locate_and_fill('作品标题输入框', text=...) -> "
    "locate_and_fill('正文描述输入框', text=..., hashtags=[...])). "
    "Inside `run_smart_flow`, TypeSafe JEV (`jev-1.14.0`) locates UI boxes in ~200-500ms locally (even batching "
    "multiple form fields into 1 screenshot!) and drives `HumanMoveMouse` with ZERO intermediate LLM vision waits! "
    "2) KNOWN-COORDINATE MACROS (`run_batch`): When exact coordinates are already known from a screenshot, "
    "use `run_batch` to execute all consecutive clicks, pastes, hashtags, and `select_file_dialog` in ONE turn. "
    "3) PARALLEL TABS & 1-SECOND FILE PICKER: Use `open_chrome_tabs` ONCE to open all creator platform tabs "
    "in parallel inside the user's daily Chrome, and ALWAYS use `select_file_dialog` (`Ctrl+L` path paste) "
    "instead of visually browsing GTK file folders. "
    "4) COORDINATE SCALING: `screenshot` defaults to 1280x800 (`detail='standard'`). Pass `(x, y)` as seen "
    "in the screenshot; the server auto-scales to native desktop pixels (e.g. 2560x1600). Note: coordinates "
    "returned by `jev_inspect` are ALREADY native desktop pixels (`coordinate_space='desktop'`). "
    "5) SAFETY BOUNDARIES: NEVER attempt to solve, drag, or bypass CAPTCHAs, slider verifications, or "
    "anti-bot challenges; stop and ask the user to complete verification manually. Stop before clicking final "
    "'Publish' / 'Pay' / irreversible delete buttons unless the user explicitly asks to submit."
)

mcp = MCPServer(
    name="human-computer-use",
    version=__version__,
    description="High-speed human-trajectory Linux X11 Computer Use MCP server with TypeSafe JEV vision",
    instructions=SERVER_INSTRUCTIONS,
)


def collect_environment_diagnostics(log_tail_limit: int = 200) -> dict[str, Any]:
    """Check X11 display, required desktop binaries, JEV configuration, and recent log telemetry."""
    binaries = {}
    for cmd in ("xdotool", "wmctrl", "xclip", "xprop"):
        binaries[cmd] = shutil.which(cmd)
    chrome_path = (
        "/opt/google/chrome/chrome"
        if os.path.exists("/opt/google/chrome/chrome")
        else shutil.which("google-chrome")
    )
    binaries["google-chrome"] = chrome_path

    x11_info: dict[str, Any] = {"display": os.environ.get("DISPLAY")}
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

    api_key = resolve_typesafe_api_key(SETTINGS.project_root / ".env")
    jev_info = {
        "api_key_configured": bool(api_key),
        "api_key_preview": f"{api_key[:6]}...{api_key[-4:]}" if len(api_key) >= 12 else ("set" if api_key else "unset"),
        "base_url": SETTINGS.typesafe_base_url,
        "model": SETTINGS.typesafe_model,
        "env_file": str(SETTINGS.project_root / ".env"),
        "site_memory_path": str(SETTINGS.site_memory_path),
    }

    records = read_action_records(SETTINGS.action_log_path, limit=log_tail_limit)
    return {
        "version": __version__,
        "session_id": TELEMETRY.session_id,
        "x11": x11_info,
        "jev": jev_info,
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
) -> T:
    call_seq, idle_gap_ms = TELEMETRY.next_call_context()
    t0 = time.perf_counter()
    try:
        ret_val, summary = fn(call_seq)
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

    return _invoke_with_telemetry("get_cursor_position", {}, _run, capture_error_shot=False)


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

    return _invoke_with_telemetry("list_windows", {}, _run, capture_error_shot=False)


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
    )


@mcp.tool()
def open_chrome_tabs(
    urls: list[str],
    activate: bool = True,
    wait_ms: int = 1200,
    window_id: int | None = None,
    window_title: str | None = None,
    screenshot_after: bool = True,
) -> list[ImageContent | TextContent]:
    """Open multiple URLs concurrently in the user's running daily Chrome (locks onto target Chrome window_id/title when multiple Chrome windows exist)."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = open_chrome_tabs_impl(
            urls=urls,
            activate=activate,
            wait_ms=wait_ms,
            window_id=window_id,
            window_title=window_title,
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
            "screenshot_after": screenshot_after,
        },
        _run,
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
    speed_factor: float = 2.6,
    jitter_amplitude: float = 0.3,
    straight: bool = False,
    coordinate_space: CoordinateSpace = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Move cursor smoothly along a HumanMoveMouse trajectory to (x, y)."""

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
    speed_factor: float = 2.6,
    jitter_amplitude: float = 0.3,
    straight: bool = False,
    coordinate_space: CoordinateSpace = "auto",
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Glide smoothly via HumanMoveMouse to (x, y) and click with realistic finger press timing."""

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
    method: Literal["paste", "keys"] = "paste",
    clear_first: bool = False,
    press_enter: bool = False,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Input text into the focused field. Set clear_first=true to replace existing text (Ctrl+A + BackSpace)."""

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
    confirm_key: Literal["Return", "space", "Tab"] = "Return",
    wait_ms: int = 420,
    screenshot_after: bool = False,
) -> list[ImageContent | TextContent]:
    """Paste multiple #hashtags into creator studio editors (pauses wait_ms per tag for autocomplete popup, then confirms)."""

    def _run(_seq: int) -> tuple[list[ImageContent | TextContent], dict[str, Any]]:
        res = add_hashtags_impl(tags=tags, confirm_key=confirm_key, wait_ms=wait_ms)
        return format_result(res, screenshot_after=screenshot_after, settle_ms=160), res

    return _invoke_with_telemetry(
        "add_hashtags",
        {"tags": tags, "confirm_key": confirm_key, "wait_ms": wait_ms},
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
    speed_factor: float = 2.6,
    screenshot_after: bool = True,
    detail: ScreenshotDetail = "standard",
) -> list[ImageContent | TextContent]:
    """
    Execute an ordered sequence of coordinate/keyboard UI steps in ONE turn.

    Actions: "activate_window", "open_chrome_tabs", "switch_tab", "move_mouse", "click",
    "drag", "scroll", "type_text", "add_hashtags", "press_key", "select_file_dialog", "wait".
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
        res = JEV_CLIENT.inspect_desktop_frame(
            frame,
            targets=targets,
            checks=checks,
            choices=choices,
            refine_low_confidence=refine_low_confidence,
        )
        return json.dumps(res, ensure_ascii=False, indent=2), {
            "ok": True,
            "jev_latency_ms": res["jev_latency_ms"],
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
    speed_factor: float = 2.6,
    screenshot_after: bool = True,
    detail: ScreenshotDetail = "standard",
    allow_final_submit: bool = False,
) -> list[ImageContent | TextContent]:
    """
    Execute an entire multi-step semantic UI workflow locally in ONE turn via TypeSafe JEV + HumanMoveMouse.

    Eliminates 20-45s per-step LLM screenshot thinking loops while preserving 100% zero-CDP physical X11 stealth!
    Consecutive `locate_and_fill` steps on the same form automatically share a SINGLE JEV screenshot call.

    Semantic JEV actions supported in `steps` (any step may include `"optional": true` to continue on missing elements):
    - `{"action": "autonomous_goal", "goal": "进入单篇作品数据明细列表，如有导出/下载表格按钮则点击并保存", "max_steps"?: 8}`
      (JEV `choice + box` autonomously inspects the screen every ~0.6s and clicks menus/tabs/export/save locally without returning to the main LLM!)
    - `{"action": "dismiss_popup", "target"?: "遮挡弹窗的关闭按钮(×)或我知道了按钮"}` (clicks if visible, skips if absent)
    - `{"action": "wait_until", "condition": "作品标题输入框已出现", "timeout_ms"?: 12000, "poll_ms"?: 900}`
    - `{"action": "locate_and_click", "target": "上传视频按钮或导出数据按钮", "then_select_file"?: "/abs/path/video.mp4", "then_confirm_save"?: true, "optional"?: true}`
      (Matches functional synonyms automatically, e.g. `导出数据` <-> `下载表格`, `笔记数据` <-> `内容分析`, and auto-confirms OS GTK save dialogs!)
    - `{"action": "locate_and_fill", "target": "作品标题输入框", "target_id"?: "title_input", "text": "标题", "clear_first"?: true, "hashtags"?: ["话题1", "话题2"]}`
    - `{"action": "confirm_save_dialog", "wait_for_dialog_ms"?: 1800}` (presses Return on OS GTK file-save dialog & reports saved file path in `~/下载`)

    Also accepts all deterministic actions in the same list:
    `"open_chrome_tabs"`, `"switch_tab"`, `"activate_window"`, `"click"`, `"move_mouse"`,
    `"drag"`, `"scroll"`, `"type_text"`, `"add_hashtags"`, `"press_key"`, `"select_file_dialog"`, `"wait"`.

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
    speed_factor: float = 2.6,
    screenshot_after: bool = True,
    detail: ScreenshotDetail = "high",
    allow_final_submit: bool = False,
) -> list[ImageContent | TextContent]:
    """
    Let TypeSafe JEV (`choice + box`) autonomously navigate the UI toward `goal` at ~0.6s/step locally!

    Instead of guessing exact menu names (`笔记数据` vs `内容分析`, `导出数据` vs `下载表格`) and bouncing back
    to the main LLM on every click, JEV inspects the live X11 screen in a local loop:
    dismisses popups, expands menus, switches sub-tabs, scrolls, clicks export/download, auto-confirms
    OS GTK `保存(S)` file dialogs (returning `downloaded_files` in `~/下载`), and captures ONE crisp
    final screenshot (`detail="high"`) once `goal` is complete!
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
def get_diagnostics(log_tail_limit: int = 200) -> str:
    """Return X11 display status, JEV API key status, binary checks, log paths, and latency breakdown."""
    diag = collect_environment_diagnostics(log_tail_limit=max(10, min(2000, log_tail_limit)))
    return json.dumps(diag, ensure_ascii=False, indent=2)


def run_stdio_server() -> None:
    """Initialize trajectory model, record server startup in logs, and start MCP stdio loop."""
    prewarm_controller()
    has_jev = bool(resolve_typesafe_api_key(SETTINGS.project_root / ".env"))
    TELEMETRY.info(
        "Starting human-computer-use MCP server v%s (pid=%d, DISPLAY=%s, jev_key=%s, log_dir=%s)",
        __version__,
        os.getpid(),
        os.environ.get("DISPLAY") or "<unset>",
        "configured" if has_jev else "unset",
        SETTINGS.log_dir,
    )
    mcp.run(transport="stdio")
