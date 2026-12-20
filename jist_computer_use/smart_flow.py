"""Closed-loop System-1 Gemini Decision 2 + RapidOCR + native human kinematics execution engine.

Architecture:
- Antigravity's main LLM (System 2) dispatches a high-level semantic step list ONCE.
- `execute_smart_flow` runs locally in Python: extracts exact `[#ID]` text boxes via ONNX
  `RapidOCR`, resolves labeled controls in ~100ms via L1 pure-text `gemini-decision-2`
  (ZERO image upload!), escalates unlabeled icons & blank inputs to L2 15x15 two-pass visual
  grid grounding, auto-heals transient loading/popups locally, and halts immediately on
  CAPTCHA/login walls, final-publish guards, or physical (0,0) fail-safe.
"""

from __future__ import annotations

import os
import random
import re
import time
from typing import Any

from .concurrency import yield_display_lock
from .config import SETTINGS
from .desktop_ops import (
    activate_window_impl,
    add_hashtags_impl,
    close_chrome_tab_impl,
    close_window_impl,
    confirm_save_dialog_impl,
    detect_recent_downloads,
    ensure_pinned_window_focused,
    is_file_picker_window,
    list_windows_data,
    open_chrome_tabs_impl,
    press_key_impl,
    resolve_site_hashtag_defaults,
    select_file_dialog_impl,
    send_human_key,
    switch_chrome_tab_impl,
    type_text_impl,
)
from .human_kinematics import (
    aim_settle_delay_s,
    human_reading_wait_ms,
    jitter_target_point,
    lognormal_delay_s,
    saccade_step_pause_s,
    sample_box_landing_point,
)
from .decision_client import (
    DECISION_CLIENT,
    JEV_CLIENT,
    SITE_MEMORY,
    GeminiDecisionClient,
    JevClient,
    SiteMemoryStore,
    capture_native_pil,
)
from .logger import TELEMETRY, TelemetryLogger
from .screen_dom import (
    extract_screen_dom,
    find_matching_elements,
    format_screen_map_payload,
    get_cached_screen_map,
)
from .x11_driver import (
    CoordinateSpace,
    FailSafeTriggeredError,
    capture_raw_jpeg_bytes,
    get_active_display,
    resolve_xy,
    screen_size,
    xlib_button_click,
    xlib_drag,
    xlib_glide,
    xlib_scroll,
)

# Guard true irreversible final submit/payment/delete actions while NOT false-blocking
# creator-studio upload-entry sidebar/header links (`发布视频`, `发布作品`, `发布笔记`, `去发布`).
_SUBMIT_GUARD_PATTERN = re.compile(
    r"(立即发布|确认发布|高清发布|立即投稿|确认投稿|确认支付|立即支付|永久删除|确认删除|"
    r"publish\s*now|confirm\s*payment|"
    r"(?:底部|右下角|最终|确认)\s*(?:红色|蓝色)?\s*(?:发布|发表|投稿|定时发布|定时发表))",
    re.IGNORECASE,
)
_STANDALONE_SUBMIT_LABEL_RE = re.compile(
    r"^(发布|发表|投稿|定时发布|定时发表|高清发布|立即投稿|立即发布|确认发布)$"
)
_EXPORT_DOWNLOAD_PATTERN = re.compile(r"(导出|下载|export|download)", re.IGNORECASE)


def _is_guarded_submit_target(
    target_desc: str,
    box: dict[str, int] | None = None,
) -> bool:
    clean = target_desc.strip()
    if not clean:
        return False
    if _SUBMIT_GUARD_PATTERN.search(clean):
        return True
    if _STANDALONE_SUBMIT_LABEL_RE.match(clean):
        if box is not None:
            cx = (int(box["left"]) + int(box["right"])) * 0.5
            cy = (int(box["top"]) + int(box["bottom"])) * 0.5
            # Left sidebar rail (`x <= 260`) or top navigation bar (`y <= 260`) holds
            # page navigation entries, not the form's final submit button.
            if cx <= 260 or cy <= 260:
                return False
        return True
    return False


def _next_non_wait_step_is_hashtags(steps: list[dict[str, Any]], start_idx: int) -> bool:
    """Return True if the next non-`wait` step in `steps` is `add_hashtags` (with `#` prefix)."""
    for j in range(start_idx + 1, len(steps)):
        nxt = steps[j]
        n_act = str(nxt.get("action", "")).strip()
        if n_act == "wait":
            continue
        if n_act in ("add_hashtags", "type_tag"):
            return nxt.get("prefix_hash") is not False
        return False
    return False


def _can_batch_on_same_screen(step: dict[str, Any]) -> bool:
    """Consecutive form-fill steps that don't open dialogs or navigate can share 1 JEV screenshot."""
    act = str(step.get("action", "")).strip()
    if not step.get("same_screen", act == "locate_and_fill"):
        return False
    if act == "locate_and_fill":
        return not bool(step.get("press_enter", False))
    if act == "locate_and_click":
        return not bool(step.get("then_select_file")) and bool(step.get("same_screen", False))
    return False


def _resolve_target_xy_with_memory(
    t_res: dict[str, Any],
    *,
    site: str | None,
    target_id: str,
    description: str,
    desktop_w: int,
    desktop_h: int,
    min_visible_prob: float,
    min_confidence: float,
    site_memory: SiteMemoryStore,
) -> tuple[dict[str, int] | None, str]:
    """Return (center_xy, source_tag) or (None, failure_reason)."""
    vis_prob = float(t_res.get("visible_prob", 0.0))
    conf = float(t_res.get("confidence", 0.0))

    if vis_prob < min_visible_prob:
        return None, f"Target not visible (`{description}` visible_prob={vis_prob:.2f} < {min_visible_prob:.2f})"

    # Borderline rescue: when JEV sees the control clearly (vis_prob >= 0.72), allow up to 0.06
    # margin below min_confidence (e.g. 0.59 vs 0.60 on hover-style cover boxes) without failing.
    eff_min_conf = (
        max(0.54, min_confidence - 0.06)
        if vis_prob >= max(min_visible_prob, 0.72)
        else min_confidence
    )
    if conf >= eff_min_conf:
        pbox = t_res.get("pixel_box")
        if site and target_id and pbox:
            site_memory.remember(
                site=site,
                target_id=target_id,
                description=description,
                desktop_w=desktop_w,
                desktop_h=desktop_h,
                center=t_res["center"],
                pixel_box=pbox,
                confidence=conf,
            )
        landing = (
            sample_box_landing_point(pbox, desktop_w, desktop_h)
            if pbox
            else t_res["center"]
        )
        tier = str(t_res.get("tier") or "")
        if tier == "L1_text":
            tag = "l1_dom_gauss"
        elif t_res.get("refined_zoom"):
            tag = "l2_grid_2pass_gauss"
        else:
            tag = "l2_grid_1pass_gauss"
        return landing, tag

    if site and target_id:
        cached = site_memory.lookup(site, target_id, desktop_w, desktop_h)
        if cached:
            if cached.get("pixel_box"):
                return (
                    sample_box_landing_point(cached["pixel_box"], desktop_w, desktop_h),
                    "site_memory_gauss",
                )
            if cached.get("center"):
                cx, cy = jitter_target_point(
                    cached["center"]["x"], cached["center"]["y"], desktop_w, desktop_h
                )
                return {"x": cx, "y": cy}, "site_memory_jitter"

    return (
        None,
        f"Low box confidence for `{description}` (confidence={conf:.2f} < {min_confidence:.2f})",
    )


