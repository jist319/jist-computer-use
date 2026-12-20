"""Local ONNX Screen DOM extractor (`RapidOCR`) for JistComputerUse (`jist-computer-use`).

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

import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from PIL import Image as PILImage

from .jev_client import capture_native_pil
from .logger import TELEMETRY

_OCR_ENGINE: Any = None
_OCR_LOCK = threading.Lock()
_PIPE_SPLIT_RE = re.compile(r"[|｜]")
_TAB_CLOSE_PIPE_RE = re.compile(r"[×xX]\s*[|｜]")
_BRAND_TRAILING_NAV_RE = re.compile(r"^(.+?[A-Z][a-z]{2,})(new|past|home|top|best|ask|show)$")
_APP_MENU_TOKEN_RE = re.compile(
    r"(代码执行程序|扩展程序|幻灯片|运行时|文件|编辑|修改|查看|视图|插入|格式|排列|表格|数据|选择|转到|运行|终端|工具|插件|窗口|Gemini|帮助|"
    r"Extensions|Selection|Terminal|Runtime|Add-ons|Arrange|Format|Insert|Window|Table|Slide|Tools|File|Edit|View|Data|Help|Run|Go)"
)


def _get_ocr_engine() -> Any:
    """Thread-safe lazy-init singleton RapidOCR engine (zero stdout output, MCP stdio safe)."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_LOCK:
            if _OCR_ENGINE is None:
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


def prewarm_screen_dom(background: bool = True) -> None:
    """Pre-load ONNX RapidOCR models and thread-pool so the first `get_screen_map` has 0s cold-start.

    NOTE: Never mutate process-global `sys.stdout` (e.g. via `contextlib.redirect_stdout`)
    from a background thread, because `mcp.server.stdio.stdio_server` claims `sys.stdout`
    on startup and expects its underlying binary `.buffer` / file descriptor to remain intact.
    """

    def _warm(delay_s: float) -> None:
        if delay_s > 0:
            time.sleep(delay_s)
        try:
            ocr = _get_ocr_engine()
            dummy = np.full((32, 96, 3), 255, dtype=np.uint8)
            ocr(dummy, use_cls=False)
        except Exception as exc:
            TELEMETRY.debug("ScreenDOM prewarm skipped: %s", exc)

    if background:
        threading.Thread(target=_warm, args=(0.25,), name="jcu-ocr-prewarm", daemon=True).start()
    else:
        _warm(0.0)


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


def _char_visual_weight(ch: str) -> float:
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.85
    if ch in "ilIjtfr|!.,:;' ":
        return 0.55
    if ch in "WMm@%":
        return 1.28
    return 1.0


def _text_visual_weight(s: str) -> float:
    return sum(_char_visual_weight(c) for c in s)


def _slice_box_by_char_spans(
    text: str,
    box: dict[str, int],
    spans: list[tuple[int, int]],
) -> list[tuple[str, dict[str, int]]]:
    cum = [0.0] * (len(text) + 1)
    for idx, ch in enumerate(text):
        cum[idx + 1] = cum[idx] + _char_visual_weight(ch)
    total_w = max(0.1, cum[-1])
    bw = max(4, box["right"] - box["left"])

    sliced: list[tuple[str, dict[str, int]]] = []
    for raw_s, raw_e in spans:
        s, e = raw_s, raw_e
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if s >= e:
            continue
        label = text[s:e]
        sub_l = box["left"] + round(bw * (cum[s] / total_w))
        sub_r = max(sub_l + 4, min(box["right"], box["left"] + round(bw * (cum[e] / total_w))))
        sliced.append(
            (
                label,
                {
                    "left": sub_l,
                    "top": box["top"],
                    "right": sub_r,
                    "bottom": box["bottom"],
                },
            )
        )
    return sliced


