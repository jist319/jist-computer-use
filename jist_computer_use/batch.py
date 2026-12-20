"""Multi-step UI macro batch executor with per-step telemetry and fail-safe abort."""

from __future__ import annotations

import os
import random
import time
from typing import Any

from .concurrency import yield_display_lock
from .config import SETTINGS
from .desktop_ops import (
    activate_window_impl,
    add_hashtags_impl,
    close_chrome_tab_impl,
    close_window_impl,
    ensure_pinned_window_focused,
    open_chrome_tabs_impl,
    press_key_impl,
    select_file_dialog_impl,
    switch_chrome_tab_impl,
    type_text_impl,
)
from .human_kinematics import (
    aim_settle_delay_s,
    human_reading_wait_ms,
    jitter_target_point,
    saccade_step_pause_s,
)
from .logger import TELEMETRY, TelemetryLogger
from .smart_flow import (
    _invoke_hashtags_compat,
    _next_non_wait_step_is_hashtags,
    actuate_screen_element,
    hover_screen_element,
    scroll_to_text_local,
    wait_until_text_local,
)
from .x11_driver import (
    CoordinateSpace,
    capture_raw_jpeg_bytes,
    get_active_display,
    resolve_xy,
    screen_size,
    xlib_button_click,
    xlib_drag,
    xlib_glide,
    xlib_scroll,
)


