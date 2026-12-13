"""Local ONNX Screen DOM extractor (`RapidOCR`) for human-computer-use.

Converts raw X11 desktop screenshots into a compact, LLM-friendly structured map:
- Every visible text button, menu item, tab, label, and table metric gets an integer
  `#ID` (`1..N`) and exact native desktop bounding box (`left, top, right, bottom`).
- Horizontally aligned items are automatically grouped into reading-order rows so
  data tables (play counts, likes, completion rates, dates) read like clean Markdown rows
  without sending heavy images to the main LLM!
- Caches the latest `ScreenMapSnapshot` in memory so `click_element(id)` and
  `fill_element(id, text)` actuate exact native boxes via 2D Gaussian `HumanMoveMouse`.
"""

from __future__ import annotations

import contextlib
import io
import time
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from PIL import Image as PILImage

from .jev_client import capture_native_pil
from .logger import TELEMETRY

_OCR_ENGINE: Any = None


def _get_ocr_engine() -> Any:
    """Lazy-init singleton RapidOCR engine with stdout guard for MCP stdio safety."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with contextlib.redirect_stdout(io.StringIO()):
            from rapidocr_onnxruntime import RapidOCR

            _OCR_ENGINE = RapidOCR(
                print_verbose=False,
                use_cls=False,
                intra_op_num_threads=8,
                inter_op_num_threads=2,
                det_limit_side_len=736,
                rec_batch_num=6,
            )
    return _OCR_ENGINE


@dataclass(frozen=True)
class ScreenElement:
    id: int
    text: str
    kind: Literal["text", "icon"]
    box: dict[str, int]
    center: dict[str, int]
    confidence: float


@dataclass
class ScreenMapSnapshot:
    snapshot_id: str
    created_mono: float
    desktop_width: int
    desktop_height: int
    ocr_ms: int
    elements: list[ScreenElement]
    rows_text: str

    def get_element(self, element_id: int) -> ScreenElement | None:
        for el in self.elements:
            if el.id == element_id:
                return el
        return None


LAST_SCREEN_MAP: ScreenMapSnapshot | None = None


def group_elements_into_rows(
    raw_items: list[dict[str, Any]],
) -> tuple[list[ScreenElement], str]:
    """Sort detected boxes into human reading-order rows (top-to-bottom, left-to-right)
    and assign stable `#1..#N` IDs.
    """
    if not raw_items:
        return [], "(No text or UI elements detected on screen)"

    # Sort preliminarily by vertical center, then left x
    prelim = sorted(
        raw_items,
        key=lambda it: (
            (it["box"]["top"] + it["box"]["bottom"]) * 0.5,
            it["box"]["left"],
        ),
    )

    rows: list[list[dict[str, Any]]] = []
    row_centers_y: list[float] = []

    for item in prelim:
        b = item["box"]
        cy = (b["top"] + b["bottom"]) * 0.5
        bh = max(10, b["bottom"] - b["top"])
        placed = False
        # Attach to the closest existing row if within half-line vertical tolerance
        for r_idx, r_cy in enumerate(row_centers_y):
            tol = max(14.0, bh * 0.62)
            if abs(cy - r_cy) <= tol:
                rows[r_idx].append(item)
                # Update running mean y of the row
                n = len(rows[r_idx])
                row_centers_y[r_idx] = (r_cy * (n - 1) + cy) / n
                placed = True
                break
        if not placed:
            rows.append([item])
            row_centers_y.append(cy)

    # Sort rows strictly top-to-bottom, and items inside each row left-to-right
    paired_rows = sorted(zip(row_centers_y, rows), key=lambda pair: pair[0])

    elements: list[ScreenElement] = []
    lines: list[str] = []
    next_id = 1

    for r_y, row_items in paired_rows:
        row_items.sort(key=lambda it: it["box"]["left"])
        cells: list[str] = []
        for it in row_items:
            b = it["box"]
            cx = round((b["left"] + b["right"]) / 2)
            cy = round((b["top"] + b["bottom"]) / 2)
            el = ScreenElement(
                id=next_id,
                text=str(it["text"]).strip(),
                kind=it.get("kind", "text"),
                box=b,
                center={"x": cx, "y": cy},
                confidence=round(float(it.get("confidence", 1.0)), 3),
            )
            elements.append(el)
            tag = "[ICON] " if el.kind == "icon" else ""
            cells.append(f"[#{el.id}] {tag}{el.text} @({cx},{cy})")
            next_id += 1
        lines.append(f"[y≈{round(r_y):4d}] " + "  |  ".join(cells))

    return elements, "\n".join(lines)


def extract_screen_dom(
    pil_img: PILImage.Image | None = None,
    *,
    detail: Literal["standard", "high"] = "standard",
    region: dict[str, int] | None = None,
    min_score: float = 0.52,
    extra_icon_elements: list[dict[str, Any]] | None = None,
    update_cache: bool = True,
) -> ScreenMapSnapshot:
    """Run local ONNX RapidOCR on `pil_img` (or live X11 screen) and build a numbered Screen DOM."""
    global LAST_SCREEN_MAP

    frame = pil_img if pil_img is not None else capture_native_pil()
    desktop_w, desktop_h = frame.size

    origin_x, origin_y = 0, 0
    work_img = frame
    if region:
        x0 = max(0, min(desktop_w - 16, int(region.get("left", 0))))
        y0 = max(0, min(desktop_h - 16, int(region.get("top", 0))))
        x1 = max(x0 + 16, min(desktop_w, int(region.get("right", desktop_w))))
        y1 = max(y0 + 16, min(desktop_h, int(region.get("bottom", desktop_h))))
        work_img = frame.crop((x0, y0, x1, y1))
        origin_x, origin_y = x0, y0

    reg_w, reg_h = work_img.size
    max_w = 2560 if detail == "high" else 1720
    scale = min(1.0, max_w / max(1, reg_w))
    if scale < 1.0:
        ocr_img = work_img.resize(
            (max(16, round(reg_w * scale)), max(16, round(reg_h * scale))),
            PILImage.Resampling.BILINEAR,
        )
    else:
        ocr_img = work_img

    ocr = _get_ocr_engine()
    t0 = time.perf_counter()
    arr = np.asarray(ocr_img.convert("RGB"))
    with contextlib.redirect_stdout(io.StringIO()):
        raw_ocr, _ = ocr(arr, use_cls=False)
    ocr_ms = round((time.perf_counter() - t0) * 1000)

    inv_scale = 1.0 / scale
    raw_items: list[dict[str, Any]] = []
    for quad, txt, score in raw_ocr or []:
        f_score = float(score)
        clean_txt = str(txt).strip()
        if not clean_txt or f_score < min_score:
            continue
        xs = [float(p[0]) for p in quad]
        ys = [float(p[1]) for p in quad]
        left = max(0, min(desktop_w, round(origin_x + min(xs) * inv_scale)))
        right = max(left + 2, min(desktop_w, round(origin_x + max(xs) * inv_scale)))
        top = max(0, min(desktop_h, round(origin_y + min(ys) * inv_scale)))
        bottom = max(top + 2, min(desktop_h, round(origin_y + max(ys) * inv_scale)))
        raw_items.append(
            {
                "text": clean_txt,
                "kind": "text",
                "confidence": f_score,
                "box": {"left": left, "top": top, "right": right, "bottom": bottom},
            }
        )

    for icon in extra_icon_elements or []:
        raw_items.append(
            {
                "text": icon["text"],
                "kind": "icon",
                "confidence": float(icon.get("confidence", 0.9)),
                "box": icon["box"],
            }
        )

    elements, rows_text = group_elements_into_rows(raw_items)
    snap = ScreenMapSnapshot(
        snapshot_id=f"dom-{int(time.time() * 1000)}",
        created_mono=time.perf_counter(),
        desktop_width=desktop_w,
        desktop_height=desktop_h,
        ocr_ms=ocr_ms,
        elements=elements,
        rows_text=rows_text,
    )
    if update_cache:
        LAST_SCREEN_MAP = snap

    TELEMETRY.debug(
        "ScreenDOM extracted %d elements in %dms (%dx%d, detail=%s)",
        len(elements),
        ocr_ms,
        desktop_w,
        desktop_h,
        detail,
    )
    return snap


def get_cached_screen_map() -> ScreenMapSnapshot | None:
    return LAST_SCREEN_MAP


def format_screen_map_payload(
    snap: ScreenMapSnapshot,
    *,
    query_filter: str | None = None,
    include_boxes: bool = False,
) -> dict[str, Any]:
    """Build a compact JSON-serializable Screen DOM summary for LLM or JEV consumption."""
    els = snap.elements
    if query_filter:
        keywords = [k.strip().lower() for k in query_filter.split() if k.strip()]
        if keywords:
            els = [
                e for e in els if any(kw in e.text.lower() for kw in keywords)
            ]

    compact_elements = []
    for e in els:
        item: dict[str, Any] = {
            "id": e.id,
            "text": e.text,
            "center": e.center,
        }
        if e.kind != "text":
            item["kind"] = e.kind
        if include_boxes:
            item["box"] = e.box
        compact_elements.append(item)

    return {
        "ok": True,
        "snapshot_id": snap.snapshot_id,
        "desktop_size": {"width": snap.desktop_width, "height": snap.desktop_height},
        "ocr_latency_ms": snap.ocr_ms,
        "element_count": len(snap.elements),
        "matched_count": len(compact_elements),
        "rows_view": snap.rows_text if not query_filter else "\n".join(
            f"[#{e.id}] {e.text} @({e.center['x']},{e.center['y']})" for e in els
        ),
        "elements": compact_elements if (query_filter or include_boxes) else [],
        "usage_hint": (
            "Pass `element_id` to `click_element` / `fill_element` (or `{\"action\": \"click_element\", \"id\": N}` "
            "in `run_smart_flow` / `run_batch`) to click any `[#ID]` directly with HumanMoveMouse!"
        ),
    }