def expand_compound_horizontal_items(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split merged single-line nav bars (`a | b | c`), merged Chrome tabs (`TabA×|TabB`),
    and merged desktop/Docs menu bars (`文件编辑查看插入格式工具...`) into individually clickable items.
    """
    expanded: list[dict[str, Any]] = []

    for item in raw_items:
        if item.get("kind", "text") != "text":
            expanded.append(item)
            continue
        text = str(item.get("text", "")).strip()
        box = item["box"]
        bw = box["right"] - box["left"]
        bh = box["bottom"] - box["top"]
        if bh > 56 or bw < 90 or len(text) < 6:
            expanded.append(item)
            continue

        # 1) Multi-pipe horizontal navigation bars (e.g. "YHacker News new|past|comments|ask|show|jobs|submit")
        #    or merged Chrome tabs ("◆Jev模型价格咨询×|Usage")
        pipe_count = text.count("|") + text.count("｜")
        is_merged_tab = pipe_count >= 1 and box["top"] <= 110 and bool(_TAB_CLOSE_PIPE_RE.search(text))
        if pipe_count >= 2 or is_merged_tab:
            spans: list[tuple[int, int]] = []
            cursor = 0
            for m in _PIPE_SPLIT_RE.finditer(text):
                if m.start() > cursor:
                    spans.append((cursor, m.start()))
                cursor = m.end()
            if cursor < len(text):
                spans.append((cursor, len(text)))

            clean_segs = [text[s:e].strip() for s, e in spans if text[s:e].strip()]
            max_seg_len = max((len(seg) for seg in clean_segs), default=999)
            if (is_merged_tab and len(clean_segs) >= 2) or (
                len(clean_segs) >= 3 and max_seg_len <= 32
            ):
                # Isolate trailing first nav link if glued to brand name before first '|'
                if pipe_count >= 2 and spans:
                    s0, e0 = spans[0]
                    seg0 = text[s0:e0].rstrip()
                    seg0_end = s0 + len(seg0)
                    ws_match = re.search(r"\s+(\S{2,12})$", seg0)
                    if ws_match:
                        nav_s = s0 + ws_match.start(1)
                        spans = [(s0, ws_match.start() + s0), (nav_s, seg0_end)] + spans[1:]
                    else:
                        camel_m = _BRAND_TRAILING_NAV_RE.match(seg0)
                        if camel_m:
                            split_at = s0 + camel_m.end(1)
                            spans = [(s0, split_at), (split_at, seg0_end)] + spans[1:]

                sub_boxes = _slice_box_by_char_spans(text, box, spans)
                if len(sub_boxes) >= 2:
                    for sub_txt, sub_box in sub_boxes:
                        expanded.append(
                            {
                                "text": sub_txt,
                                "kind": "text",
                                "confidence": item.get("confidence", 0.95),
                                "box": sub_box,
                            }
                        )
                    continue

        # 2) Merged standard application menu bars (e.g. Google Docs / WPS "文件编辑查看插入格式工具...帮助")
        menu_matches = list(_APP_MENU_TOKEN_RE.finditer(text))
        if len(menu_matches) >= 4:
            non_space_len = len(re.sub(r"\s+", "", text))
            matched_len = sum(len(m.group(0)) for m in menu_matches)
            if non_space_len > 0 and (matched_len / non_space_len) >= 0.78:
                weights = [_text_visual_weight(m.group(0)) for m in menu_matches]
                gap_w = 1.35
                total_menu_w = sum(weights) + gap_w * (len(menu_matches) - 1)
                acc = 0.0
                for idx_m, m in enumerate(menu_matches):
                    w_i = weights[idx_m]
                    sub_l = box["left"] + round(bw * (acc / total_menu_w))
                    sub_r = max(
                        sub_l + 4,
                        min(box["right"], box["left"] + round(bw * ((acc + w_i) / total_menu_w))),
                    )
                    expanded.append(
                        {
                            "text": m.group(0),
                            "kind": "text",
                            "confidence": item.get("confidence", 0.95),
                            "box": {
                                "left": sub_l,
                                "top": box["top"],
                                "right": sub_r,
                                "bottom": box["bottom"],
                            },
                        }
                    )
                    acc += w_i + gap_w
                continue

        expanded.append(item)

    return expanded


def group_elements_into_rows(
    raw_items: list[dict[str, Any]],
) -> tuple[list[ScreenElement], str]:
    """Sort detected boxes into human reading-order rows (top-to-bottom, left-to-right)
    and assign stable `#1..#N` IDs.
    """
    if not raw_items:
        return [], "(No text or UI elements detected on screen)"

    raw_items = expand_compound_horizontal_items(raw_items)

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
    max_w = 2560 if detail == "high" else 1440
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


def find_matching_elements(
    snap: ScreenMapSnapshot,
    targets: list[str],
    *,
    exact: bool = False,
    near_xy: tuple[int, int] | None = None,
) -> list[ScreenElement]:
    """Find Screen DOM elements matching any target string, ranked by exactness & proximity to `near_xy`."""
    clean_targets = [t.strip() for t in targets if t and t.strip()]
    if not clean_targets:
        return []
    lowered = [t.lower() for t in clean_targets]

    matches: list[tuple[int, float, int, ScreenElement]] = []
    for el in snap.elements:
        el_low = el.text.strip().lower()
        if not el_low:
            continue
        is_exact = el_low in lowered
        if exact and not is_exact:
            continue
        if not is_exact and not any(t in el_low for t in lowered):
            continue
        exact_rank = 0 if is_exact else 1
        if near_xy is not None:
            dx = el.center["x"] - near_xy[0]
            dy = el.center["y"] - near_xy[1]
            dist = (dx * dx + dy * dy) ** 0.5
        else:
            dist = 0.0
        matches.append((exact_rank, dist, el.id, el))

    matches.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in matches]


def format_screen_map_payload(
    snap: ScreenMapSnapshot,
    *,
    query_filter: str | None = None,
    include_boxes: bool = False,
    include_hint: bool = True,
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
    if query_filter or include_boxes:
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

    payload: dict[str, Any] = {
        "ok": True,
        "snapshot_id": snap.snapshot_id,
        "desktop_size": {"width": snap.desktop_width, "height": snap.desktop_height},
        "ocr_latency_ms": snap.ocr_ms,
        "element_count": len(snap.elements),
        "matched_count": len(els),
        "rows_view": snap.rows_text if not query_filter else "\n".join(
            f"[#{e.id}] {e.text} @({e.center['x']},{e.center['y']})" for e in els
        ),
    }
    if query_filter or include_boxes:
        payload["elements"] = compact_elements
    if include_hint:
        payload["usage_hint"] = (
            "Use `click_element(element_id=N)` or `run_smart_flow` (`click_element`/`fill_element`/"
            "`hover_element`/`scroll_to_text`/`wait_until_text`) to actuate `[#ID]`s directly."
        )
    return payload