def _invoke_hashtags_compat(
    tags: list[str],
    *,
    site: str | None = None,
    confirm_key: str | None = None,
    wait_ms: int = 420,
    prefix_hash: bool | None = None,
    trailing_space: bool | None = None,
) -> dict[str, Any]:
    """Resolve platform hashtag options and invoke `add_hashtags_impl` cleanly."""
    eff_confirm, eff_prefix, eff_trailing = resolve_site_hashtag_defaults(
        site=site,
        confirm_key=confirm_key,
        prefix_hash=prefix_hash,
        trailing_space=trailing_space,
    )
    default_trailing = eff_confirm != "space"
    if eff_prefix is True and eff_trailing == default_trailing:
        return add_hashtags_impl(
            tags=list(tags),
            confirm_key=eff_confirm,
            wait_ms=wait_ms,
        )
    return add_hashtags_impl(
        tags=list(tags),
        confirm_key=eff_confirm,
        wait_ms=wait_ms,
        site=site,
        prefix_hash=eff_prefix,
        trailing_space=eff_trailing,
    )


def _actuate_located_step(
    step: dict[str, Any],
    center: dict[str, int],
    source_tag: str,
    speed_factor: float,
    *,
    site: str | None = None,
) -> dict[str, Any]:
    act = str(step.get("action", "")).strip()
    step_speed = float(step.get("speed_factor", speed_factor))
    step_site = step.get("site") or site
    hover_ms = int(step.get("hover_ms", 0))

    glide = xlib_glide(center["x"], center["y"], speed_factor=step_speed)
    if act == "locate_and_hover":
        dwell_ms = max(120, min(5000, hover_ms or 380))
        time.sleep(lognormal_delay_s(float(dwell_ms), sigma=0.18))
        out_hover: dict[str, Any] = {
            "ok": True,
            "action": act,
            "target": step.get("target"),
            "hovered_at": glide["to"],
            "hover_ms": dwell_ms,
            "coord_source": source_tag,
        }
        if step.get("refresh_map", True):
            snap = extract_screen_dom()
            out_hover["updated_screen_map"] = format_screen_map_payload(snap, include_hint=False)
        return out_hover

    if hover_ms > 0:
        time.sleep(lognormal_delay_s(float(max(80, min(4000, hover_ms))), sigma=0.18))
    else:
        time.sleep(aim_settle_delay_s())
    xlib_button_click(
        button=str(step.get("button", "left")),
        clicks=int(step.get("clicks", 1)),
    )

    out: dict[str, Any] = {
        "ok": True,
        "action": act,
        "target": step.get("target"),
        "clicked_at": glide["to"],
        "coord_source": source_tag,
    }

    if act == "locate_and_click":
        t_after_click = time.time()
        file_to_pick = step.get("then_select_file")
        if file_to_pick:
            base_delay = max(150, min(4000, int(step.get("dialog_delay_ms", 550))))
            time.sleep(lognormal_delay_s(float(base_delay), sigma=0.18))
            pick_res = select_file_dialog_impl(
                file_path=str(file_to_pick),
                wait_for_dialog_ms=int(step.get("wait_for_dialog_ms", 3000)),
            )
            out["file_dialog"] = pick_res
            if not pick_res.get("ok", False):
                out["ok"] = False
                out["error"] = pick_res.get("error")
            return out

        target_text = str(step.get("target", ""))
        auto_save = step.get("then_confirm_save")
        if auto_save is True or (
            auto_save is None and bool(_EXPORT_DOWNLOAD_PATTERN.search(target_text))
        ):
            save_res = confirm_save_dialog_impl(
                wait_for_dialog_ms=int(step.get("wait_for_dialog_ms", 1800)),
                since_epoch=t_after_click,
            )
            out["save_dialog"] = save_res
            if save_res.get("downloaded_files"):
                out["downloaded_files"] = save_res["downloaded_files"]
        return out

    if act == "locate_and_fill":
        time.sleep(lognormal_delay_s(88.0, sigma=0.26, min_ms=48.0, max_ms=160.0))
        raw_text = str(step.get("text", ""))
        tags = step.get("hashtags") or []
        clear_first = bool(step.get("clear_first", True))
        press_enter = bool(step.get("press_enter", False))

        # Normalize whitespace when text is immediately followed by hashtags:
        # - Empty/whitespace-only text + hashtags -> "" (no leading space before #tag1)
        # - Multiple trailing spaces ("标题   ") + hashtags -> collapse to single space ("标题 ")
        if tags:
            if not raw_text.strip():
                text = ""
            else:
                text = re.sub(r"[ \t\u3000]{2,}$", " ", raw_text)
        else:
            text = raw_text

        if text or clear_first:
            fill_res = type_text_impl(
                text=text,
                method=step.get("method", "auto"),
                clear_first=clear_first,
                press_enter=press_enter,
            )
            out["typed_length"] = fill_res["length"]
        if tags:
            # Ensure strictly ONE space separates preceding non-empty text and `#tag1`
            if text and not press_enter and not text[-1].isspace() and step.get("prefix_hash") is not False:
                time.sleep(lognormal_delay_s(45.0, sigma=0.25, min_ms=25.0, max_ms=85.0))
                send_human_key("space")
            time.sleep(lognormal_delay_s(95.0, sigma=0.26, min_ms=52.0, max_ms=170.0))
            tag_res = _invoke_hashtags_compat(
                list(tags),
                site=step_site,
                confirm_key=step.get("confirm_key"),
                wait_ms=int(step.get("hashtag_wait_ms", 420)),
                prefix_hash=step.get("prefix_hash"),
                trailing_space=step.get("trailing_space"),
            )
            out["added_hashtags"] = tag_res["added"]
        return out

    return out


