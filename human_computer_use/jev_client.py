"""TypeSafe JEV (System One) multimodal vision client, auto-zoom refinement, and Site Memory."""

from __future__ import annotations

import io
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx2
import mss
from PIL import Image as PILImage

from .config import SETTINGS, Settings, resolve_typesafe_api_key
from .logger import TELEMETRY, TelemetryLogger

JEV_MIN_SIDE = 280
JEV_MAX_SIDE = 1568


class JevConfigError(RuntimeError):
    """Raised when TYPESAFE_API_KEY is missing."""


class JevApiError(RuntimeError):
    """Raised when TypeSafe /v1/systemone returns an HTTP or schema error."""


@dataclass(frozen=True)
class PreparedJevImage:
    jpeg_bytes: bytes
    sent_width: int
    sent_height: int
    active_width: int
    active_height: int


def capture_native_pil() -> PILImage.Image:
    """Capture the full native X11 desktop as an in-memory RGB PIL Image."""
    from .x11_driver import get_active_display, get_display

    get_display()
    with mss.MSS(display=get_active_display()) as sct:
        mon = sct.monitors[0]
        raw = sct.grab(mon)
        return PILImage.frombytes("RGB", raw.size, raw.rgb)


def prepare_pil_for_jev(
    pil_img: PILImage.Image,
    max_side: int = JEV_MAX_SIDE,
    min_side: int = JEV_MIN_SIDE,
    quality: int = 82,
) -> PreparedJevImage:
    """Resize/pad an RGB image to satisfy TypeSafe JEV's strict [280..1568] pixel bounds.

    Returns both `sent_width/height` and `active_width/height` (before any bottom/right
    minimum-size padding) so normalized [0..1] box edges always map back accurately.
    """
    rgb = pil_img.convert("RGB")
    w, h = rgb.size
    max_side = max(min_side, min(JEV_MAX_SIDE, int(max_side)))

    scale = min(1.0, max_side / max(1, w), max_side / max(1, h))
    if scale < 1.0:
        active_w = max(1, round(w * scale))
        active_h = max(1, round(h * scale))
        rgb = rgb.resize((active_w, active_h), PILImage.Resampling.BILINEAR)
    else:
        active_w, active_h = w, h

    sent_w = max(min_side, active_w)
    sent_h = max(min_side, active_h)
    if sent_w != active_w or sent_h != active_h:
        padded = PILImage.new("RGB", (sent_w, sent_h), (24, 24, 24))
        padded.paste(rgb, (0, 0))
        rgb = padded

    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=max(40, min(95, quality)), progressive=False)
    return PreparedJevImage(
        jpeg_bytes=buf.getvalue(),
        sent_width=sent_w,
        sent_height=sent_h,
        active_width=active_w,
        active_height=active_h,
    )


def map_normalized_box_to_pixels(
    box: dict[str, float],
    prepared: PreparedJevImage,
    origin_x: int,
    origin_y: int,
    region_w: int,
    region_h: int,
    desktop_w: int,
    desktop_h: int,
) -> dict[str, Any]:
    """Convert JEV normalized [top, bottom, left, right] edges into native desktop pixels."""
    # Undo any bottom/right minimum-size padding if the image was < 280px
    x_pad_factor = prepared.sent_width / max(1, prepared.active_width)
    y_pad_factor = prepared.sent_height / max(1, prepared.active_height)

    left_f = max(0.0, min(1.0, float(box["left"]) * x_pad_factor))
    right_f = max(left_f, min(1.0, float(box["right"]) * x_pad_factor))
    top_f = max(0.0, min(1.0, float(box["top"]) * y_pad_factor))
    bottom_f = max(top_f, min(1.0, float(box["bottom"]) * y_pad_factor))

    px_left = round(origin_x + left_f * region_w)
    px_right = round(origin_x + right_f * region_w)
    px_top = round(origin_y + top_f * region_h)
    px_bottom = round(origin_y + bottom_f * region_h)

    cx = max(3, min(desktop_w - 3, round((px_left + px_right) / 2)))
    cy = max(3, min(desktop_h - 3, round((px_top + px_bottom) / 2)))

    return {
        "center": {"x": cx, "y": cy},
        "pixel_box": {
            "left": max(0, px_left),
            "top": max(0, px_top),
            "right": min(desktop_w, px_right),
            "bottom": min(desktop_h, px_bottom),
        },
        "normalized_box": {
            "left": round((origin_x + left_f * region_w) / max(1, desktop_w), 5),
            "top": round((origin_y + top_f * region_h) / max(1, desktop_h), 5),
            "right": round((origin_x + right_f * region_w) / max(1, desktop_w), 5),
            "bottom": round((origin_y + bottom_f * region_h) / max(1, desktop_h), 5),
        },
    }