def execute_batch_steps(
    steps: list[dict[str, Any]],
    coordinate_space: CoordinateSpace = "auto",
    speed_factor: float = SETTINGS.default_speed_factor,
    call_seq: int | None = None,
    telemetry: TelemetryLogger = TELEMETRY,
) -> dict[str, Any]:
    """Execute a sequence of UI steps, logging each step and stopping on the first failure."""
    results: list[dict[str, Any]] = []
    t_batch = time.perf_counter()

    for idx, step in enumerate(steps):
        act = str(step.get("action", "")).strip()
        step_space: CoordinateSpace = step.get("coordinate_space", coordinate_space)
        step_speed = float(step.get("speed_factor", speed_factor))
        t_step = time.perf_counter()

        try:
            if act == "activate_window":
                r = activate_window_impl(
                    window_id=step.get("window_id"),
                    title=step.get("title"),
                    wm_class=step.get("wm_class"),
                )
            elif act == "open_chrome_tabs":
                r = open_chrome_tabs_impl(
                    urls=step.get("urls", []),
                    activate=bool(step.get("activate", True)),
                    wait_ms=int(step.get("wait_ms", 1000)),
                    window_id=step.get("window_id"),
                    window_title=step.get("window_title"),
                    new_window=step.get("new_window"),
                    profile=step.get("profile"),
                    replace_tabs=step.get("replace_tabs"),
                )
            elif act in ("close_window", "close_chrome_window"):
                r = close_window_impl(
                    window_id=step.get("window_id"),
                    only_ephemeral=bool(step.get("only_ephemeral", False)),
                    wait_ms=int(step.get("wait_ms", 900)),
                )
            elif act in ("close_tab", "close_chrome_tab"):
                r = close_chrome_tab_impl(count=int(step.get("count", 1)))
            elif act in ("switch_tab", "switch_chrome_tab"):
                r = switch_chrome_tab_impl(
                    tab_index=step.get("tab_index"),
                    direction=step.get("direction", "next"),
                )
            elif act == "hover_element":
                elem_id = int(step.get("id") if step.get("id") is not None else step["element_id"])
                r = hover_screen_element(
                    elem_id,
                    speed_factor=step_speed,
                    offset_x=int(step.get("offset_x", 0)),
                    offset_y=int(step.get("offset_y", 0)),
                    hover_ms=int(step.get("hover_ms", 380)),
                    refresh_map=bool(step.get("refresh_map", False)),
                )
            elif act == "wait_until_text":
                r = wait_until_text_local(
                    text=step.get("text"),
                    any_of=step.get("any_of"),
                    all_of=step.get("all_of"),
                    absent=step.get("absent"),
                    region=step.get("region"),
                    detail=str(step.get("detail", "standard")),
                    timeout_ms=int(step.get("timeout_ms", 25000)),
                    poll_ms=int(step.get("poll_ms", 850)),
                    include_map=bool(step.get("include_map", False)),
                )
            elif act == "scroll_to_text":
                txy_scroll = (
                    resolve_xy(step["x"], step["y"], step_space)
                    if (step.get("x") is not None and step.get("y") is not None)
                    else None
                )
                r = scroll_to_text_local(
                    text=step.get("text"),
                    any_of=step.get("any_of"),
                    exact=bool(step.get("exact", False)),
                    direction=str(step.get("direction", "down")),
                    notches=int(step.get("notches", 5)),
                    max_scrolls=int(step.get("max_scrolls", 8)),
                    target_xy=txy_scroll,
                    region=step.get("region"),
                    detail=str(step.get("detail", "standard")),
                    then_click=bool(step.get("then_click", False)),
                    offset_x=int(step.get("offset_x", 0)),
                    offset_y=int(step.get("offset_y", 0)),
                    settle_ms=int(step.get("settle_ms", 280)),
                    speed_factor=step_speed,
                    allow_final_submit=bool(step.get("allow_final_submit", False)),
                )
            elif act in ("click_element", "fill_element"):
                elem_id = int(step.get("id") if step.get("id") is not None else step["element_id"])
                r = actuate_screen_element(
                    elem_id,
                    button=str(step.get("button", "left")),
                    clicks=int(step.get("clicks", 1)),
                    speed_factor=step_speed,
                    offset_x=int(step.get("offset_x", 0)),
                    offset_y=int(step.get("offset_y", 0)),
                    hover_ms=int(step.get("hover_ms", 0)),
                    then_type_text=(
                        str(step["text"])
                        if "text" in step
                        else step.get("then_type_text")
                    ),
                    clear_first=bool(step.get("clear_first", True)),
                    press_enter=bool(step.get("press_enter", False)),
                    hashtags=step.get("hashtags"),
                    confirm_key=step.get("confirm_key"),
                    hashtag_wait_ms=int(step.get("hashtag_wait_ms", 420)),
                    prefix_hash=step.get("prefix_hash"),
                    trailing_space=step.get("trailing_space"),
                    site=step.get("site"),
                    then_select_file=step.get("then_select_file"),
                    then_confirm_save=step.get("then_confirm_save"),
                    allow_final_submit=bool(step.get("allow_final_submit", False)),
                )
            elif act == "move_mouse":
                tx, ty = resolve_xy(step["x"], step["y"], step_space)
                g = xlib_glide(tx, ty, speed_factor=step_speed)
                r = {"ok": True, "action": "move_mouse", **g}
            elif act == "click":
                tx, ty = resolve_xy(step["x"], step["y"], step_space)
                if not step.get("exact_pixel", False):
                    sw, sh = screen_size()
                    tx, ty = jitter_target_point(tx, ty, sw, sh)
                g = xlib_glide(
                    tx,
                    ty,
                    speed_factor=step_speed,
                    straight=bool(step.get("straight", False)),
                )
                time.sleep(aim_settle_delay_s())
                xlib_button_click(
                    button=str(step.get("button", "left")),
                    clicks=int(step.get("clicks", 1)),
                )
                r = {
                    "ok": True,
                    "action": "click",
                    "clicked_at": g["to"],
                    "glide_ms": g["duration_ms"],
                }
            elif act == "drag":
                sx, sy = resolve_xy(step["start_x"], step["start_y"], step_space)
                ex, ey = resolve_xy(step["end_x"], step["end_y"], step_space)
                r = xlib_drag(sx, sy, ex, ey, speed_factor=step_speed)
            elif act == "scroll":
                notches = max(1, min(40, int(step.get("notches", 5))))
                target_xy: tuple[int, int] | None = None
                if step.get("x") is not None and step.get("y") is not None:
                    target_xy = resolve_xy(step["x"], step["y"], step_space)
                r = xlib_scroll(
                    direction=step.get("direction", "down"),
                    notches=notches,
                    target_xy=target_xy,
                    speed_factor=step_speed,
                )
            elif act == "type_text":
                raw_txt = str(step.get("text", ""))
                press_ent = bool(step.get("press_enter", False))
                if not press_ent and raw_txt.strip() and _next_non_wait_step_is_hashtags(steps, idx):
                    raw_txt = raw_txt.rstrip(" \t\r\n\u3000") + " "
                r = type_text_impl(
                    text=raw_txt,
                    method=step.get("method", "auto"),
                    clear_first=bool(step.get("clear_first", False)),
                    press_enter=press_ent,
                )
            elif act in ("add_hashtags", "type_tag"):
                tags = step.get("tags") or ([step["tag"]] if "tag" in step else [])
                r = _invoke_hashtags_compat(
                    tags=list(tags),
                    site=step.get("site"),
                    confirm_key=step.get("confirm_key"),
                    wait_ms=int(step.get("wait_ms", 420)),
                    prefix_hash=step.get("prefix_hash"),
                    trailing_space=step.get("trailing_space"),
                )
            elif act == "press_key":
                r = press_key_impl(str(step["key"]))
            elif act == "select_file_dialog":
                r = select_file_dialog_impl(
                    file_path=str(step["file_path"]),
                    wait_for_dialog_ms=int(step.get("wait_for_dialog_ms", 2500)),
                )
            elif act == "wait":
                req_ms = max(10, min(20000, int(step.get("ms", 500))))
                use_jitter = bool(step.get("jitter", True))
                ms = human_reading_wait_ms(req_ms, jitter=use_jitter)
                if ms >= 2000 and use_jitter and "PYTEST_CURRENT_TEST" not in os.environ:
                    try:
                        from .x11_driver import xlib_micro_drift

                        xlib_micro_drift()
                    except Exception:
                        pass
                if ms >= 1500:
                    with yield_display_lock(
                        get_active_display(),
                        on_reacquire=ensure_pinned_window_focused,
                    ):
                        time.sleep(ms / 1000.0)
                else:
                    time.sleep(ms / 1000.0)
                r = {"ok": True, "action": "wait", "ms": ms, "requested_ms": req_ms}
            else:
                r = {"ok": False, "action": act, "error": f"Unknown batch action: {act}"}
        except Exception as exc:
            r = {"ok": False, "action": act, "error": str(exc)}

        step_dur_ms = round((time.perf_counter() - t_step) * 1000)
        r["step_index"] = idx
        r.setdefault("duration_ms", step_dur_ms)
        step_ok = bool(r.get("ok", True))

        err_shot: str | None = None
        if not step_ok:
            err_shot = telemetry.save_error_snapshot(
                capture_raw_jpeg_bytes,
                label=f"batch_step{idx}_{act or 'unknown'}",
            )
            if err_shot:
                r["error_screenshot"] = err_shot

        telemetry.record_event(
            event="batch_step",
            tool=f"run_batch[{idx}]:{act or 'unknown'}",
            ok=step_ok,
            duration_ms=step_dur_ms,
            params=step,
            result=r,
            error=r.get("error"),
            call_seq=call_seq,
            error_screenshot=err_shot,
        )

        results.append(r)
        if not step_ok:
            return {
                "ok": False,
                "completed_steps": idx,
                "total_steps": len(steps),
                "total_duration_ms": round((time.perf_counter() - t_batch) * 1000),
                "failed_step_index": idx,
                "error": r.get("error"),
                "results": results,
            }

        if idx < len(steps) - 1:
            time.sleep(saccade_step_pause_s())

    return {
        "ok": True,
        "completed_steps": len(steps),
        "total_steps": len(steps),
        "total_duration_ms": round((time.perf_counter() - t_batch) * 1000),
        "results": results,
    }