def hover_screen_element(
    element_id: int,
    *,
    speed_factor: float = SETTINGS.default_speed_factor,
    offset_x: int = 0,
    offset_y: int = 0,
    hover_ms: int = 380,
    refresh_map: bool = False,
) -> dict[str, Any]:
    """Glide onto `[#element_id]` via 2D Gaussian human kinematics and dwell to trigger hover UIs."""
    snap = get_cached_screen_map()
    if snap is None:
        return {
            "ok": False,
            "action": "hover_element",
            "error": "No Screen DOM cached yet. Call `get_screen_map` (or `extract_screen_map`) first.",
        }
    el = snap.get_element(int(element_id))
    if el is None:
        return {
            "ok": False,
            "action": "hover_element",
            "error": f"Element #{element_id} not found in latest Screen DOM (1..{len(snap.elements)}).",
        }

    target_box = el.box
    if offset_x or offset_y:
        bw = max(8, el.box["right"] - el.box["left"])
        bh = max(8, el.box["bottom"] - el.box["top"])
        nl = max(3, min(snap.desktop_width - bw - 4, el.box["left"] + int(offset_x)))
        nt = max(3, min(snap.desktop_height - bh - 4, el.box["top"] + int(offset_y)))
        target_box = {"left": nl, "top": nt, "right": nl + bw, "bottom": nt + bh}

    landing = sample_box_landing_point(target_box, snap.desktop_width, snap.desktop_height)
    glide = xlib_glide(landing["x"], landing["y"], speed_factor=speed_factor)
    dwell_ms = max(80, min(5000, int(hover_ms)))
    time.sleep(lognormal_delay_s(float(dwell_ms), sigma=0.18))

    out: dict[str, Any] = {
        "ok": True,
        "action": "hover_element",
        "element_id": el.id,
        "element_text": el.text,
        "hovered_at": glide["to"],
        "hover_ms": dwell_ms,
    }
    if offset_x or offset_y:
        out["offset"] = {"x": int(offset_x), "y": int(offset_y)}
    if refresh_map:
        new_snap = extract_screen_dom()
        out["updated_screen_map"] = format_screen_map_payload(new_snap, include_hint=False)
    return out


def actuate_screen_element(
    element_id: int,
    *,
    button: str = "left",
    clicks: int = 1,
    speed_factor: float = SETTINGS.default_speed_factor,
    offset_x: int = 0,
    offset_y: int = 0,
    hover_ms: int = 0,
    then_type_text: str | None = None,
    clear_first: bool = True,
    press_enter: bool = False,
    hashtags: list[str] | None = None,
    confirm_key: str | None = None,
    hashtag_wait_ms: int = 420,
    prefix_hash: bool | None = None,
    trailing_space: bool | None = None,
    site: str | None = None,
    then_select_file: str | None = None,
    then_confirm_save: bool | None = None,
    allow_final_submit: bool = False,
) -> dict[str, Any]:
    """Click (and optionally fill/upload/save) an element `#ID` from the latest Screen DOM."""
    snap = get_cached_screen_map()
    if snap is None:
        return {
            "ok": False,
            "action": "click_element",
            "error": "No Screen DOM cached yet. Call `get_screen_map` (or `extract_screen_map`) first.",
        }
    el = snap.get_element(int(element_id))
    if el is None:
        return {
            "ok": False,
            "action": "click_element",
            "error": f"Element #{element_id} not found in latest Screen DOM (1..{len(snap.elements)}).",
        }
    if not allow_final_submit and _is_guarded_submit_target(el.text, box=el.box):
        return {
            "ok": False,
            "action": "click_element",
            "halted_reason": "final_submit_guarded",
            "error": (
                f"Stopped before final submit/publish element #{el.id} `{el.text}` "
                "(allow_final_submit=False)."
            ),
        }

    step_like: dict[str, Any] = {
        "action": "locate_and_fill"
        if (then_type_text is not None or hashtags)
        else "locate_and_click",
        "target": f"#{el.id} {el.text}",
        "button": button,
        "clicks": clicks,
        "speed_factor": speed_factor,
        "hover_ms": hover_ms,
        "text": then_type_text or "",
        "clear_first": clear_first,
        "press_enter": press_enter,
        "hashtags": hashtags or [],
        "confirm_key": confirm_key,
        "hashtag_wait_ms": hashtag_wait_ms,
        "prefix_hash": prefix_hash,
        "trailing_space": trailing_space,
        "site": site,
        "then_select_file": then_select_file,
        "then_confirm_save": then_confirm_save,
    }
    target_box = el.box
    if offset_x or offset_y:
        bw = max(8, el.box["right"] - el.box["left"])
        bh = max(8, el.box["bottom"] - el.box["top"])
        nl = max(3, min(snap.desktop_width - bw - 4, el.box["left"] + int(offset_x)))
        nt = max(3, min(snap.desktop_height - bh - 4, el.box["top"] + int(offset_y)))
        target_box = {"left": nl, "top": nt, "right": nl + bw, "bottom": nt + bh}

    landing = sample_box_landing_point(target_box, snap.desktop_width, snap.desktop_height)
    res = _actuate_located_step(step_like, landing, "screen_dom_gauss", speed_factor, site=site)
    res["element_id"] = el.id
    res["element_text"] = el.text
    if offset_x or offset_y:
        res["offset"] = {"x": int(offset_x), "y": int(offset_y)}
    return res


def wait_until_text_local(
    *,
    text: str | None = None,
    any_of: list[str] | None = None,
    all_of: list[str] | None = None,
    absent: list[str] | None = None,
    region: dict[str, int] | None = None,
    detail: str = "standard",
    timeout_ms: int = 25000,
    poll_ms: int = 850,
    include_map: bool = False,
    frame_provider=capture_native_pil,
) -> dict[str, Any]:
    """Poll live X11 screen locally via ONNX RapidOCR until text criteria match (zero JEV/LLM wait)."""
    any_list = [s.strip() for s in (any_of or []) if s and s.strip()]
    if text and text.strip():
        any_list.append(text.strip())
    all_list = [s.strip() for s in (all_of or []) if s and s.strip()]
    absent_list = [s.strip() for s in (absent or []) if s and s.strip()]

    if not any_list and not all_list and not absent_list:
        return {"ok": False, "action": "wait_until_text", "error": "No text/any_of/all_of/absent specified"}

    t_limit = max(300, min(120000, int(timeout_ms)))
    p_wait = max(200, min(5000, int(poll_ms)))
    t0_mono = time.monotonic()
    deadline = t0_mono + (t_limit / 1000.0)
    hard_deadline = t0_mono + min(180.0, (t_limit / 1000.0) * 1.6)
    polls = 0
    last_snap = None
    max_progress_pct: float | None = None
    progress_extensions = 0

    while True:
        polls += 1
        frame = frame_provider()
        snap = extract_screen_dom(
            frame,
            detail="high" if detail == "high" else "standard",
            region=region,
            update_cache=True,
        )
        last_snap = snap
        haystack = "\n".join(el.text for el in snap.elements).lower()

        matched_any = [t for t in any_list if t.lower() in haystack] if any_list else []
        any_ok = (len(matched_any) > 0) if any_list else True
        all_ok = all(t.lower() in haystack for t in all_list) if all_list else True
        absent_ok = all(t.lower() not in haystack for t in absent_list) if absent_list else True

        if any_ok and all_ok and absent_ok:
            out: dict[str, Any] = {
                "ok": True,
                "action": "wait_until_text",
                "matched": matched_any or all_list,
                "polls": polls,
                "snapshot_id": snap.snapshot_id,
                "element_count": len(snap.elements),
            }
            if progress_extensions > 0:
                out["progress_extensions"] = progress_extensions
            if include_map:
                out["rows_view"] = snap.rows_text
            return out

        # Progress-aware lease extension: if an upload/transcode percentage (`18%` -> `54%`) is
        # actively advancing on screen, extend deadline up to `1.6x` so large uploads don't abort at 90%!
        pct_matches = [
            float(m)
            for m in re.findall(r"(?<!\d)(\d{1,2}(?:\.\d+)?)\s*%", haystack)
            if 0.0 < float(m) < 100.0
        ]
        if pct_matches:
            cur_pct = max(pct_matches)
            if max_progress_pct is None:
                max_progress_pct = cur_pct
            elif cur_pct > (max_progress_pct + 0.4):
                max_progress_pct = cur_pct
                now_m = time.monotonic()
                bumped = min(
                    hard_deadline,
                    max(deadline, now_m + min(15.0, (t_limit / 1000.0) * 0.45)),
                )
                if bumped > deadline:
                    deadline = bumped
                    progress_extensions += 1

        if time.monotonic() >= deadline:
            break
        with yield_display_lock(
            get_active_display(),
            on_reacquire=ensure_pinned_window_focused,
        ):
            time.sleep(p_wait / 1000.0)

    return {
        "ok": False,
        "action": "wait_until_text",
        "polls": polls,
        "snapshot_id": last_snap.snapshot_id if last_snap else None,
        "error": (
            f"Timed out after {t_limit}ms waiting for text "
            f"(any_of={any_list}, all_of={all_list}, absent={absent_list})."
        ),
    }


