"""Multi-step UI macro batch executor with per-step telemetry and fail-safe abort."""

from __future__ import annotations

import random
import time
from typing import Any

from .config import SETTINGS
from .desktop_ops import (
    activate_window_impl,
    add_hashtags_impl,
    open_chrome_tabs_impl,
    press_key_impl,
    select_file_dialog_impl,
    switch_chrome_tab_impl,
    type_text_impl,
)
from .human_kinematics import aim_settle_delay_s, jitter_target_point, saccade_step_pause_s
from .logger import TELEMETRY, TelemetryLogger
from .smart_flow import actuate_screen_element
from .x11_driver import (
    CoordinateSpace,
    capture_raw_jpeg_bytes,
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
                )
            elif act in ("switch_tab", "switch_chrome_tab"):
                r = switch_chrome_tab_impl(
                    tab_index=step.get("tab_index"),
                    direction=step.get("direction", "next"),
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
                    then_type_text=(
                        str(step["text"])
                        if "text" in step
                        else step.get("then_type_text")
                    ),
                    clear_first=bool(step.get("clear_first", True)),
                    press_enter=bool(step.get("press_enter", False)),
                    hashtags=step.get("hashtags"),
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
                r = type_text_impl(
                    text=str(step.get("text", "")),
                    method=step.get("method", "paste"),
                    clear_first=bool(step.get("clear_first", False)),
                    press_enter=bool(step.get("press_enter", False)),
                )
            elif act in ("add_hashtags", "type_tag"):
                tags = step.get("tags") or ([step["tag"]] if "tag" in step else [])
                r = add_hashtags_impl(
                    tags=tags,
                    confirm_key=step.get("confirm_key", "Return"),
                    wait_ms=int(step.get("wait_ms", 420)),
                )
            elif act == "press_key":
                r = press_key_impl(str(step["key"]))
            elif act == "select_file_dialog":
                r = select_file_dialog_impl(
                    file_path=str(step["file_path"]),
                    wait_for_dialog_ms=int(step.get("wait_for_dialog_ms", 2500)),
                )
            elif act == "wait":
                ms = max(10, min(15000, int(step.get("ms", 500))))
                time.sleep(ms / 1000.0)
                r = {"ok": True, "action": "wait", "ms": ms}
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