def compute_zoom_crop_window(
    desktop_w: int,
    desktop_h: int,
    pixel_box: dict[str, int],
    min_crop: int = 560,
    max_crop: int = 1240,
    expand_factor: float = 3.2,
) -> tuple[int, int, int, int]:
    """Compute a native-resolution crop window (x0, y0, x1, y1) around a coarse box."""
    bw = max(20, pixel_box["right"] - pixel_box["left"])
    bh = max(20, pixel_box["bottom"] - pixel_box["top"])
    cx = (pixel_box["left"] + pixel_box["right"]) // 2
    cy = (pixel_box["top"] + pixel_box["bottom"]) // 2

    cw = min(desktop_w, max(min_crop, min(max_crop, round(bw * expand_factor))))
    ch = min(desktop_h, max(min_crop, min(max_crop, round(bh * expand_factor))))

    x0 = max(0, min(desktop_w - cw, cx - cw // 2))
    y0 = max(0, min(desktop_h - ch, cy - ch // 2))
    return x0, y0, x0 + cw, y0 + ch


class SiteMemoryStore:
    """Lightweight persistent JSON cache of verified desktop coordinates per platform/site."""

    def __init__(self, path: Path = SETTINGS.site_memory_path) -> None:
        self.path = path

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _make_key(site: str, target_id: str, desktop_w: int, desktop_h: int) -> str:
        return f"{site.strip().lower()}::{target_id.strip()}::{desktop_w}x{desktop_h}"

    def lookup(
        self,
        site: str,
        target_id: str,
        desktop_w: int,
        desktop_h: int,
    ) -> dict[str, Any] | None:
        if not site or not target_id:
            return None
        data = self._load()
        return data.get(self._make_key(site, target_id, desktop_w, desktop_h))

    def remember(
        self,
        *,
        site: str,
        target_id: str,
        description: str,
        desktop_w: int,
        desktop_h: int,
        center: dict[str, int],
        pixel_box: dict[str, int],
        confidence: float,
    ) -> None:
        if not site or not target_id:
            return
        data = self._load()
        k = self._make_key(site, target_id, desktop_w, desktop_h)
        prev_hits = int((data.get(k) or {}).get("hits", 0))
        data[k] = {
            "site": site,
            "target_id": target_id,
            "description": description,
            "resolution": f"{desktop_w}x{desktop_h}",
            "center": center,
            "pixel_box": pixel_box,
            "last_confidence": round(confidence, 4),
            "hits": prev_hits + 1,
            "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self._save(data)


class JevClient:
    """High-speed TypeSafe JEV (`/v1/systemone`) multimodal client with connection pooling."""

    def __init__(
        self,
        settings: Settings = SETTINGS,
        telemetry: TelemetryLogger = TELEMETRY,
        http_client: httpx2.Client | None = None,
    ) -> None:
        self.settings = settings
        self.telemetry = telemetry
        self._http = http_client or httpx2.Client(timeout=self.settings.jev_timeout_sec)

    def _require_api_key(self) -> str:
        key = resolve_typesafe_api_key(self.settings.project_root / ".env")
        if not key:
            raise JevConfigError(
                "TYPESAFE_API_KEY is not configured. Please paste `TYPESAFE_API_KEY=<your_key>` "
                f"into {self.settings.project_root / '.env'} (no restart needed)."
            )
        return key

    def query_system_one(
        self,
        *,
        state: Any,
        questions: dict[str, dict[str, Any]],
        assets: dict[str, dict[str, Any]] | None = None,
        file_parts: dict[str, bytes] | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Send a single parallel fan-out request to POST /v1/systemone."""
        api_key = self._require_api_key()
        chosen_model = model or self.settings.typesafe_model
        url = f"{self.settings.typesafe_base_url}/v1/systemone"

        uses_images = bool(assets) or any(q.get("type") == "box" for q in questions.values())
        headers: dict[str, str] = {"Authorization": f"Bearer {api_key}"}
        if uses_images:
            headers["TypeSafe-Danger-Zone-Images"] = "true"

        body: dict[str, Any] = {
            "model": chosen_model,
            "state": state,
            "questions": questions,
        }
        if assets:
            body["assets"] = assets

        t0 = time.perf_counter()
        last_err: Exception | None = None

        for attempt in range(3):
            try:
                if file_parts:
                    json_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    multipart_files: list[tuple[str, tuple[str | None, bytes, str]]] = [
                        ("request", (None, json_bytes, "application/json")),
                    ]
                    for part_name, img_bytes in file_parts.items():
                        multipart_files.append(
                            (part_name, (f"{part_name}.jpg", img_bytes, "image/jpeg"))
                        )
                    resp = self._http.post(url, headers=headers, files=multipart_files)
                else:
                    resp = self._http.post(url, headers=headers, json=body)

                if resp.status_code == 429 and attempt < 2:
                    retry_after = float(resp.headers.get("retry-after", "0.6") or "0.6")
                    time.sleep(min(4.0, max(0.25, retry_after)))
                    continue

                dur_ms = round((time.perf_counter() - t0) * 1000)
                if resp.status_code >= 400:
                    err_text = resp.text[:400]
                    self.telemetry.record_event(
                        event="jev_api",
                        tool="jev_systemone",
                        ok=False,
                        duration_ms=dur_ms,
                        params={"model": chosen_model, "question_count": len(questions)},
                        error=f"HTTP {resp.status_code}: {err_text}",
                    )
                    raise JevApiError(
                        f"TypeSafe /v1/systemone returned HTTP {resp.status_code}: {err_text}"
                    )

                data = resp.json()
                data["_latency_ms"] = dur_ms
                self.telemetry.record_event(
                    event="jev_api",
                    tool="jev_systemone",
                    ok=True,
                    duration_ms=dur_ms,
                    params={
                        "model": chosen_model,
                        "question_count": len(questions),
                        "with_image": uses_images,
                    },
                    result={
                        "returned_model": data.get("model"),
                        "usage": data.get("usage"),
                        "latency_ms": dur_ms,
                    },
                )
                return data
            except (JevConfigError, JevApiError):
                raise
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    time.sleep(0.3 * (attempt + 1))
                    continue

        raise JevApiError(f"Failed to call TypeSafe /v1/systemone: {last_err}")

    def inspect_desktop_frame(
        self,
        pil_img: PILImage.Image,
        *,
        targets: list[dict[str, str]] | None = None,
        checks: dict[str, str] | None = None,
        choices: dict[str, dict[str, Any]] | None = None,
        include_safety_check: bool = True,
        refine_low_confidence: bool = True,
        min_visible_prob: float | None = None,
        min_box_confidence: float | None = None,
        semantic_synonyms: bool = True,
    ) -> dict[str, Any]:
        """Evaluate multiple UI targets, yes/no checks, and choices on one desktop frame in parallel.

        For each target `{"id": "...", "description": "..."}`, pairs a `noul` existence
        question with a `box` bounding-box question in a single `/v1/systemone` call,
        and optionally runs a second-pass native crop zoom refinement if confidence is moderate.
        When `semantic_synonyms=True` (default), matches functionally equivalent UI labels
        (e.g. `笔记数据` <-> `内容分析` / `作品数据`, `导出数据` <-> `下载表格`).
        """
        desktop_w, desktop_h = pil_img.size
        vis_thresh = (
            min_visible_prob
            if min_visible_prob is not None
            else self.settings.jev_min_visible_prob
        )
        conf_thresh = (
            min_box_confidence
            if min_box_confidence is not None
            else self.settings.jev_min_box_confidence
        )

        prepared = prepare_pil_for_jev(pil_img)
        screen_ref = f"scr-{uuid.uuid4().hex[:8]}"
        part_name = "screen_jpg"

        questions: dict[str, dict[str, Any]] = {}
        norm_targets: list[dict[str, str]] = []

        for idx, raw_t in enumerate(targets or []):
            tid = str(raw_t.get("id") or f"target_{idx}").strip()
            desc = str(raw_t.get("description") or tid).strip()
            strict_flag = str(raw_t.get("match_mode", "")).lower() == "strict"
            use_semantic = semantic_synonyms and not strict_flag
            norm_targets.append({"id": tid, "description": desc})

            if use_semantic:
                questions[f"t{idx}_vis"] = {
                    "type": "noul",
                    "instructions": (
                        f"In `screen`, is there a visible, clickable UI control that matches "
                        f"or serves the same functional intent as `{desc}` (including close "
                        f"platform synonyms or equivalent labels, such as 导出数据/下载表格/导出Excel, "
                        f"or 笔记数据/内容分析/作品数据/视频数据/单篇视频)?"
                    ),
                }
                questions[f"t{idx}_box"] = {
                    "type": "box",
                    "instructions": (
                        f"the visible UI control in `screen` that matches or serves the same "
                        f"functional intent as `{desc}`"
                    ),
                }
            else:
                questions[f"t{idx}_vis"] = {
                    "type": "noul",
                    "instructions": f"Is `{desc}` currently visible and actionable in `screen`?",
                }
                questions[f"t{idx}_box"] = {
                    "type": "box",
                    "instructions": f"{desc} in `screen`",
                }

        for chk_id, chk_instr in (checks or {}).items():
            text = chk_instr if "`screen`" in chk_instr else f"{chk_instr} (in `screen`)"
            questions[f"chk_{chk_id}"] = {"type": "noul", "instructions": text}

        for ch_id, ch_spec in (choices or {}).items():
            instr = str(ch_spec.get("instructions", "Select the matching option in `screen`."))
            if "`screen`" not in instr:
                instr = f"{instr} (in `screen`)"
            questions[f"choice_{ch_id}"] = {
                "type": "choice",
                "instructions": instr,
                "criteria": ch_spec["criteria"],
            }

        if include_safety_check:
            questions["__safety_wall"] = {
                "type": "noul",
                "instructions": (
                    "Is there a CAPTCHA puzzle, slider verification challenge, SMS verification "
                    "modal, or QR-code login wall blocking the main interface in `screen`?"
                ),
            }

        if not questions:
            return {
                "ok": True,
                "desktop_size": {"width": desktop_w, "height": desktop_h},
                "targets": {},
                "checks": {},
                "choices": {},
                "safety": {"blocked": False, "prob": 0.0},
                "jev_latency_ms": 0,
            }

        raw_resp = self.query_system_one(
            state={"screen": screen_ref},
            assets={screen_ref: {"type": "image", "part": part_name}},
            file_parts={part_name: prepared.jpeg_bytes},
            questions=questions,
        )
        answers = raw_resp.get("answers") or {}
        total_jev_ms = int(raw_resp.get("_latency_ms", 0))

        # Parse targets & run optional Pass-2 native zoom crop refinement if needed
        parsed_targets: dict[str, Any] = {}
        for idx, tinfo in enumerate(norm_targets):
            tid = tinfo["id"]
            desc = tinfo["description"]
            vis_prob = float((answers.get(f"t{idx}_vis") or {}).get("noul", 0.0))
            box_ans = answers.get(f"t{idx}_box") or {}
            raw_box = box_ans.get("box") or {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}
            conf = float(box_ans.get("confidence", 0.0))

            mapped = map_normalized_box_to_pixels(
                raw_box,
                prepared,
                origin_x=0,
                origin_y=0,
                region_w=desktop_w,
                region_h=desktop_h,
                desktop_w=desktop_w,
                desktop_h=desktop_h,
            )
            refined = False

            if (
                refine_low_confidence
                and vis_prob >= vis_thresh
                and 0.25 <= conf < self.settings.jev_refine_below_confidence
            ):
                x0, y0, x1, y1 = compute_zoom_crop_window(
                    desktop_w, desktop_h, mapped["pixel_box"]
                )
                crop_pil = pil_img.crop((x0, y0, x1, y1))
                crop_prep = prepare_pil_for_jev(crop_pil)
                crop_ref = f"crop-{uuid.uuid4().hex[:8]}"
                try:
                    crop_resp = self.query_system_one(
                        state={"crop": crop_ref},
                        assets={crop_ref: {"type": "image", "part": "crop_jpg"}},
                        file_parts={"crop_jpg": crop_prep.jpeg_bytes},
                        questions={
                            "zoom_box": {
                                "type": "box",
                                "instructions": f"{desc} in `crop`",
                            }
                        },
                    )
                    total_jev_ms += int(crop_resp.get("_latency_ms", 0))
                    z_ans = (crop_resp.get("answers") or {}).get("zoom_box") or {}
                    z_conf = float(z_ans.get("confidence", 0.0))
                    if z_ans.get("box") and z_conf >= conf:
                        mapped = map_normalized_box_to_pixels(
                            z_ans["box"],
                            crop_prep,
                            origin_x=x0,
                            origin_y=y0,
                            region_w=(x1 - x0),
                            region_h=(y1 - y0),
                            desktop_w=desktop_w,
                            desktop_h=desktop_h,
                        )
                        conf = z_conf
                        refined = True
                except Exception as exc:
                    self.telemetry.warning("Pass-2 zoom refinement skipped for %s: %s", tid, exc)

            is_ready = (vis_prob >= vis_thresh) and (conf >= conf_thresh)
            parsed_targets[tid] = {
                "id": tid,
                "description": desc,
                "visible": vis_prob >= vis_thresh,
                "visible_prob": round(vis_prob, 4),
                "confidence": round(conf, 4),
                "actionable": is_ready,
                "refined_zoom": refined,
                **mapped,
            }

        parsed_checks: dict[str, float] = {}
        for chk_id in (checks or {}):
            parsed_checks[chk_id] = round(
                float((answers.get(f"chk_{chk_id}") or {}).get("noul", 0.0)), 4
            )

        parsed_choices: dict[str, Any] = {}
        for ch_id in (choices or {}):
            c_ans = answers.get(f"choice_{ch_id}") or {}
            parsed_choices[ch_id] = {
                "choice": c_ans.get("choice"),
                "confidence": round(float(c_ans.get("confidence", 0.0)), 4),
                "probabilities": c_ans.get("probabilities"),
            }

        safety_prob = float((answers.get("__safety_wall") or {}).get("noul", 0.0))
        safety_blocked = include_safety_check and (safety_prob >= self.settings.jev_safety_halt_prob)

        return {
            "ok": True,
            "model": raw_resp.get("model"),
            "jev_latency_ms": total_jev_ms,
            "usage": raw_resp.get("usage"),
            "desktop_size": {"width": desktop_w, "height": desktop_h},
            "sent_image_size": {
                "width": prepared.sent_width,
                "height": prepared.sent_height,
                "bytes": len(prepared.jpeg_bytes),
            },
            "safety": {
                "blocked": safety_blocked,
                "captcha_or_login_wall_prob": round(safety_prob, 4),
            },
            "targets": parsed_targets,
            "checks": parsed_checks,
            "choices": parsed_choices,
        }

    def select_element_from_dom(
        self,
        elements: list[Any],
        *,
        target_description: str,
        min_confidence: float = 0.58,
    ) -> dict[str, Any] | None:
        """Use ultra-fast text-only JEV `choice` (~150-280ms, zero image upload) to match a
        semantic target description against extracted Screen DOM elements.

        Returns `{"element": el, "confidence": float, "jev_latency_ms": int}` or `None` if
        JEV determines none of the text elements match (e.g. unlabeled icon or empty input box).
        """
        if not elements:
            return None

        # Cap to 220 options so total criteria stay well below TypeSafe's 255-option choice limit
        capped = elements[:220]
        by_key: dict[str, Any] = {}
        criteria: dict[str, str] = {}
        for el in capped:
            key = f"el_{el.id}"
            by_key[key] = el
            criteria[key] = (
                f"UI element #{el.id}: text=\"{el.text}\" at ({el.center['x']}, {el.center['y']})"
            )
        criteria["__none__"] = (
            "None of the listed text labels match the requested target (for example, the target "
            "is an empty input area without matching label text, a blank canvas, or an unlabeled icon)."
        )

        resp = self.query_system_one(
            state={
                "target_to_click": target_description,
                "element_count": len(capped),
            },
            questions={
                "pick": {
                    "type": "choice",
                    "instructions": (
                        "Which UI element in `criteria` best matches or serves the exact same "
                        "functional intent as `target_to_click` (including close platform synonyms "
                        "like 导出数据/下载表格 or 笔记数据/内容分析/作品数据)? Select `__none__` if no "
                        "listed text label is the actual clickable target."
                    ),
                    "criteria": criteria,
                }
            },
        )
        ans = (resp.get("answers") or {}).get("pick") or {}
        chosen_key = str(ans.get("choice") or "__none__")
        conf = float(ans.get("confidence", 0.0))
        if chosen_key == "__none__" or chosen_key not in by_key or conf < min_confidence:
            return None

        return {
            "element": by_key[chosen_key],
            "confidence": round(conf, 4),
            "jev_latency_ms": int(resp.get("_latency_ms", 0)),
        }

    def decide_autonomous_step(
        self,
        pil_img: PILImage.Image,
        *,
        goal: str,
        recent_actions: list[str] | None = None,
        dom_elements: list[Any] | None = None,
        allow_final_submit: bool = False,
        refine_low_confidence: bool = True,
    ) -> dict[str, Any]:
        """System-One autonomous UI router: decides the next UI action AND locates its box in 1 pass."""
        desktop_w, desktop_h = pil_img.size
        prepared = prepare_pil_for_jev(pil_img)
        screen_ref = f"scr-{uuid.uuid4().hex[:8]}"
        part_name = "screen_jpg"

        submit_rule = (
            ""
            if allow_final_submit
            else " NEVER choose to click irreversible '发布/立即发布/确认支付/删除' buttons."
        )
        next_box_prompt = (
            f"the single best visible menu item, tab, filter, or button in `screen` to click "
            f"next in order to advance `goal` (without repeating `recent_actions`).{submit_rule}"
        )

        questions: dict[str, dict[str, Any]] = {
            "__safety_wall": {
                "type": "noul",
                "instructions": (
                    "Is there a CAPTCHA puzzle, slider verification challenge, SMS verification "
                    "modal, or QR-code login wall blocking the main interface in `screen`?"
                ),
            },
            "decision": {
                "type": "choice",
                "instructions": (
                    "Inspect `screen`, `goal`, and `recent_actions`. What is the single best "
                    f"immediate UI action to take right now?{submit_rule}"
                ),
                "criteria": {
                    "goal_complete": (
                        "The objective in `goal` is ALREADY satisfied on `screen` (for example, "
                        "the target data table/view is clearly visible and no further click is "
                        "required, OR the export/download click & save confirmation already "
                        "happened in `recent_actions`)."
                    ),
                    "confirm_save_dialog": (
                        "An OS file-save dialog (e.g. dark GTK '所有文件' window with blue '保存(S)' "
                        "button) or an export confirmation modal ('确定'/'确认导出') is currently "
                        "open on `screen` and needs confirmation."
                    ),
                    "dismiss_popup": (
                        "An unsolicited modal popup, onboarding tour tooltip, announcement, or "
                        "floating overlay is obstructing the interface in `screen` and must be closed."
                    ),
                    "click_next_ui": (
                        "Need to click a visible menu item, sidebar section, sub-tab, or button "
                        "on `screen` (such as 数据中心, 数据看板, 内容分析, 作品数据, 视频数据, 单篇视频, "
                        "导出数据, 下载表格, etc.) to progress toward `goal`."
                    ),
                    "scroll_down": (
                        "Already on the relevant page for `goal`, but the target table, list, or "
                        "button is likely further down below the visible viewport."
                    ),
                    "wait_loading": (
                        "The page in `screen` is visibly mid-load (spinner, blank transition, or "
                        "skeleton screen) and needs a moment to finish rendering."
                    ),
                    "cannot_proceed": (
                        "Stuck on an unrelated error page, logged-out screen, or no visible action "
                        "on `screen` can advance `goal`."
                    ),
                },
            },
            "next_ui_box": {
                "type": "box",
                "instructions": next_box_prompt,
            },
            "popup_close_box": {
                "type": "box",
                "instructions": (
                    "the close button (×), '我知道了', '跳过', or dismiss button of the obstructing "
                    "popup/overlay in `screen`"
                ),
            },
            "confirm_box": {
                "type": "box",
                "instructions": (
                    "the primary save or confirm button ('保存(S)', '保存', '确定', '确认导出', 'Save') "
                    "of the open dialog in `screen`"
                ),
            },
        }

        dom_by_key: dict[str, Any] = {}
        if dom_elements:
            dom_criteria: dict[str, str] = {}
            for el in dom_elements[:200]:
                k = f"el_{el.id}"
                dom_by_key[k] = el
                dom_criteria[k] = f"#{el.id} \"{el.text}\" @({el.center['x']},{el.center['y']})"
            dom_criteria["__vision_box__"] = (
                "Target is an unlabeled icon (e.g. × / +) or not in the OCR text list; use vision box."
            )
            questions["dom_pick"] = {
                "type": "choice",
                "instructions": (
                    "If `decision` clicks a UI control or dialog button, which OCR text element "
                    f"should be clicked to advance `goal` (without repeating `recent_actions`)?{submit_rule}"
                ),
                "criteria": dom_criteria,
            }

        state_obj: dict[str, Any] = {
            "screen": screen_ref,
            "goal": goal,
            "recent_actions": recent_actions or [],
        }

        raw_resp = self.query_system_one(
            state=state_obj,
            assets={screen_ref: {"type": "image", "part": part_name}},
            file_parts={part_name: prepared.jpeg_bytes},
            questions=questions,
        )
        answers = raw_resp.get("answers") or {}
        total_jev_ms = int(raw_resp.get("_latency_ms", 0))

        safety_prob = float((answers.get("__safety_wall") or {}).get("noul", 0.0))
        safety_blocked = safety_prob >= self.settings.jev_safety_halt_prob

        dec_ans = answers.get("decision") or {}
        action_choice = str(dec_ans.get("choice") or "cannot_proceed")
        choice_conf = float(dec_ans.get("confidence", 0.0))
        choice_probs = dec_ans.get("probabilities") or {}

        box_key_map = {
            "click_next_ui": ("next_ui_box", next_box_prompt),
            "dismiss_popup": (
                "popup_close_box",
                "the close button (×) or dismiss button of the popup in `crop`",
            ),
            "confirm_save_dialog": (
                "confirm_box",
                "the primary save or confirm button ('保存(S)'/'保存'/'确定') in `crop`",
            ),
        }

        target_info: dict[str, Any] | None = None
        if action_choice in box_key_map:
            # Prefer exact pixel-accurate RapidOCR element box when dom_pick matched confidently!
            dom_ans = answers.get("dom_pick") or {}
            dom_key = str(dom_ans.get("choice") or "")
            dom_conf = float(dom_ans.get("confidence", 0.0))
            if dom_key in dom_by_key and dom_conf >= 0.58:
                matched_el = dom_by_key[dom_key]
                target_info = {
                    "confidence": round(dom_conf, 4),
                    "refined_zoom": False,
                    "matched_element_id": matched_el.id,
                    "matched_text": matched_el.text,
                    "center": matched_el.center,
                    "pixel_box": matched_el.box,
                }
            else:
                b_key, zoom_instr = box_key_map[action_choice]
                b_ans = answers.get(b_key) or {}
                raw_box = b_ans.get("box") or {
                    "top": 0.0,
                    "bottom": 0.0,
                    "left": 0.0,
                    "right": 0.0,
                }
                b_conf = float(b_ans.get("confidence", 0.0))
                mapped = map_normalized_box_to_pixels(
                    raw_box,
                    prepared,
                    origin_x=0,
                    origin_y=0,
                    region_w=desktop_w,
                    region_h=desktop_h,
                    desktop_w=desktop_w,
                    desktop_h=desktop_h,
                )
                refined = False
                if (
                    refine_low_confidence
                    and 0.22 <= b_conf < self.settings.jev_refine_below_confidence
                ):
                    x0, y0, x1, y1 = compute_zoom_crop_window(
                        desktop_w, desktop_h, mapped["pixel_box"]
                    )
                    crop_pil = pil_img.crop((x0, y0, x1, y1))
                    crop_prep = prepare_pil_for_jev(crop_pil)
                    crop_ref = f"crop-{uuid.uuid4().hex[:8]}"
                    local_prompt = (
                        f"the single best visible UI control to click next for `{goal}` in `crop`"
                        if action_choice == "click_next_ui"
                        else zoom_instr
                    )
                    try:
                        crop_resp = self.query_system_one(
                            state={"crop": crop_ref, "goal": goal},
                            assets={crop_ref: {"type": "image", "part": "crop_jpg"}},
                            file_parts={"crop_jpg": crop_prep.jpeg_bytes},
                            questions={
                                "zoom_box": {
                                    "type": "box",
                                    "instructions": local_prompt,
                                }
                            },
                        )
                        total_jev_ms += int(crop_resp.get("_latency_ms", 0))
                        z_ans = (crop_resp.get("answers") or {}).get("zoom_box") or {}
                        z_conf = float(z_ans.get("confidence", 0.0))
                        if z_ans.get("box") and z_conf >= b_conf:
                            mapped = map_normalized_box_to_pixels(
                                z_ans["box"],
                                crop_prep,
                                origin_x=x0,
                                origin_y=y0,
                                region_w=(x1 - x0),
                                region_h=(y1 - y0),
                                desktop_w=desktop_w,
                                desktop_h=desktop_h,
                            )
                            b_conf = z_conf
                            refined = True
                    except Exception as exc:
                        self.telemetry.warning("Autopilot zoom refinement skipped: %s", exc)

                target_info = {
                    "confidence": round(b_conf, 4),
                    "refined_zoom": refined,
                    **mapped,
                }

        return {
            "ok": True,
            "jev_latency_ms": total_jev_ms,
            "safety": {
                "blocked": safety_blocked,
                "captcha_or_login_wall_prob": round(safety_prob, 4),
            },
            "decision": action_choice,
            "decision_confidence": round(choice_conf, 4),
            "decision_probabilities": choice_probs,
            "target": target_info,
        }


JEV_CLIENT = JevClient()
SITE_MEMORY = SiteMemoryStore()