def scroll_to_text_local(
    *,
    text: str | None = None,
    any_of: list[str] | None = None,
    exact: bool = False,
    direction: str = "down",
    notches: int = 5,
    max_scrolls: int = 8,
    target_xy: tuple[int, int] | None = None,
    region: dict[str, int] | None = None,
    detail: str = "standard",
    then_click: bool = False,
    offset_x: int = 0,
    offset_y: int = 0,
    settle_ms: int = 280,
    speed_factor: float = SETTINGS.default_speed_factor,
    allow_final_submit: bool = False,
    frame_provider=capture_native_pil,
) -> dict[str, Any]:
    """Scroll locally and scan with ONNX RapidOCR until target text/number appears, optionally clicking it."""
    targets = [s.strip() for s in (any_of or []) if s and s.strip()]
    if text and text.strip():
        targets.insert(0, text.strip())
    if not targets:
        return {"ok": False, "action": "scroll_to_text", "error": "No target `text` or `any_of` provided."}

    limit = max(0, min(25, int(max_scrolls)))
    step_notches = max(1, min(30, int(notches)))
    wait_s = max(0.08, min(2.5, int(settle_ms) / 1000.0))
    dir_norm = direction if direction in ("down", "up", "left", "right") else "down"

    for attempt in range(limit + 1):
        frame = frame_provider()
        snap = extract_screen_dom(
            frame,
            detail="high" if detail == "high" else "standard",
            region=region,
            update_cache=True,
        )
        matches = find_matching_elements(snap, targets, exact=exact, near_xy=target_xy)
        if matches:
            chosen = matches[0]
            out: dict[str, Any] = {
                "ok": True,
                "action": "scroll_to_text",
                "found_element_id": chosen.id,
                "found_text": chosen.text,
                "center": chosen.center,
                "scrolls": attempt,
                "clicked": False,
                "snapshot_id": snap.snapshot_id,
            }
            if then_click:
                click_res = actuate_screen_element(
                    chosen.id,
                    speed_factor=speed_factor,
                    offset_x=offset_x,
                    offset_y=offset_y,
                    allow_final_submit=allow_final_submit,
                )
                if not click_res.get("ok", False):
                    return {
                        **out,
                        "ok": False,
                        "halted_reason": click_res.get("halted_reason"),
                        "error": click_res.get("error"),
                    }
                out["clicked"] = True
                out["clicked_at"] = click_res.get("clicked_at")
            return out

        if attempt < limit:
            xlib_scroll(
                direction=dir_norm,  # type: ignore[arg-type]
                notches=step_notches,
                target_xy=target_xy if attempt == 0 else None,
                speed_factor=speed_factor,
            )
            time.sleep(wait_s)

    return {
        "ok": False,
        "action": "scroll_to_text",
        "scrolls": limit,
        "error": f"Target {targets} (exact={exact}) not found after {limit} `{dir_norm}` scrolls.",
    }


def execute_autonomous_goal_loop(
    goal: str,
    *,
    max_steps: int = 8,
    settle_ms: int = 1100,
    speed_factor: float = SETTINGS.default_speed_factor,
    min_box_confidence: float | None = None,
    allow_final_submit: bool = False,
    use_screen_dom: bool = True,
    include_final_map: bool = True,
    jev_client: JevClient = JEV_CLIENT,
    frame_provider=capture_native_pil,
) -> dict[str, Any]:
    """Run a local Hybrid (Screen DOM + JEV `choice + box`) autonomous loop."""
    conf_thresh = (
        min_box_confidence if min_box_confidence is not None else SETTINGS.jev_min_box_confidence
    )
    limit = max(1, min(15, int(max_steps)))
    wait_s = max(0.25, min(5.0, int(settle_ms) / 1000.0))

    t_epoch_start = time.time()
    t0 = time.perf_counter()
    recent_actions: list[str] = []
    clicked_points: list[tuple[int, int]] = []
    trace: list[dict[str, Any]] = []
    jev_calls = 0
    jev_ms = 0

    for sub_idx in range(limit):
        # Fast X11 pre-check: if an OS GTK file-save dialog is open, confirm it immediately
        try:
            open_wins = list_windows_data().get("windows") or []
        except Exception:
            open_wins = []
        if any(is_file_picker_window(w) for w in open_wins):
            save_res = confirm_save_dialog_impl(wait_for_dialog_ms=600, since_epoch=t_epoch_start)
            recent_actions.append(f"sub_step {sub_idx + 1}: confirmed OS file-save dialog (Return)")
            trace.append(
                {
                    "sub_step": sub_idx,
                    "decision": "auto_confirm_os_save_dialog",
                    "downloaded_files": save_res.get("downloaded_files", []),
                }
            )
            time.sleep(0.35)
            continue

        frame = frame_provider()
        dw, dh = frame.size
        dom_snap = extract_screen_dom(frame) if use_screen_dom else None
        dec = jev_client.decide_autonomous_step(
            frame,
            goal=goal,
            recent_actions=recent_actions[-6:],
            dom_elements=(dom_snap.elements if dom_snap is not None else None),
            rows_text=(dom_snap.rows_text if dom_snap is not None else ""),
            allow_final_submit=allow_final_submit,
        )
        step_api_calls = int(dec.get("l1_text_calls", 0)) + int(dec.get("l2_vision_calls", 0))
        jev_calls += max(1, step_api_calls)
        jev_ms += int(dec.get("jev_latency_ms", 0))

        if dec["safety"]["blocked"]:
            return {
                "ok": False,
                "action": "autonomous_goal",
                "halted_reason": "safety_verification_required",
                "error": (
                    "Halted: Gemini Decision 2 detected CAPTCHA, slider verification, or login wall "
                    f"(prob={dec['safety']['captcha_or_login_wall_prob']})."
                ),
                "jev_calls": jev_calls,
                "jev_total_ms": jev_ms,
                "sub_steps": trace,
                "downloaded_files": detect_recent_downloads(t_epoch_start),
                "duration_ms": round((time.perf_counter() - t0) * 1000),
            }

        choice = dec["decision"]
        t_info = dec.get("target")

        if choice == "goal_complete":
            trace.append(
                {
                    "sub_step": sub_idx,
                    "decision": "goal_complete",
                    "decision_confidence": dec["decision_confidence"],
                    "jev_latency_ms": dec["jev_latency_ms"],
                }
            )
            out_complete: dict[str, Any] = {
                "ok": True,
                "action": "autonomous_goal",
                "status": "goal_complete",
                "goal": goal,
                "jev_calls": jev_calls,
                "jev_total_ms": jev_ms,
                "sub_steps": trace,
                "downloaded_files": detect_recent_downloads(t_epoch_start),
                "duration_ms": round((time.perf_counter() - t0) * 1000),
            }
            if include_final_map and dom_snap is not None:
                out_complete["screen_map_rows"] = dom_snap.rows_text
            return out_complete

        if choice == "cannot_proceed":
            trace.append(
                {
                    "sub_step": sub_idx,
                    "decision": "cannot_proceed",
                    "decision_confidence": dec["decision_confidence"],
                }
            )
            return {
                "ok": False,
                "action": "autonomous_goal",
                "halted_reason": "cannot_proceed",
                "error": f"JEV determined no visible UI action can advance goal: `{goal}`",
                "jev_calls": jev_calls,
                "jev_total_ms": jev_ms,
                "sub_steps": trace,
                "downloaded_files": detect_recent_downloads(t_epoch_start),
                "duration_ms": round((time.perf_counter() - t0) * 1000),
            }

        if choice == "wait_loading":
            time.sleep(1.1)
            recent_actions.append(f"sub_step {sub_idx + 1}: waited 1.1s for page loading")
            trace.append({"sub_step": sub_idx, "decision": "wait_loading"})
            continue

        if choice == "scroll_down":
            xlib_scroll(
                direction="down",
                notches=7,
                target_xy=(round(dw * 0.55), round(dh * 0.58)),
                speed_factor=speed_factor,
            )
            time.sleep(0.55)
            recent_actions.append(f"sub_step {sub_idx + 1}: scrolled down 7 notches")
            trace.append({"sub_step": sub_idx, "decision": "scroll_down"})
            continue

        if choice in ("click_next_ui", "dismiss_popup", "confirm_save_dialog"):
            if not t_info or float(t_info.get("confidence", 0.0)) < (conf_thresh * 0.75):
                trace.append(
                    {
                        "sub_step": sub_idx,
                        "decision": choice,
                        "error": "Target box confidence too low",
                        "target": t_info,
                    }
                )
                return {
                    "ok": False,
                    "action": "autonomous_goal",
                    "halted_reason": "low_confidence",
                    "error": f"JEV chose `{choice}` but box confidence was too low ({t_info})",
                    "jev_calls": jev_calls,
                    "jev_total_ms": jev_ms,
                    "sub_steps": trace,
                    "downloaded_files": detect_recent_downloads(t_epoch_start),
                    "duration_ms": round((time.perf_counter() - t0) * 1000),
                }

            cx, cy = t_info["center"]["x"], t_info["center"]["y"]
            # Anti-repeat guard: if clicking the exact same ~22px spot for the 3rd time, scroll or finish
            near_repeats = sum(
                1 for px, py in clicked_points if ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5 <= 24.0
            )
            if near_repeats >= 2:
                trace.append(
                    {
                        "sub_step": sub_idx,
                        "decision": "anti_repeat_stop",
                        "repeated_center": {"x": cx, "y": cy},
                    }
                )
                break

            clicked_points.append((cx, cy))
            landing = sample_box_landing_point(t_info["pixel_box"], dw, dh)
            t_before_click = time.time()
            glide = xlib_glide(landing["x"], landing["y"], speed_factor=speed_factor)
            time.sleep(aim_settle_delay_s())
            xlib_button_click("left", 1)
            time.sleep(wait_s)

            # Check if clicking triggered an OS GTK file-save dialog
            dl_files: list[str] = []
            try:
                post_wins = list_windows_data().get("windows") or []
            except Exception:
                post_wins = []
            label_note = (
                f" [#{t_info['matched_element_id']} \"{t_info['matched_text']}\"]"
                if t_info.get("matched_text")
                else ""
            )
            if any(is_file_picker_window(w) for w in post_wins):
                sv = confirm_save_dialog_impl(
                    wait_for_dialog_ms=800, since_epoch=t_before_click
                )
                dl_files = sv.get("downloaded_files", [])
                recent_actions.append(
                    f"sub_step {sub_idx + 1}: {choice}{label_note} at ({landing['x']}, {landing['y']}) "
                    "and confirmed OS file-save dialog (file saved)"
                )
            else:
                dl_files = detect_recent_downloads(t_before_click)
                dl_note = f" (downloaded {len(dl_files)} file)" if dl_files else ""
                recent_actions.append(
                    f"sub_step {sub_idx + 1}: {choice}{label_note} at ({landing['x']}, {landing['y']}){dl_note}"
                )

            trace.append(
                {
                    "sub_step": sub_idx,
                    "decision": choice,
                    "matched_element_id": t_info.get("matched_element_id"),
                    "matched_text": t_info.get("matched_text"),
                    "clicked_at": glide["to"],
                    "box_confidence": t_info["confidence"],
                    "jev_latency_ms": dec["jev_latency_ms"],
                    "downloaded_files": dl_files,
                }
            )

    out_max: dict[str, Any] = {
        "ok": True,
        "action": "autonomous_goal",
        "status": "max_steps_reached",
        "goal": goal,
        "jev_calls": jev_calls,
        "jev_total_ms": jev_ms,
        "sub_steps": trace,
        "downloaded_files": detect_recent_downloads(t_epoch_start),
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }
    if include_final_map and use_screen_dom:
        try:
            out_max["screen_map_rows"] = extract_screen_dom(frame_provider()).rows_text
        except Exception:
            pass
    return out_max


def _action_kind_for_step(act: str) -> str:
    if act == "locate_and_fill":
        return "fill"
    if act == "locate_and_hover":
        return "hover"
    return "click"


def _inspect_targets_with_auto_heal(
    *,
    targets: list[dict[str, Any]],
    jev_client: GeminiDecisionClient,
    frame_provider,
    vis_thresh: float,
    conf_thresh: float,
    step_speed: float,
    max_heal_retries: int,
) -> tuple[Any, dict[str, Any], int, int, list[str]]:
    """Run RapidOCR L1 pure-text -> on-demand L2 15x15 visual grid with local System-1 auto-healing."""
    total_calls = 0
    total_ms = 0
    healed_actions: list[str] = []
    frame = None
    insp: dict[str, Any] = {}

    for attempt in range(max(0, max_heal_retries) + 1):
        frame = frame_provider()
        dw, dh = frame.size
        insp = jev_client.inspect_desktop_frame(
            frame,
            targets=targets,
            min_visible_prob=vis_thresh,
            min_box_confidence=conf_thresh,
        )
        step_calls = int(insp.get("l1_text_calls", 0)) + int(insp.get("l2_vision_calls", 0))
        total_calls += max(1, step_calls)
        total_ms += int(insp.get("jev_latency_ms", 0))

        if insp["safety"]["blocked"]:
            return frame, insp, total_calls, total_ms, healed_actions

        all_ready = all(
            bool((insp["targets"].get(t["id"]) or {}).get("actionable")) for t in targets
        )
        if all_ready or attempt >= max_heal_retries:
            return frame, insp, total_calls, total_ms, healed_actions

        ui_state = str(insp.get("ui_state") or "ready")
        popup_el = insp.get("popup_element")
        if ui_state == "popup_obstructing" and popup_el is not None:
            landing = sample_box_landing_point(popup_el.box, dw, dh)
            xlib_glide(landing["x"], landing["y"], speed_factor=step_speed)
            time.sleep(aim_settle_delay_s())
            xlib_button_click("left", 1)
            time.sleep(0.35)
            healed_actions.append(f"dismissed_popup:{popup_el.text}")
            continue

        if ui_state == "loading":
            time.sleep(1.1)
            healed_actions.append("waited_loading_1100ms")
            continue

        break

    return frame, insp, total_calls, total_ms, healed_actions


def execute_smart_flow(
    steps: list[dict[str, Any]],
    *,
    site: str | None = None,
    coordinate_space: CoordinateSpace = "auto",
    speed_factor: float = SETTINGS.default_speed_factor,
    min_visible_prob: float | None = None,
    min_box_confidence: float | None = None,
    allow_final_submit: bool = False,
    call_seq: int | None = None,
    jev_client: JevClient = JEV_CLIENT,
    site_memory: SiteMemoryStore = SITE_MEMORY,
    telemetry: TelemetryLogger = TELEMETRY,
    frame_provider=capture_native_pil,
) -> dict[str, Any]:
    """Execute a hybrid semantic (Gemini Decision 2) + physical human-kinematics UI workflow locally."""
    vis_thresh = (
        min_visible_prob if min_visible_prob is not None else SETTINGS.jev_min_visible_prob
    )
    conf_thresh = (
        min_box_confidence if min_box_confidence is not None else SETTINGS.jev_min_box_confidence
    )

    results: list[dict[str, Any]] = []
    t_flow = time.perf_counter()
    total_jev_calls = 0
    total_jev_ms = 0
    idx = 0
    n_steps = len(steps)

    while idx < n_steps:
        step = steps[idx]
        act = str(step.get("action", "")).strip()
        step_site = step.get("site") or site
        step_speed = float(step.get("speed_factor", speed_factor))
        step_space: CoordinateSpace = step.get("coordinate_space", coordinate_space)
        t_step = time.perf_counter()

        try:
            # 1) Safety check against accidental final "Publish" / "Pay" click
            if act in ("locate_and_click", "locate_and_fill") and not allow_final_submit:
                target_str = str(step.get("target", ""))
                if _is_guarded_submit_target(target_str):
                    r = {
                        "ok": False,
                        "action": act,
                        "halted_reason": "final_submit_guarded",
                        "error": (
                            f"Stopped before final submit/publish target `{target_str}` "
                            "(allow_final_submit=False). Ready for human confirmation."
                        ),
                    }
                    results.append({**r, "step_index": idx, "duration_ms": 0})
                    return {
                        "ok": False,
                        "halted_reason": "final_submit_guarded",
                        "completed_steps": idx,
                        "total_steps": n_steps,
                        "jev_calls": total_jev_calls,
                        "jev_total_ms": total_jev_ms,
                        "total_duration_ms": round((time.perf_counter() - t_flow) * 1000),
                        "error": r["error"],
                        "results": results,
                    }

            # 2) Multi-field single-screenshot JEV batching for consecutive static-form steps
            if _can_batch_on_same_screen(step):
                group_indices = [idx]
                j = idx + 1
                while j < n_steps and _can_batch_on_same_screen(steps[j]):
                    if not allow_final_submit and _is_guarded_submit_target(
                        str(steps[j].get("target", ""))
                    ):
                        break
                    group_indices.append(j)
                    j += 1

                if len(group_indices) > 1:
                    batch_targets = [
                        {
                            "id": f"grp_{k}",
                            "description": str(steps[g_i].get("target", "")),
                            "action_kind": _action_kind_for_step(str(steps[g_i].get("action", ""))),
                            "match_mode": str(steps[g_i].get("match_mode", "")),
                        }
                        for k, g_i in enumerate(group_indices)
                    ]
                    heal_budget = int(
                        step.get(
                            "auto_heal_retries",
                            0
                            if step.get("optional")
                            else jev_client.settings.smart_step_auto_heal_retries,
                        )
                    )
                    frame, insp, b_calls, b_ms, b_heals = _inspect_targets_with_auto_heal(
                        targets=batch_targets,
                        jev_client=jev_client,
                        frame_provider=frame_provider,
                        vis_thresh=vis_thresh,
                        conf_thresh=conf_thresh,
                        step_speed=step_speed,
                        max_heal_retries=heal_budget,
                    )
                    dw, dh = frame.size
                    total_jev_calls += b_calls
                    total_jev_ms += b_ms

                    if insp["safety"]["blocked"]:
                        err = (
                            "Halted: Gemini Decision 2 detected a CAPTCHA, slider verification, or login wall "
                            f"(prob={insp['safety']['captcha_or_login_wall_prob']}). Please complete manually."
                        )
                        return {
                            "ok": False,
                            "halted_reason": "safety_verification_required",
                            "completed_steps": idx,
                            "total_steps": n_steps,
                            "jev_calls": total_jev_calls,
                            "jev_total_ms": total_jev_ms,
                            "total_duration_ms": round((time.perf_counter() - t_flow) * 1000),
                            "error": err,
                            "results": results,
                        }

                    for k, g_i in enumerate(group_indices):
                        g_step = steps[g_i]
                        t_g = time.perf_counter()
                        t_desc = str(g_step.get("target", ""))
                        t_mem_id = str(g_step.get("target_id") or t_desc)
                        t_res = insp["targets"][f"grp_{k}"]

                        center, src_tag = _resolve_target_xy_with_memory(
                            t_res,
                            site=g_step.get("site") or site,
                            target_id=t_mem_id,
                            description=t_desc,
                            desktop_w=dw,
                            desktop_h=dh,
                            min_visible_prob=vis_thresh,
                            min_confidence=conf_thresh,
                            site_memory=site_memory,
                        )
                        if center is None:
                            err_shot = telemetry.save_error_snapshot(
                                capture_raw_jpeg_bytes, label=f"smart_step{g_i}"
                            )
                            fail_r = {
                                "ok": False,
                                "step_index": g_i,
                                "action": g_step.get("action"),
                                "error": src_tag,
                                "jev_target": t_res,
                                "duration_ms": round((time.perf_counter() - t_g) * 1000),
                            }
                            if err_shot:
                                fail_r["error_screenshot"] = err_shot
                            results.append(fail_r)
                            return {
                                "ok": False,
                                "halted_reason": "low_confidence_or_not_visible",
                                "completed_steps": g_i,
                                "total_steps": n_steps,
                                "jev_calls": total_jev_calls,
                                "jev_total_ms": total_jev_ms,
                                "total_duration_ms": round((time.perf_counter() - t_flow) * 1000),
                                "error": src_tag,
                                "results": results,
                            }

                        act_res = _actuate_located_step(
                            g_step,
                            center,
                            src_tag,
                            speed_factor,
                            site=g_step.get("site") or site,
                        )
                        act_res["step_index"] = g_i
                        act_res["batched_jev"] = True
                        act_res["duration_ms"] = round((time.perf_counter() - t_g) * 1000)
                        telemetry.record_event(
                            event="smart_step",
                            tool=f"run_smart_flow[{g_i}]:{g_step.get('action')}",
                            ok=bool(act_res.get("ok", True)),
                            duration_ms=act_res["duration_ms"],
                            params=g_step,
                            result=act_res,
                            error=act_res.get("error"),
                            call_seq=call_seq,
                        )
                        results.append(act_res)
                        time.sleep(saccade_step_pause_s())

                    idx = group_indices[-1] + 1
                    continue

            # 3) Individual semantic or deterministic step execution
            if act == "dismiss_popup":
                target_desc = str(
                    step.get(
                        "target",
                        "遮挡当前网页的弹窗关闭按钮(×)或我知道了/跳过/稍后提示按钮",
                    )
                )
                frame = frame_provider()
                dw, dh = frame.size
                insp = jev_client.inspect_desktop_frame(
                    frame,
                    targets=[{"id": "popup_btn", "description": target_desc}],
                    min_visible_prob=float(step.get("min_visible_prob", 0.60)),
                    min_box_confidence=conf_thresh,
                )
                total_jev_calls += 1
                total_jev_ms += int(insp.get("jev_latency_ms", 0))

                if insp["safety"]["blocked"]:
                    r = {
                        "ok": False,
                        "action": act,
                        "halted_reason": "safety_verification_required",
                        "error": (
                            "Halted: CAPTCHA or login wall detected "
                            f"(prob={insp['safety']['captcha_or_login_wall_prob']})."
                        ),
                    }
                else:
                    p_info = insp["targets"]["popup_btn"]
                    if p_info["actionable"]:
                        landing = (
                            sample_box_landing_point(p_info["pixel_box"], dw, dh)
                            if p_info.get("pixel_box")
                            else p_info["center"]
                        )
                        g = xlib_glide(
                            landing["x"],
                            landing["y"],
                            speed_factor=step_speed,
                        )
                        time.sleep(aim_settle_delay_s())
                        xlib_button_click("left", 1)
                        settle = max(100, min(3000, int(step.get("settle_ms", 350))))
                        time.sleep(settle / 1000.0)
                        r = {
                            "ok": True,
                            "action": act,
                            "dismissed": True,
                            "clicked_at": g["to"],
                            "confidence": p_info["confidence"],
                        }
                    else:
                        r = {
                            "ok": True,
                            "action": act,
                            "dismissed": False,
                            "visible_prob": p_info["visible_prob"],
                        }

            elif act == "wait_until":
                condition = str(step["condition"])
                timeout_ms = max(500, min(60000, int(step.get("timeout_ms", 12000))))
                poll_ms = max(300, min(5000, int(step.get("poll_ms", 900))))
                prob_thresh = float(step.get("min_prob", 0.65))
                deadline = time.monotonic() + (timeout_ms / 1000.0)
                matched_prob = 0.0
                satisfied = False
                safety_blocked = False

                while True:
                    frame = frame_provider()
                    insp = jev_client.inspect_desktop_frame(
                        frame,
                        checks={"cond": condition},
                        refine_low_confidence=False,
                    )
                    total_jev_calls += 1
                    total_jev_ms += int(insp.get("jev_latency_ms", 0))
                    if insp["safety"]["blocked"]:
                        safety_blocked = True
                        break
                    matched_prob = float(insp["checks"].get("cond", 0.0))
                    if matched_prob >= prob_thresh:
                        satisfied = True
                        break
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(poll_ms / 1000.0)

                if safety_blocked:
                    r = {
                        "ok": False,
                        "action": act,
                        "halted_reason": "safety_verification_required",
                        "error": "Halted during wait_until: CAPTCHA or login wall detected.",
                    }
                elif satisfied:
                    r = {
                        "ok": True,
                        "action": act,
                        "condition": condition,
                        "prob": matched_prob,
                    }
                else:
                    r = {
                        "ok": False,
                        "action": act,
                        "error": (
                            f"Timed out after {timeout_ms}ms waiting for `{condition}` "
                            f"(last prob={matched_prob:.2f})"
                        ),
                    }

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
                    frame_provider=frame_provider,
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
                    allow_final_submit=allow_final_submit,
                    frame_provider=frame_provider,
                )

            elif act in ("locate_and_click", "locate_and_fill", "locate_and_hover"):
                target_desc = str(step["target"])
                target_mem_id = str(step.get("target_id") or target_desc)
                heal_budget = int(
                    step.get(
                        "auto_heal_retries",
                        0
                        if step.get("optional")
                        else jev_client.settings.smart_step_auto_heal_retries,
                    )
                )
                frame, insp, s_calls, s_ms, s_heals = _inspect_targets_with_auto_heal(
                    targets=[
                        {
                            "id": "t0",
                            "description": target_desc,
                            "action_kind": _action_kind_for_step(act),
                            "match_mode": str(step.get("match_mode", "")),
                        }
                    ],
                    jev_client=jev_client,
                    frame_provider=frame_provider,
                    vis_thresh=vis_thresh,
                    conf_thresh=conf_thresh,
                    step_speed=step_speed,
                    max_heal_retries=heal_budget,
                )
                dw, dh = frame.size
                total_jev_calls += s_calls
                total_jev_ms += s_ms

                if insp["safety"]["blocked"]:
                    r = {
                        "ok": False,
                        "action": act,
                        "halted_reason": "safety_verification_required",
                        "error": (
                            "Halted: CAPTCHA, slider puzzle, or login wall detected "
                            f"(prob={insp['safety']['captcha_or_login_wall_prob']})."
                        ),
                    }
                else:
                    t_res = insp["targets"]["t0"]
                    matched_lbl = str(t_res.get("matched_text") or "")
                    if (
                        not allow_final_submit
                        and matched_lbl
                        and _is_guarded_submit_target(matched_lbl, box=t_res.get("pixel_box"))
                    ):
                        r = {
                            "ok": False,
                            "action": act,
                            "halted_reason": "final_submit_guarded",
                            "error": (
                                f"Stopped before final submit/publish OCR control `{matched_lbl}` "
                                "(allow_final_submit=False)."
                            ),
                        }
                    else:
                        center, src_tag = _resolve_target_xy_with_memory(
                            t_res,
                            site=step_site,
                            target_id=target_mem_id,
                            description=target_desc,
                            desktop_w=dw,
                            desktop_h=dh,
                            min_visible_prob=vis_thresh,
                            min_confidence=conf_thresh,
                            site_memory=site_memory,
                        )
                        if center is None:
                            r = {
                                "ok": False,
                                "action": act,
                                "halted_reason": "low_confidence_or_not_visible",
                                "error": src_tag,
                                "jev_target": t_res,
                            }
                        else:
                            r = _actuate_located_step(
                                step,
                                center,
                                src_tag,
                                speed_factor,
                                site=step_site,
                            )
                            r["jev_latency_ms"] = insp["jev_latency_ms"]
                            r["confidence"] = t_res["confidence"]
                            r["decision_tier"] = t_res.get("tier", "L1_text")
                            if t_res.get("matched_element_id") is not None:
                                r["matched_element_id"] = t_res["matched_element_id"]
                                r["matched_text"] = matched_lbl
                            if s_heals:
                                r["auto_healed"] = s_heals

            elif act in ("autonomous_goal", "autopilot"):
                r = execute_autonomous_goal_loop(
                    goal=str(step["goal"]),
                    max_steps=int(step.get("max_steps", 8)),
                    settle_ms=int(step.get("settle_ms", 1100)),
                    speed_factor=step_speed,
                    min_box_confidence=conf_thresh,
                    allow_final_submit=allow_final_submit,
                    use_screen_dom=bool(step.get("use_screen_dom", True)),
                    include_final_map=bool(step.get("include_final_map", True)),
                    jev_client=jev_client,
                    frame_provider=frame_provider,
                )
                total_jev_calls += int(r.get("jev_calls", 0))
                total_jev_ms += int(r.get("jev_total_ms", 0))

            elif act == "extract_screen_map":
                frame = frame_provider()
                snap = extract_screen_dom(
                    frame,
                    detail=step.get("detail", "standard"),
                    region=step.get("region"),
                )
                r = format_screen_map_payload(
                    snap,
                    query_filter=step.get("query_filter"),
                    include_boxes=bool(step.get("include_boxes", False)),
                    include_hint=False,
                )
                r["action"] = "extract_screen_map"
                if step.get("label"):
                    r["label"] = str(step["label"])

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
                    site=step_site,
                    then_select_file=step.get("then_select_file"),
                    then_confirm_save=step.get("then_confirm_save"),
                    allow_final_submit=allow_final_submit,
                )

            elif act == "confirm_save_dialog":
                r = confirm_save_dialog_impl(
                    wait_for_dialog_ms=int(step.get("wait_for_dialog_ms", 2000)),
                )

            elif act == "activate_window":
                r = activate_window_impl(
                    window_id=step.get("window_id"),
                    title=step.get("title"),
                    wm_class=step.get("wm_class"),
                )
            elif act == "open_chrome_tabs":
                r = open_chrome_tabs_impl(
                    urls=step.get("urls", []),
                    activate=bool(step.get("activate", True)),
                    wait_ms=int(step.get("wait_ms", 1200)),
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
            elif act == "move_mouse":
                tx, ty = resolve_xy(step["x"], step["y"], step_space)
                g = xlib_glide(tx, ty, speed_factor=step_speed)
                r = {"ok": True, "action": "move_mouse", **g}
            elif act == "click":
                tx, ty = resolve_xy(step["x"], step["y"], step_space)
                if not step.get("exact_pixel", False):
                    sw, sh = screen_size()
                    tx, ty = jitter_target_point(tx, ty, sw, sh)
                g = xlib_glide(tx, ty, speed_factor=step_speed)
                time.sleep(aim_settle_delay_s())
                xlib_button_click(
                    button=str(step.get("button", "left")),
                    clicks=int(step.get("clicks", 1)),
                )
                r = {"ok": True, "action": "click", "clicked_at": g["to"]}
            elif act == "drag":
                sx, sy = resolve_xy(step["start_x"], step["start_y"], step_space)
                ex, ey = resolve_xy(step["end_x"], step["end_y"], step_space)
                r = xlib_drag(sx, sy, ex, ey, speed_factor=step_speed)
            elif act == "scroll":
                notches = max(1, min(40, int(step.get("notches", 5))))
                txy = (
                    resolve_xy(step["x"], step["y"], step_space)
                    if (step.get("x") is not None and step.get("y") is not None)
                    else None
                )
                r = xlib_scroll(
                    direction=step.get("direction", "down"),
                    notches=notches,
                    target_xy=txy,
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
                    site=step_site,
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
                r = {"ok": False, "action": act, "error": f"Unknown smart_flow action: {act}"}

        except FailSafeTriggeredError as exc:
            r = {
                "ok": False,
                "action": act,
                "halted_reason": "physical_failsafe",
                "error": str(exc),
            }
        except Exception as exc:
            r = {"ok": False, "action": act, "error": str(exc)}

        step_dur_ms = round((time.perf_counter() - t_step) * 1000)
        r["step_index"] = idx
        r.setdefault("duration_ms", step_dur_ms)
        step_ok = bool(r.get("ok", True))

        err_shot: str | None = None
        if not step_ok:
            err_shot = telemetry.save_error_snapshot(
                capture_raw_jpeg_bytes, label=f"smart_step{idx}_{act or 'unknown'}"
            )
            if err_shot:
                r["error_screenshot"] = err_shot

        telemetry.record_event(
            event="smart_step",
            tool=f"run_smart_flow[{idx}]:{act or 'unknown'}",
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
            is_optional = bool(step.get("optional", False))
            hard_halt = r.get("halted_reason") in (
                "safety_verification_required",
                "physical_failsafe",
                "final_submit_guarded",
            )
            if is_optional and not hard_halt:
                r["optional_skipped"] = True
                idx += 1
                continue
            return {
                "ok": False,
                "halted_reason": r.get("halted_reason", "step_failed"),
                "completed_steps": idx,
                "total_steps": n_steps,
                "failed_step_index": idx,
                "jev_calls": total_jev_calls,
                "jev_total_ms": total_jev_ms,
                "total_duration_ms": round((time.perf_counter() - t_flow) * 1000),
                "error": r.get("error"),
                "results": results,
            }

        if idx < n_steps - 1:
            time.sleep(saccade_step_pause_s())
        idx += 1

    return {
        "ok": True,
        "completed_steps": n_steps,
        "total_steps": n_steps,
        "jev_calls": total_jev_calls,
        "jev_total_ms": total_jev_ms,
        "total_duration_ms": round((time.perf_counter() - t_flow) * 1000),
        "results": results,
    }
