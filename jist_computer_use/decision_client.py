"""Gemini Decision 2 (`gemini-decision-2`) System-1 UI decision & two-pass visual grid client.

Architecture:
- L1 Pure-Text DOM Decision (~85% of UI steps, ZERO image upload, ~80-120ms):
  Evaluates local ONNX `RapidOCR` `[#ID]` elements + row-aligned `(x, y)` layout in pure text.
  Automatically escalates via `__need_vision__` for unlabeled icons, blank input boxes with only
  external labels, or ambiguous duplicate labels.
- L2 On-Demand Two-Pass 15x15 Visual Grid Grounding (~15% fallback, zero output tokens):
  Overlays an `A1..O15` (`225 <= 255` options) grid on the in-memory screenshot (Pass-1 coarse cell)
  and refines on a native-resolution local crop (Pass-2 fine cell with 3x3 probability-weighted
  sub-cell centroid interpolation, ~5-8px precision).
"""

from __future__ import annotations

import base64
import io
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from google import genai
import httpx2
import mss
from PIL import Image as PILImage, ImageDraw

from .config import SETTINGS, Settings, resolve_gemini_api_key
from .logger import TELEMETRY, TelemetryLogger

JEV_MIN_SIDE = 280
JEV_MAX_SIDE = 1568
_ROW_LETTERS = "ABCDEFGHIJKLMNO"  # 15 rows (A..O) x 15 cols (1..15) = 225 cells <= 255 choice limit


class DecisionConfigError(RuntimeError):
    """Raised when GEMINI_API_KEY is missing."""


class DecisionApiError(RuntimeError):
    """Raised when Gemini Decisions API (`/v1beta/decisions`) returns an HTTP or schema error."""


# Backward-compatible exception aliases
JevConfigError = DecisionConfigError
JevApiError = DecisionApiError


@dataclass(frozen=True)
class PreparedJevImage:
    jpeg_bytes: bytes
    sent_width: int
    sent_height: int
    active_width: int
    active_height: int


def capture_native_pil() -> PILImage.Image:
    """Capture the full native desktop (Linux X11, Windows Win32/DXGI, or macOS Quartz) as an RGB PIL Image."""
    from .x11_driver import grab_desktop_pil

    return grab_desktop_pil()


def prepare_pil_for_jev(
    pil_img: PILImage.Image,
    max_side: int = JEV_MAX_SIDE,
    min_side: int = JEV_MIN_SIDE,
    quality: int = 82,
) -> PreparedJevImage:
    """Resize/pad an RGB image into bounded JPEG bytes and track active vs padded dimensions."""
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
    """Convert normalized [top, bottom, left, right] edges into clamped native desktop pixels."""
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


def cell_id_for_rc(row_idx: int, col_idx: int) -> str:
    """Return compact 2-3 char cell ID (`A1`..`O15`) for 0-based `(row_idx, col_idx)`."""
    return f"{_ROW_LETTERS[row_idx]}{col_idx + 1}"


def parse_cell_id(cell_id: str, grid_size: int = 15) -> tuple[int, int] | None:
    """Parse `A1`..`O15` (or `R01C01`) into 0-based `(row_idx, col_idx)` within `0..grid_size-1`."""
    raw = (cell_id or "").strip().upper()
    if not raw or raw.startswith("__"):
        return None
    m_short = re.fullmatch(r"([A-O])(\d{1,2})", raw)
    if m_short:
        r = _ROW_LETTERS.index(m_short.group(1))
        c = int(m_short.group(2)) - 1
        if 0 <= r < grid_size and 0 <= c < grid_size:
            return r, c
    m_rc = re.fullmatch(r"R(\d{1,2})C(\d{1,2})", raw)
    if m_rc:
        r = int(m_rc.group(1)) - 1
        c = int(m_rc.group(2)) - 1
        if 0 <= r < grid_size and 0 <= c < grid_size:
            return r, c
    return None


def build_grid_criteria(grid_size: int = 15, include_not_visible: bool = True) -> dict[str, str]:
    """Build `criteria` dict for `grid_size x grid_size` cells (`<= 226` options, under 255 limit)."""
    g = max(4, min(15, int(grid_size)))
    criteria: dict[str, str] = {}
    for r in range(g):
        for c in range(g):
            criteria[cell_id_for_rc(r, c)] = ""
    if include_not_visible:
        criteria["__not_visible__"] = (
            "The requested UI control is not visible anywhere inside this image."
        )
    return criteria


def render_numbered_grid_jpeg(
    pil_img: PILImage.Image,
    *,
    grid_size: int = 15,
    target_width: int = 1280,
    quality: int = 80,
) -> tuple[bytes, int, int]:
    """Render a high-contrast, low-occlusion `A1..O15` coordinate grid over `pil_img`.

    Returns `(jpeg_bytes, rendered_width, rendered_height)`.
    """
    g = max(4, min(15, int(grid_size)))
    src_w, src_h = pil_img.size
    scale = target_width / max(1, src_w)
    out_w = max(360, round(src_w * scale))
    out_h = max(240, round(src_h * scale))

    base = pil_img.convert("RGBA")
    if (out_w, out_h) != (src_w, src_h):
        base = base.resize((out_w, out_h), PILImage.Resampling.BILINEAR)

    overlay = PILImage.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    cell_w = out_w / g
    cell_h = out_h / g

    # Dual-stroke grid lines (dark shadow + light cyan/gold line) so grid is legible on light & dark UIs
    for i in range(1, g):
        x = round(i * cell_w)
        y = round(i * cell_h)
        is_major = (i % 5) == 0
        fg = (0, 229, 255, 165) if is_major else (255, 214, 0, 115)
        bg = (0, 0, 0, 125) if is_major else (0, 0, 0, 85)
        draw.line([(x + 1, 0), (x + 1, out_h)], fill=bg, width=1)
        draw.line([(x, 0), (x, out_h)], fill=fg, width=2 if is_major else 1)
        draw.line([(0, y + 1), (out_w, y + 1)], fill=bg, width=1)
        draw.line([(0, y), (out_w, y)], fill=fg, width=2 if is_major else 1)

    # Compact top-left corner tag inside each cell (occupies <8% of cell area to avoid covering icons)
    for r in range(g):
        for c in range(g):
            cid = cell_id_for_rc(r, c)
            x0 = round(c * cell_w) + 2
            y0 = round(r * cell_h) + 2
            tag_w = 6 * len(cid) + 4
            tag_h = 12
            draw.rectangle([x0, y0, x0 + tag_w, y0 + tag_h], fill=(12, 16, 24, 150))
            draw.text((x0 + 2, y0 + 1), cid, fill=(255, 245, 157, 235))

    composited = PILImage.alpha_composite(base, overlay).convert("RGB")
    buf = io.BytesIO()
    composited.save(buf, format="JPEG", quality=max(50, min(95, quality)), progressive=False)
    return buf.getvalue(), out_w, out_h


def resolve_grid_choice_to_region(
    choice_id: str,
    probabilities: dict[str, float] | None,
    raw_confidence: float,
    *,
    grid_size: int,
    origin_x: int,
    origin_y: int,
    region_w: int,
    region_h: int,
    desktop_w: int,
    desktop_h: int,
) -> dict[str, Any] | None:
    """Map a winning `A1..O15` cell + its 3x3 probability neighborhood into native desktop pixels.

    Uses 3x3 probability-weighted centroid interpolation so controls straddling two adjacent
    grid cells achieve sub-cell accuracy (~3-6px) AND full neighborhood probability confidence.
    """
    rc = parse_cell_id(choice_id, grid_size=grid_size)
    if rc is None:
        return None
    win_r, win_c = rc
    probs = probabilities or {}

    cell_w = region_w / grid_size
    cell_h = region_h / grid_size

    weighted_r = 0.0
    weighted_c = 0.0
    neigh_mass = 0.0
    wide_mass = 0.0
    for dr in (-2, -1, 0, 1, 2):
        for dc in (-2, -1, 0, 1, 2):
            nr, nc = win_r + dr, win_c + dc
            if 0 <= nr < grid_size and 0 <= nc < grid_size:
                p = max(0.0, float(probs.get(cell_id_for_rc(nr, nc), 0.0)))
                if p > 0.0:
                    wide_mass += p
                    if abs(dr) <= 1 and abs(dc) <= 1:
                        weighted_r += p * (nr + 0.5)
                        weighted_c += p * (nc + 0.5)
                        neigh_mass += p

    if neigh_mass > 1e-6:
        center_r_f = weighted_r / neigh_mass
        center_c_f = weighted_c / neigh_mass
        # Large cards/input boxes in Pass-2 often span 4x4..5x5 cells: rescue diluted interior mass safely
        eff_conf = max(float(raw_confidence), min(1.0, neigh_mass), min(0.92, wide_mass * 0.88))
    else:
        center_r_f = win_r + 0.5
        center_c_f = win_c + 0.5
        eff_conf = float(raw_confidence)

    cx = max(3, min(desktop_w - 3, round(origin_x + center_c_f * cell_w)))
    cy = max(3, min(desktop_h - 3, round(origin_y + center_r_f * cell_h)))

    half_w = max(8.0, cell_w * 0.5)
    half_h = max(8.0, cell_h * 0.5)
    px_left = max(0, round(cx - half_w))
    px_right = min(desktop_w, round(cx + half_w))
    px_top = max(0, round(cy - half_h))
    px_bottom = min(desktop_h, round(cy + half_h))

    return {
        "cell": cell_id_for_rc(win_r, win_c),
        "confidence": round(eff_conf, 4),
        "raw_cell_confidence": round(float(raw_confidence), 4),
        "center": {"x": cx, "y": cy},
        "pixel_box": {
            "left": px_left,
            "top": px_top,
            "right": max(px_left + 4, px_right),
            "bottom": max(px_top + 4, px_bottom),
        },
        "normalized_box": {
            "left": round(px_left / max(1, desktop_w), 5),
            "top": round(px_top / max(1, desktop_h), 5),
            "right": round(px_right / max(1, desktop_w), 5),
            "bottom": round(px_bottom / max(1, desktop_h), 5),
        },
    }


def cell_id_for_xy(
    x: int | float,
    y: int | float,
    desktop_w: int,
    desktop_h: int,
    grid_size: int = 15,
) -> str:
    """Return `A1..O15` grid cell containing native desktop pixel `(x, y)`."""
    g = max(4, min(15, int(grid_size)))
    col = max(0, min(g - 1, int((float(x) / max(1.0, float(desktop_w))) * g)))
    row = max(0, min(g - 1, int((float(y) / max(1.0, float(desktop_h))) * g)))
    return cell_id_for_rc(row, col)


_GENERIC_UI_ANCHOR_STOPWORDS = frozenset(
    {
        "按钮",
        "图标",
        "开关",
        "输入框",
        "编辑框",
        "文本框",
        "下拉",
        "菜单",
        "菜单项",
        "导航栏",
        "工具栏",
        "标签页",
        "卡片",
        "缩略图",
        "预览",
        "预览框",
        "区域",
        "左侧",
        "右侧",
        "上方",
        "下方",
        "顶部",
        "底部",
        "中间",
        "最左",
        "最右",
        "第一",
        "第二",
        "圆形",
        "黑色",
        "白色",
        "蓝色",
        "红色",
        "点击",
        "选择",
        "包含",
        "或者",
    }
)


def find_ocr_spatial_anchors(
    description: str,
    dom_elements: list[Any] | None,
    *,
    desktop_w: int,
    desktop_h: int,
    grid_size: int = 15,
    max_anchors: int = 3,
) -> list[dict[str, Any]]:
    """Find distinctive Screen OCR elements explicitly referenced inside `description`.

    Enables L2 visual grid grounding to locate tiny adjacent icons (e.g. a play button `▶` next
    to `S13_FD` or a toggle switch right of `定时发布`) even when downscaled Pass-1 text is small.
    """
    if not description or not dom_elements:
        return []
    desc_norm = re.sub(r"\s+", "", description.lower())
    if len(desc_norm) < 2:
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    seen_keys: set[tuple[str, int, int]] = set()
    for el in dom_elements:
        raw_txt = str(getattr(el, "text", "") or "").strip()
        if len(raw_txt) < 2:
            continue
        clean_txt = re.sub(r"^[\s•·|/:：()（）【】\[\]]+|[\s•·|/:：()（）【】\[\]]+$", "", raw_txt)
        norm_txt = re.sub(r"\s+", "", clean_txt.lower())
        if len(norm_txt) < 2 or norm_txt in _GENERIC_UI_ANCHOR_STOPWORDS:
            continue

        matched_len = 0
        if norm_txt in desc_norm:
            matched_len = len(norm_txt)
        else:
            for tok in re.findall(r"[a-z0-9_.-]{3,}|[\u4e00-\u9fff]{2,8}", norm_txt):
                if tok not in _GENERIC_UI_ANCHOR_STOPWORDS and tok in desc_norm:
                    matched_len = max(matched_len, len(tok))

        if matched_len < 2:
            continue

        center = getattr(el, "center", None)
        if not isinstance(center, dict):
            continue
        cx, cy = int(center.get("x", 0)), int(center.get("y", 0))
        dedup_key = (norm_txt[:16], cx // 32, cy // 32)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        has_ascii_id = bool(re.search(r"[a-z0-9_]{3,}", norm_txt))
        score = float(matched_len) + (3.0 if has_ascii_id else 0.0) - 0.015 * max(0, len(norm_txt) - matched_len)
        scored.append(
            (
                score,
                {
                    "id": getattr(el, "id", None),
                    "text": clean_txt[:36],
                    "center": {"x": cx, "y": cy},
                    "cell": cell_id_for_xy(cx, cy, desktop_w, desktop_h, grid_size),
                    "specificity": matched_len,
                },
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[: max(1, int(max_anchors))]]


def compute_grid_pass2_crop_window(
    desktop_w: int,
    desktop_h: int,
    coarse_center: dict[str, int],
    grid_size: int = 15,
    span_cells: float = 4.8,
) -> tuple[int, int, int, int]:
    """Compute a native-resolution Pass-2 crop window `(x0, y0, x1, y1)` around a coarse cell hit.

    Defaults to `span_cells=4.8` (~820x510 on 2560x1600) so external text labels and card borders
    remain visible around large input boxes/thumbnails while preserving ~5-8px sub-cell precision.
    """
    cell_w = desktop_w / max(4, grid_size)
    cell_h = desktop_h / max(4, grid_size)
    cw = min(desktop_w, max(360, round(cell_w * span_cells)))
    ch = min(desktop_h, max(240, round(cell_h * span_cells)))

    x0 = max(0, min(desktop_w - cw, coarse_center["x"] - cw // 2))
    y0 = max(0, min(desktop_h - ch, coarse_center["y"] - ch // 2))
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


def _select_candidate_elements(
    elements: list[Any],
    target_descriptions: list[str],
    max_candidates: int = 220,
) -> list[Any]:
    """Select up to `max_candidates` OCR elements, prioritizing keyword matches if > 220."""
    if len(elements) <= max_candidates:
        return list(elements)
    tokens: list[str] = []
    for desc in target_descriptions:
        for tok in re.split(r"[\s,，/、()（）\"'`]+", desc.lower()):
            if len(tok) >= 2:
                tokens.append(tok)
    if not tokens:
        return list(elements[:max_candidates])

    matched = [el for el in elements if any(tok in el.text.lower() for tok in tokens)]
    matched_ids = {el.id for el in matched}
    rest = [el for el in elements if el.id not in matched_ids]
    return (matched + rest)[:max_candidates]


_POPUP_DISMISS_TEXT_RE = re.compile(
    r"^(我知道了|知道了|朕知道了|跳过|跳过引导|稍后|稍后提醒|稍后再说|以后再说|暂不.*|关闭|关闭弹窗|"
    r"好的|明白|Got\s*it|Skip|Dismiss|Close|Not\s*now)$",
    re.IGNORECASE,
)


def _find_dom_popup_dismiss_element(elements: list[Any]) -> Any | None:
    """Fast 0-token local finder for standard text popup dismiss buttons."""
    for el in elements:
        txt = str(getattr(el, "text", "")).strip()
        if _POPUP_DISMISS_TEXT_RE.match(txt):
            return el
    return None


def _format_dom_text_context(
    elements: list[Any],
    *,
    rows_text: str = "",
    desktop_w: int = 2560,
    desktop_h: int = 1600,
    extra_header: str = "",
) -> str:
    """Format compact pure-text Screen DOM context (0 images) without duplicating OCR tables."""
    parts: list[str] = [f"Desktop: {desktop_w}x{desktop_h}"]
    if extra_header:
        parts.append(extra_header.strip())
    if elements:
        lines = ["Screen OCR Elements (top-to-bottom, left-to-right):"]
        for el in elements:
            lines.append(f'el_{el.id}: "{el.text}" @({el.center["x"]},{el.center["y"]})')
        parts.append("\n".join(lines))
    elif rows_text:
        parts.append("Screen OCR Layout:\n" + rows_text[:3500])
    return "\n\n".join(parts)


class GeminiDecisionClient:
    """High-speed Google Gemini Decision 2 (`/v1beta/decisions`) L1 text + L2 visual grid client."""

    def __init__(
        self,
        settings: Settings = SETTINGS,
        telemetry: TelemetryLogger = TELEMETRY,
        http_client: httpx2.Client | None = None,
    ) -> None:
        self.settings = settings
        self.telemetry = telemetry
        self._custom_http = http_client
        self._cached_genai: genai.Client | None = None
        self._cached_key_url: tuple[str, str] | None = None

    def _require_api_key(self) -> str:
        from .config import PROJECT_ROOT, _default_user_config_dir

        key = resolve_gemini_api_key(self.settings.project_root / ".env")
        if not key and self.settings.project_root == PROJECT_ROOT:
            key = resolve_gemini_api_key(_default_user_config_dir() / ".env")
        if not key:
            repo_env = self.settings.project_root / ".env"
            user_env = _default_user_config_dir() / ".env"
            target_env = repo_env if (self.settings.project_root / "pyproject.toml").is_file() else user_env
            raise DecisionConfigError(
                "GEMINI_API_KEY is not configured yet (required for `gemini-decision-2` L1/L2 semantic UI localization). "
                "[AGENT_ONBOARDING_HINT]: Please proactively guide the user in plain language: "
                "1) Tell them to create a Gemini API Key at https://aistudio.google.com/apikey ; "
                f"2) Ask them to send it or save `GEMINI_API_KEY=<your_key>` into `{target_env}` "
                "(hot-reloaded immediately — NO MCP restart required!); "
                "3) Mention that pure-local `get_screen_map` + `click_element` (ONNX RapidOCR) still works offline without an API key."
            )
        return key

    def _get_client(self) -> genai.Client:
        api_key = self._require_api_key()
        base_url = self.settings.gemini_base_url or "https://generativelanguage.googleapis.com"
        cache_tag = (api_key, base_url)
        if self._cached_genai is not None and self._cached_key_url == cache_tag:
            return self._cached_genai

        http_opts: dict[str, Any] = {
            "api_version": "v1beta",
            "base_url": base_url,
        }
        if self._custom_http is not None:
            http_opts["httpx_client"] = self._custom_http

        self._cached_genai = genai.Client(api_key=api_key, http_options=http_opts)
        self._cached_key_url = cache_tag
        return self._cached_genai

    def query_decisions(
        self,
        *,
        input_data: str | list[dict[str, Any]],
        questions: dict[str, dict[str, Any]],
        tier: str = "L1_text",
        model: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate up to 1,000 typed (`noul`/`choice`/`score`) questions in 1 zero-output-token pass."""
        client = self._get_client()
        chosen_model = model or self.settings.gemini_decision_model
        with_image = isinstance(input_data, list) and any(
            isinstance(part, dict) and part.get("type") == "image" for part in input_data
        )

        t0 = time.perf_counter()
        last_err: Exception | None = None

        for attempt in range(3):
            try:
                resp = client.decisions.create(
                    model=chosen_model,
                    input=input_data,
                    questions=questions,
                    timeout=self.settings.decision_timeout_sec,
                )
                dur_ms = round((time.perf_counter() - t0) * 1000)

                parsed_answers: dict[str, dict[str, Any]] = {}
                for q_id, ans in (resp.answers or {}).items():
                    a_type = getattr(ans, "type", None)
                    if a_type == "noul" or hasattr(ans, "noul"):
                        parsed_answers[q_id] = {
                            "type": "noul",
                            "noul": float(getattr(ans, "noul", 0.0)),
                            "confidence": float(getattr(ans, "confidence", 0.0)),
                        }
                    elif a_type == "choice" or hasattr(ans, "choice"):
                        parsed_answers[q_id] = {
                            "type": "choice",
                            "choice": str(getattr(ans, "choice", "")),
                            "confidence": float(getattr(ans, "confidence", 0.0)),
                            "probabilities": dict(getattr(ans, "probabilities", {}) or {}),
                        }
                    elif a_type == "score" or hasattr(ans, "score"):
                        parsed_answers[q_id] = {
                            "type": "score",
                            "score": float(getattr(ans, "score", 0.0)),
                            "confidence": float(getattr(ans, "confidence", 0.0)),
                            "probabilities": dict(getattr(ans, "probabilities", {}) or {}),
                        }

                usage_obj = getattr(resp, "usage", None)
                input_toks = int(getattr(usage_obj, "total_input_tokens", 0) or 0)
                output_toks = int(getattr(usage_obj, "total_output_tokens", 0) or 0)
                total_toks = int(getattr(usage_obj, "total_tokens", input_toks) or input_toks)
                usage_dict = {
                    "input_tokens": input_toks,
                    "output_tokens": output_toks,
                    "total_tokens": total_toks,
                }

                self.telemetry.record_event(
                    event="decision_api",
                    tool=f"gemini_decision:{tier}",
                    ok=True,
                    duration_ms=dur_ms,
                    params={
                        "model": chosen_model,
                        "tier": tier,
                        "question_count": len(questions),
                        "with_image": with_image,
                    },
                    result={
                        "model": chosen_model,
                        "tier": tier,
                        "with_image": with_image,
                        "usage": usage_dict,
                        "latency_ms": dur_ms,
                    },
                )
                return {
                    "model": chosen_model,
                    "answers": parsed_answers,
                    "usage": usage_dict,
                    "_latency_ms": dur_ms,
                    "with_image": with_image,
                }
            except DecisionConfigError:
                raise
            except Exception as exc:
                last_err = exc
                err_str = str(exc)
                is_rate_or_transient = any(
                    code in err_str for code in ("429", "502", "503", "504", "timeout", "Timeout")
                )
                if attempt < 2 and is_rate_or_transient:
                    time.sleep(0.35 * (attempt + 1))
                    continue
                dur_ms = round((time.perf_counter() - t0) * 1000)
                self.telemetry.record_event(
                    event="decision_api",
                    tool=f"gemini_decision:{tier}",
                    ok=False,
                    duration_ms=dur_ms,
                    params={
                        "model": chosen_model,
                        "tier": tier,
                        "question_count": len(questions),
                        "with_image": with_image,
                    },
                    error=err_str[:400],
                )
                raise DecisionApiError(
                    f"Gemini Decisions API ({chosen_model}, {tier}) failed: {err_str[:400]}"
                ) from exc

        raise DecisionApiError(f"Gemini Decisions API failed after retries: {last_err}")

    # ------------------------------------------------------------------
    # L1: Pure-Text RapidOCR DOM Decision (ZERO image upload!)
    # ------------------------------------------------------------------
    def select_element_from_dom(
        self,
        elements: list[Any],
        *,
        target_description: str,
        rows_text: str = "",
        action_kind: str = "click",
        min_confidence: float | None = None,
    ) -> dict[str, Any] | None:
        """Fast pure-text L1 `choice` (~80-120ms, 0 image upload) over RapidOCR elements."""
        if not elements:
            return None
        res = self.decide_targets_from_dom_text(
            elements,
            rows_text=rows_text,
            targets=[
                {
                    "id": "pick",
                    "description": target_description,
                    "action_kind": action_kind,
                }
            ],
            include_ui_state=False,
            include_safety_check=False,
            min_confidence=min_confidence,
        )
        t_out = res["targets"].get("pick") or {}
        if t_out.get("status") != "matched_dom":
            return None
        return {
            "element": t_out["element"],
            "confidence": t_out["confidence"],
            "jev_latency_ms": res["latency_ms"],
            "decision_latency_ms": res["latency_ms"],
        }

    def decide_targets_from_dom_text(
        self,
        elements: list[Any],
        *,
        targets: list[dict[str, Any]],
        rows_text: str = "",
        desktop_w: int = 2560,
        desktop_h: int = 1600,
        include_safety_check: bool = True,
        include_ui_state: bool = True,
        min_confidence: float | None = None,
        semantic_synonyms: bool = True,
    ) -> dict[str, Any]:
        """Evaluate 1..N UI targets in ONE pure-text L1 request (strictly 0 image bytes uploaded).

        Each target returns status:
        - `"matched_dom"`: Confidently matched an OCR element (`element`, `center`, `pixel_box`).
        - `"need_vision"`: Target is an unlabeled icon, blank input field with external-only label,
          ambiguous among duplicate labels, or below `l1_min_confidence` -> escalate to L2 vision grid.
        - `"not_present"`: Definitely absent from current screen.
        """
        l1_thresh = (
            min_confidence
            if min_confidence is not None
            else self.settings.decision_l1_min_confidence
        )
        if not elements or not targets:
            empty_targets = {
                str(t.get("id") or f"target_{i}"): {
                    "id": str(t.get("id") or f"target_{i}"),
                    "description": str(t.get("description") or ""),
                    "status": "need_vision",
                    "confidence": 0.0,
                }
                for i, t in enumerate(targets)
            }
            return {
                "ok": True,
                "tier": "L1_text",
                "with_image": False,
                "latency_ms": 0,
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                "safety": {"blocked": False, "captcha_or_login_wall_prob": 0.0},
                "ui_state": "need_vision",
                "popup_element": None,
                "targets": empty_targets,
            }

        capped = _select_candidate_elements(
            elements,
            [str(t.get("description") or "") for t in targets],
            max_candidates=220,
        )
        by_key = {f"el_{el.id}": el for el in capped}

        # Keep option criteria empty "" because element labels & (x,y) already live once in shared input!
        base_dom_criteria: dict[str, str] = {f"el_{el.id}": "" for el in capped}

        input_text = _format_dom_text_context(
            capped,
            rows_text=rows_text,
            desktop_w=desktop_w,
            desktop_h=desktop_h,
        )

        questions: dict[str, dict[str, Any]] = {}
        if include_safety_check:
            questions["__safety_text"] = {
                "type": "noul",
                "instructions": (
                    "Does the Screen OCR text show an active CAPTCHA challenge, slider puzzle "
                    "('拖动滑块'/'完成拼图'/'安全验证'), SMS verification gate, or mandatory "
                    "QR-code login wall blocking the main interface?"
                ),
            }

        if include_ui_state:
            questions["__ui_state"] = {
                "type": "choice",
                "instructions": (
                    "Inspect the Screen OCR layout. Is the page ready for normal UI interaction, "
                    "still mid-loading, or obstructed by a dismissible popup/announcement?"
                ),
                "criteria": {
                    "ready": "Page content is rendered and ready for target evaluation.",
                    "loading": (
                        "Screen is visibly mid-load ('加载中'/'初始化中'/'正在连接'/'Loading...') "
                        "and primary controls have not appeared yet."
                    ),
                    "popup_obstructing": (
                        "An announcement, onboarding tour tooltip, or modal ('我知道了'/'跳过'/"
                        "'稍后'/'关闭') is obstructing the main workflow."
                    ),
                },
            }

        for idx, raw_t in enumerate(targets):
            tid = str(raw_t.get("id") or f"target_{idx}").strip()
            desc = str(raw_t.get("description") or tid).strip()
            act_kind = str(raw_t.get("action_kind") or "click").lower()
            strict_flag = str(raw_t.get("match_mode", "")).lower() == "strict"
            syn_clause = (
                " (including close platform synonyms such as 导出数据/下载表格, "
                "笔记数据/内容分析/作品数据, 上传笔记本/Upload notebook)"
                if (semantic_synonyms and not strict_flag)
                else ""
            )

            t_criteria = dict(base_dom_criteria)
            t_criteria["__need_vision__"] = (
                "Target is an unlabeled icon/switch/thumbnail (e.g. ×, +, toggle), a blank input "
                "box whose only OCR text is an external label outside the editable field, or "
                "visually ambiguous among duplicate text labels -> inspect screenshot."
            )
            t_criteria["__not_present__"] = (
                "Target control is definitely absent from the current viewport and is NOT an "
                "unlabeled icon or blank input box."
            )

            if act_kind == "fill":
                instr = (
                    f"We need to click INSIDE the editable input field for `{desc}`{syn_clause} "
                    "to type text. Select `el_<id>` ONLY if that OCR text lies directly inside the "
                    "editable input box (such as placeholder text '填写标题...'/'请输入...' or current "
                    "input value). CRITICAL: If OCR only captured a static label next to or above a "
                    "blank input box (such as '标题:'/'名称'), select `__need_vision__`!"
                )
            else:
                instr = (
                    f"Which OCR element `el_<id>` is the clickable UI control matching `{desc}`"
                    f"{syn_clause}? Select `__need_vision__` if the target is an unlabeled icon, "
                    "toggle switch, cover thumbnail, or ambiguous among duplicate labels. Select "
                    "`__not_present__` only if definitely absent from this screen."
                )

            questions[f"t{idx}_pick"] = {
                "type": "choice",
                "instructions": instr,
                "criteria": t_criteria,
            }

        resp = self.query_decisions(
            input_data=input_text,
            questions=questions,
            tier="L1_text",
        )
        answers = resp["answers"]

        safety_prob = float((answers.get("__safety_text") or {}).get("noul", 0.0))
        safety_blocked = include_safety_check and (
            safety_prob >= self.settings.decision_safety_halt_prob
        )
        ui_state = str((answers.get("__ui_state") or {}).get("choice") or "ready")

        popup_el = _find_dom_popup_dismiss_element(capped) if ui_state == "popup_obstructing" else None

        parsed_targets: dict[str, Any] = {}
        for idx, raw_t in enumerate(targets):
            tid = str(raw_t.get("id") or f"target_{idx}").strip()
            desc = str(raw_t.get("description") or tid).strip()
            p_ans = answers.get(f"t{idx}_pick") or {}
            chosen = str(p_ans.get("choice") or "__need_vision__")
            conf = float(p_ans.get("confidence", 0.0))
            probs = p_ans.get("probabilities") or {}

            if chosen in by_key and conf >= l1_thresh:
                el = by_key[chosen]
                parsed_targets[tid] = {
                    "id": tid,
                    "description": desc,
                    "status": "matched_dom",
                    "tier": "L1_text",
                    "visible": True,
                    "visible_prob": round(conf, 4),
                    "confidence": round(conf, 4),
                    "actionable": True,
                    "refined_zoom": False,
                    "element": el,
                    "matched_element_id": el.id,
                    "matched_text": el.text,
                    "center": dict(el.center),
                    "pixel_box": dict(el.box),
                    "normalized_box": {
                        "left": round(el.box["left"] / max(1, desktop_w), 5),
                        "top": round(el.box["top"] / max(1, desktop_h), 5),
                        "right": round(el.box["right"] / max(1, desktop_w), 5),
                        "bottom": round(el.box["bottom"] / max(1, desktop_h), 5),
                    },
                }
            elif chosen == "__not_present__" and conf >= 0.85:
                not_vis_prob = round(1.0 - float(probs.get("__not_present__", conf)), 4)
                parsed_targets[tid] = {
                    "id": tid,
                    "description": desc,
                    "status": "not_present",
                    "tier": "L1_text",
                    "visible": False,
                    "visible_prob": max(0.0, not_vis_prob),
                    "confidence": round(conf, 4),
                    "actionable": False,
                    "refined_zoom": False,
                    "center": {"x": desktop_w // 2, "y": desktop_h // 2},
                    "pixel_box": {"left": 0, "top": 0, "right": 0, "bottom": 0},
                }
            else:
                # Escalate to L2 visual grid grounding!
                parsed_targets[tid] = {
                    "id": tid,
                    "description": desc,
                    "status": "need_vision",
                    "tier": "L1_text",
                    "l1_choice": chosen,
                    "confidence": round(conf, 4),
                }

        return {
            "ok": True,
            "tier": "L1_text",
            "with_image": False,
            "model": resp["model"],
            "latency_ms": resp["_latency_ms"],
            "usage": resp["usage"],
            "safety": {
                "blocked": safety_blocked,
                "captcha_or_login_wall_prob": round(safety_prob, 4),
            },
            "ui_state": ui_state,
            "popup_element": popup_el,
            "targets": parsed_targets,
        }

    # ------------------------------------------------------------------
    # L2: On-Demand Two-Pass 15x15 Visual Grid Grounding
    # ------------------------------------------------------------------
    def locate_targets_by_visual_grid(
        self,
        pil_img: PILImage.Image,
        *,
        targets: list[dict[str, Any]],
        checks: dict[str, str] | None = None,
        choices: dict[str, dict[str, Any]] | None = None,
        include_safety_check: bool = True,
        refine_pass2: bool | None = None,
        min_visible_prob: float | None = None,
        min_confidence: float | None = None,
        semantic_synonyms: bool = True,
        dom_elements: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Locate 1..N unlabeled icons / blank input boxes via 15x15 visual grid `choice`."""
        desktop_w, desktop_h = pil_img.size
        g_size = max(4, min(15, int(self.settings.decision_grid_size)))
        do_pass2 = (
            self.settings.decision_refine_pass2 if refine_pass2 is None else bool(refine_pass2)
        )
        vis_thresh = (
            min_visible_prob
            if min_visible_prob is not None
            else self.settings.decision_min_visible_prob
        )
        conf_thresh = (
            min_confidence
            if min_confidence is not None
            else self.settings.decision_min_confidence
        )

        grid_jpeg, sent_w, sent_h = render_numbered_grid_jpeg(
            pil_img,
            grid_size=g_size,
            target_width=1280,
            quality=80,
        )
        b64_grid = base64.b64encode(grid_jpeg).decode("ascii")
        grid_criteria = build_grid_criteria(g_size, include_not_visible=True)

        questions: dict[str, dict[str, Any]] = {}
        if include_safety_check:
            questions["__safety_wall"] = {
                "type": "noul",
                "instructions": (
                    "Ignore the overlaid coordinate grid lines/tags (A1..O15). Is there a CAPTCHA "
                    "puzzle, slider verification challenge, SMS verification modal, or QR-code "
                    "login wall blocking the main interface?"
                ),
            }

        for chk_id, chk_instr in (checks or {}).items():
            questions[f"chk_{chk_id}"] = {"type": "noul", "instructions": chk_instr}

        for ch_id, ch_spec in (choices or {}).items():
            questions[f"choice_{ch_id}"] = {
                "type": "choice",
                "instructions": str(ch_spec.get("instructions", "Select the matching option.")),
                "criteria": ch_spec["criteria"],
            }

        target_anchors: dict[int, list[dict[str, Any]]] = {}
        for idx, raw_t in enumerate(targets):
            tid = str(raw_t.get("id") or f"target_{idx}").strip()
            desc = str(raw_t.get("description") or tid).strip()
            act_kind = str(raw_t.get("action_kind") or "click").lower()
            strict_flag = str(raw_t.get("match_mode", "")).lower() == "strict"
            syn_note = (
                " (matching close UI synonyms or equivalent functional icons)"
                if (semantic_synonyms and not strict_flag)
                else ""
            )
            anchors = find_ocr_spatial_anchors(
                desc,
                dom_elements,
                desktop_w=desktop_w,
                desktop_h=desktop_h,
                grid_size=g_size,
            )
            target_anchors[idx] = anchors
            anchor_hint = ""
            if anchors:
                anc_parts = [
                    f'"{a["text"]}" at cell {a["cell"]} @({a["center"]["x"]},{a["center"]["y"]})'
                    for a in anchors
                ]
                anchor_hint = f" [Screen OCR anchor hint: {'; '.join(anc_parts)}]"
            click_spot = (
                "the center of the editable blank/text input box area (NOT the external static label)"
                if act_kind == "fill"
                else "the center of the clickable UI control/icon/button"
            )
            questions[f"t{idx}_vis"] = {
                "type": "noul",
                "instructions": (
                    f"Is `{desc}`{syn_note} currently visible and actionable on this screen?{anchor_hint}"
                ),
            }
            questions[f"t{idx}_cell"] = {
                "type": "choice",
                "instructions": (
                    f"Which grid cell (`A1`..`{_ROW_LETTERS[g_size - 1]}{g_size}`) contains "
                    f"{click_spot} for `{desc}`{syn_note}?{anchor_hint} Select `__not_visible__` if absent."
                ),
                "criteria": grid_criteria,
            }

        if not questions:
            return {
                "ok": True,
                "tier": "L2_grid",
                "latency_ms": 0,
                "l2_calls": 0,
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                "sent_image_size": {"width": 0, "height": 0, "bytes": 0},
                "safety": {"blocked": False, "captcha_or_login_wall_prob": 0.0},
                "targets": {},
                "checks": {},
                "choices": {},
            }

        input_payload: list[dict[str, Any]] = [
            {"type": "image", "mime_type": "image/jpeg", "data": b64_grid},
            {
                "type": "text",
                "text": (
                    f"Desktop screenshot overlaid with a {g_size}x{g_size} coordinate grid "
                    f"(rows A..{_ROW_LETTERS[g_size - 1]} top-to-bottom, columns 1..{g_size} "
                    "left-to-right; each cell displays its ID in its top-left corner)."
                ),
            },
        ]

        p1_resp = self.query_decisions(
            input_data=input_payload,
            questions=questions,
            tier="L2_grid_p1",
        )
        answers = p1_resp["answers"]
        total_ms = int(p1_resp["_latency_ms"])
        total_in_toks = int(p1_resp["usage"]["input_tokens"])
        l2_calls = 1

        safety_prob = float((answers.get("__safety_wall") or {}).get("noul", 0.0))
        safety_blocked = include_safety_check and (
            safety_prob >= self.settings.decision_safety_halt_prob
        )

        parsed_targets: dict[str, Any] = {}
        for idx, raw_t in enumerate(targets):
            tid = str(raw_t.get("id") or f"target_{idx}").strip()
            desc = str(raw_t.get("description") or tid).strip()
            act_kind = str(raw_t.get("action_kind") or "click").lower()

            vis_prob = float((answers.get(f"t{idx}_vis") or {}).get("noul", 0.0))
            c_ans = answers.get(f"t{idx}_cell") or {}
            cell_choice = str(c_ans.get("choice") or "__not_visible__")
            raw_conf = float(c_ans.get("confidence", 0.0))
            probs = c_ans.get("probabilities") or {}

            coarse = resolve_grid_choice_to_region(
                cell_choice,
                probs,
                raw_conf,
                grid_size=g_size,
                origin_x=0,
                origin_y=0,
                region_w=desktop_w,
                region_h=desktop_h,
                desktop_w=desktop_w,
                desktop_h=desktop_h,
            )

            anchors_for_t = target_anchors.get(idx) or []
            primary_anchor = anchors_for_t[0] if anchors_for_t else None

            # Anchor-guided rescue: if tiny adjacent icon (e.g. `▶` next to `S13_FD`) was blurry on full-screen
            # Pass-1 (`coarse is None` or borderline `vis_prob`), seed coarse center from distinctive OCR anchor!
            anchor_seeded = False
            if (
                not safety_blocked
                and do_pass2
                and primary_anchor is not None
                and int(primary_anchor.get("specificity", 0)) >= 3
                and (coarse is None or vis_prob < vis_thresh)
                and vis_prob >= 0.18
            ):
                ac = primary_anchor["center"]
                coarse = {
                    "cell": primary_anchor["cell"],
                    "confidence": 0.0,
                    "raw_cell_confidence": 0.0,
                    "center": {"x": ac["x"], "y": ac["y"]},
                    "pixel_box": {
                        "left": max(0, ac["x"] - 40),
                        "top": max(0, ac["y"] - 24),
                        "right": min(desktop_w, ac["x"] + 40),
                        "bottom": min(desktop_h, ac["y"] + 24),
                    },
                    "normalized_box": {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0},
                }
                anchor_seeded = True

            if coarse is None or safety_blocked:
                parsed_targets[tid] = {
                    "id": tid,
                    "description": desc,
                    "tier": "L2_grid",
                    "visible": False,
                    "visible_prob": round(min(vis_prob, 0.4), 4),
                    "confidence": 0.0,
                    "actionable": False,
                    "refined_zoom": False,
                    "center": {"x": desktop_w // 2, "y": desktop_h // 2},
                    "pixel_box": {"left": 0, "top": 0, "right": 0, "bottom": 0},
                    "normalized_box": {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0},
                }
                continue

            best = coarse
            refined = False

            # Pass-2 native-resolution local crop 15x15 refinement (~5-8px precision)
            if do_pass2 and (vis_prob >= vis_thresh or anchor_seeded):
                x0, y0, x1, y1 = compute_grid_pass2_crop_window(
                    desktop_w,
                    desktop_h,
                    coarse["center"],
                    grid_size=g_size,
                )
                crop_pil = pil_img.crop((x0, y0, x1, y1))
                crop_jpeg, _, _ = render_numbered_grid_jpeg(
                    crop_pil,
                    grid_size=g_size,
                    target_width=900,
                    quality=84,
                )
                crop_b64 = base64.b64encode(crop_jpeg).decode("ascii")
                click_spot = (
                    "the editable interior of the input box (not the outside label)"
                    if act_kind == "fill"
                    else "the exact center of the clickable UI control/icon"
                )
                p2_questions: dict[str, dict[str, Any]] = {
                    "fine_cell": {
                        "type": "choice",
                        "instructions": (
                            f"Select the exact grid cell containing {click_spot} for `{desc}`."
                        ),
                        "criteria": build_grid_criteria(g_size, include_not_visible=True),
                    }
                }
                if anchor_seeded:
                    p2_questions["fine_vis"] = {
                        "type": "noul",
                        "instructions": (
                            f"In this zoomed native-resolution crop, is `{desc}` clearly visible and clickable?"
                        ),
                    }
                try:
                    p2_resp = self.query_decisions(
                        input_data=[
                            {"type": "image", "mime_type": "image/jpeg", "data": crop_b64},
                            {
                                "type": "text",
                                "text": (
                                    f"Zoomed native crop overlaid with a {g_size}x{g_size} grid "
                                    f"(A1..{_ROW_LETTERS[g_size - 1]}{g_size})."
                                ),
                            },
                        ],
                        questions=p2_questions,
                        tier="L2_grid_p2",
                    )
                    l2_calls += 1
                    total_ms += int(p2_resp["_latency_ms"])
                    total_in_toks += int(p2_resp["usage"]["input_tokens"])

                    if anchor_seeded and "fine_vis" in p2_resp["answers"]:
                        fine_vis = float((p2_resp["answers"].get("fine_vis") or {}).get("noul", 0.0))
                        vis_prob = max(vis_prob, fine_vis)

                    f_ans = p2_resp["answers"].get("fine_cell") or {}
                    fine = resolve_grid_choice_to_region(
                        str(f_ans.get("choice") or ""),
                        f_ans.get("probabilities"),
                        float(f_ans.get("confidence", 0.0)),
                        grid_size=g_size,
                        origin_x=x0,
                        origin_y=y0,
                        region_w=(x1 - x0),
                        region_h=(y1 - y0),
                        desktop_w=desktop_w,
                        desktop_h=desktop_h,
                    )
                    if fine is not None:
                        coarse_conf = float(coarse["confidence"])
                        fine_conf = float(fine["confidence"])
                        max_dx = (desktop_w / g_size) * 2.1
                        max_dy = (desktop_h / g_size) * 2.1
                        consistent_with_coarse = (
                            not anchor_seeded
                            and abs(fine["center"]["x"] - coarse["center"]["x"]) <= max_dx
                            and abs(fine["center"]["y"] - coarse["center"]["y"]) <= max_dy
                        )
                        if consistent_with_coarse:
                            # Coarse-Fine Synergy: keep Pass-2 refined center without losing Pass-1 global certainty
                            # when large boxes/thumbnails dilute interior cell probabilities across many Pass-2 cells!
                            synergy_conf = max(fine_conf, round(coarse_conf * 0.95, 4))
                            fine = {**fine, "confidence": synergy_conf}
                            best = fine
                            refined = True
                        elif anchor_seeded or fine_conf >= coarse_conf or fine_conf >= conf_thresh:
                            best = fine
                            refined = True
                    elif anchor_seeded:
                        parsed_targets[tid] = {
                            "id": tid,
                            "description": desc,
                            "tier": "L2_grid_2pass",
                            "visible": False,
                            "visible_prob": round(min(vis_prob, 0.4), 4),
                            "confidence": 0.0,
                            "actionable": False,
                            "refined_zoom": True,
                            "center": {"x": desktop_w // 2, "y": desktop_h // 2},
                            "pixel_box": {"left": 0, "top": 0, "right": 0, "bottom": 0},
                            "normalized_box": {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0},
                        }
                        continue
                except Exception as exc:
                    self.telemetry.warning("L2 Pass-2 grid refinement skipped for %s: %s", tid, exc)
                    if anchor_seeded:
                        parsed_targets[tid] = {
                            "id": tid,
                            "description": desc,
                            "tier": "L2_grid",
                            "visible": False,
                            "visible_prob": round(min(vis_prob, 0.4), 4),
                            "confidence": 0.0,
                            "actionable": False,
                            "refined_zoom": False,
                            "center": {"x": desktop_w // 2, "y": desktop_h // 2},
                            "pixel_box": {"left": 0, "top": 0, "right": 0, "bottom": 0},
                            "normalized_box": {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0},
                        }
                        continue

            conf = float(best["confidence"])
            is_ready = (vis_prob >= vis_thresh) and (conf >= conf_thresh)
            parsed_targets[tid] = {
                "id": tid,
                "description": desc,
                "tier": "L2_grid_2pass" if refined else "L2_grid_1pass",
                "visible": vis_prob >= vis_thresh,
                "visible_prob": round(vis_prob, 4),
                "confidence": round(conf, 4),
                "actionable": is_ready,
                "refined_zoom": refined,
                "grid_cell": best["cell"],
                "center": best["center"],
                "pixel_box": best["pixel_box"],
                "normalized_box": best["normalized_box"],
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

        return {
            "ok": True,
            "tier": "L2_grid",
            "model": p1_resp["model"],
            "latency_ms": total_ms,
            "l2_calls": l2_calls,
            "usage": {
                "input_tokens": total_in_toks,
                "output_tokens": 0,
                "total_tokens": total_in_toks,
            },
            "sent_image_size": {
                "width": sent_w,
                "height": sent_h,
                "bytes": len(grid_jpeg),
            },
            "safety": {
                "blocked": safety_blocked,
                "captcha_or_login_wall_prob": round(safety_prob, 4),
            },
            "targets": parsed_targets,
            "checks": parsed_checks,
            "choices": parsed_choices,
        }

    # ------------------------------------------------------------------
    # Unified L1 -> L2 Pipeline (`inspect_desktop_frame` & `decide_autonomous_step`)
    # ------------------------------------------------------------------
    def inspect_desktop_frame(
        self,
        pil_img: PILImage.Image,
        *,
        targets: list[dict[str, Any]] | None = None,
        checks: dict[str, str] | None = None,
        choices: dict[str, dict[str, Any]] | None = None,
        dom_snapshot: Any | None = None,
        use_screen_dom_l1: bool = True,
        include_safety_check: bool = True,
        refine_low_confidence: bool = True,
        min_visible_prob: float | None = None,
        min_box_confidence: float | None = None,
        semantic_synonyms: bool = True,
    ) -> dict[str, Any]:
        """Hybrid L1 pure-text RapidOCR -> on-demand L2 15x15 visual grid frame inspector."""
        desktop_w, desktop_h = pil_img.size
        norm_targets = list(targets or [])

        if not norm_targets and not checks and not choices:
            return {
                "ok": True,
                "desktop_size": {"width": desktop_w, "height": desktop_h},
                "sent_image_size": {"width": 0, "height": 0, "bytes": 0},
                "targets": {},
                "checks": {},
                "choices": {},
                "safety": {"blocked": False, "captcha_or_login_wall_prob": 0.0},
                "jev_latency_ms": 0,
                "decision_latency_ms": 0,
                "l1_text_calls": 0,
                "l2_vision_calls": 0,
            }

        snap = dom_snapshot
        if snap is None and use_screen_dom_l1 and norm_targets and not checks and not choices:
            try:
                from .screen_dom import extract_screen_dom

                snap = extract_screen_dom(pil_img, update_cache=True)
            except Exception as exc:
                self.telemetry.debug("RapidOCR L1 skipped in inspect_desktop_frame: %s", exc)
                snap = None

        total_ms = 0
        total_in_toks = 0
        l1_calls = 0
        l2_calls = 0
        final_targets: dict[str, Any] = {}
        pending_l2_targets: list[dict[str, Any]] = []
        ui_state = "ready"
        popup_el = None
        safety_info = {"blocked": False, "captcha_or_login_wall_prob": 0.0}
        model_used = self.settings.gemini_decision_model

        # 1) L1 Pure-Text Pass (0 image bytes uploaded!) when OCR elements exist and no custom vision checks/choices
        if snap is not None and getattr(snap, "elements", None) and norm_targets and not checks and not choices:
            l1_res = self.decide_targets_from_dom_text(
                snap.elements,
                rows_text=getattr(snap, "rows_text", ""),
                targets=norm_targets,
                desktop_w=desktop_w,
                desktop_h=desktop_h,
                include_safety_check=include_safety_check,
                include_ui_state=True,
                semantic_synonyms=semantic_synonyms,
            )
            l1_calls += 1
            total_ms += int(l1_res["latency_ms"])
            total_in_toks += int(l1_res["usage"]["input_tokens"])
            model_used = l1_res.get("model") or model_used
            ui_state = l1_res["ui_state"]
            popup_el = l1_res["popup_element"]
            safety_info = l1_res["safety"]

            if safety_info["blocked"]:
                for idx, raw_t in enumerate(norm_targets):
                    tid = str(raw_t.get("id") or f"target_{idx}").strip()
                    final_targets[tid] = {
                        "id": tid,
                        "description": str(raw_t.get("description") or tid),
                        "tier": "L1_text",
                        "visible": False,
                        "visible_prob": 0.0,
                        "confidence": 0.0,
                        "actionable": False,
                        "refined_zoom": False,
                        "center": {"x": desktop_w // 2, "y": desktop_h // 2},
                        "pixel_box": {"left": 0, "top": 0, "right": 0, "bottom": 0},
                    }
                return {
                    "ok": True,
                    "model": model_used,
                    "jev_latency_ms": total_ms,
                    "decision_latency_ms": total_ms,
                    "l1_text_calls": l1_calls,
                    "l2_vision_calls": 0,
                    "ui_state": ui_state,
                    "popup_element": popup_el,
                    "usage": {"input_tokens": total_in_toks, "output_tokens": 0, "total_tokens": total_in_toks},
                    "desktop_size": {"width": desktop_w, "height": desktop_h},
                    "sent_image_size": {"width": 0, "height": 0, "bytes": 0},
                    "safety": safety_info,
                    "targets": final_targets,
                    "checks": {},
                    "choices": {},
                }

            for idx, raw_t in enumerate(norm_targets):
                tid = str(raw_t.get("id") or f"target_{idx}").strip()
                t_info = l1_res["targets"][tid]
                if t_info["status"] in ("matched_dom", "not_present"):
                    final_targets[tid] = t_info
                else:
                    pending_l2_targets.append(raw_t)
        else:
            pending_l2_targets = list(norm_targets)

        # 2) L2 On-Demand Visual Grid Pass (ONLY for targets that returned `__need_vision__` or custom checks/choices)
        sent_img_meta = {"width": 0, "height": 0, "bytes": 0}
        parsed_checks: dict[str, float] = {}
        parsed_choices: dict[str, Any] = {}

        if pending_l2_targets or checks or choices:
            l2_res = self.locate_targets_by_visual_grid(
                pil_img,
                targets=pending_l2_targets,
                checks=checks,
                choices=choices,
                include_safety_check=include_safety_check,
                refine_pass2=refine_low_confidence,
                min_visible_prob=min_visible_prob,
                min_confidence=min_box_confidence,
                semantic_synonyms=semantic_synonyms,
                dom_elements=getattr(snap, "elements", None) if snap is not None else None,
            )
            l2_calls += int(l2_res["l2_calls"])
            total_ms += int(l2_res["latency_ms"])
            total_in_toks += int(l2_res["usage"]["input_tokens"])
            model_used = l2_res.get("model") or model_used
            sent_img_meta = l2_res["sent_image_size"]
            parsed_checks = l2_res["checks"]
            parsed_choices = l2_res["choices"]
            if l2_res["safety"]["blocked"]:
                safety_info = l2_res["safety"]
            elif l2_res["safety"]["captcha_or_login_wall_prob"] > safety_info["captcha_or_login_wall_prob"]:
                safety_info = l2_res["safety"]

            for tid, t_val in l2_res["targets"].items():
                final_targets[tid] = t_val

        return {
            "ok": True,
            "model": model_used,
            "jev_latency_ms": total_ms,
            "decision_latency_ms": total_ms,
            "l1_text_calls": l1_calls,
            "l2_vision_calls": l2_calls,
            "ui_state": ui_state,
            "popup_element": popup_el,
            "usage": {
                "input_tokens": total_in_toks,
                "output_tokens": 0,
                "total_tokens": total_in_toks,
            },
            "desktop_size": {"width": desktop_w, "height": desktop_h},
            "sent_image_size": sent_img_meta,
            "safety": safety_info,
            "targets": final_targets,
            "checks": parsed_checks,
            "choices": parsed_choices,
        }

    def decide_autonomous_step(
        self,
        pil_img: PILImage.Image,
        *,
        goal: str,
        recent_actions: list[str] | None = None,
        dom_elements: list[Any] | None = None,
        rows_text: str = "",
        allow_final_submit: bool = False,
        refine_low_confidence: bool = True,
    ) -> dict[str, Any]:
        """Autonomous goal step router: tries L1 pure-text DOM decision first (0 image upload),
        escalating to L2 15x15 visual grid only when `__need_vision__` is triggered.
        """
        desktop_w, desktop_h = pil_img.size
        submit_rule = (
            ""
            if allow_final_submit
            else " NEVER choose to click irreversible '发布/立即发布/确认支付/删除' buttons."
        )
        decision_criteria = {
            "goal_complete": (
                "The objective in `goal` is ALREADY satisfied on screen (e.g. target table/view "
                "is visible and no further click is required, OR export/save already finished in `recent_actions`)."
            ),
            "confirm_save_dialog": (
                "An OS file-save dialog ('保存(S)'/'Save') or export confirmation modal ('确定'/'确认导出') "
                "is currently open and needs confirmation."
            ),
            "dismiss_popup": (
                "An unsolicited popup, onboarding tour tooltip, or announcement overlay is obstructing "
                "the interface and must be closed."
            ),
            "click_next_ui": (
                "Need to click a visible menu item, tab, filter, or button (e.g. 数据中心, 内容分析, "
                "作品数据, 导出数据, 下载表格) to advance toward `goal`."
            ),
            "scroll_down": (
                "Already on the relevant page for `goal`, but the target table or control is likely "
                "further down below the current viewport."
            ),
            "wait_loading": (
                "The screen is visibly mid-load ('加载中'/'初始化中'/skeleton/spinner) and needs a moment."
            ),
            "cannot_proceed": (
                "Stuck on an unrelated error page, logged-out screen, or no action can advance `goal`."
            ),
        }

        total_ms = 0
        l1_calls = 0
        l2_calls = 0

        # 1) L1 Pure-Text Autopilot Pass (ZERO image upload!) when RapidOCR extracted elements
        if dom_elements:
            capped = _select_candidate_elements(dom_elements, [goal], max_candidates=220)
            by_key = {f"el_{el.id}": el for el in capped}
            dom_criteria = {f"el_{el.id}": "" for el in capped}
            dom_criteria["__need_vision__"] = (
                "Target control is an unlabeled icon (e.g. × / +), blank area, or requires inspecting the screenshot."
            )

            l1_decision_criteria = dict(decision_criteria)
            l1_decision_criteria["need_vision"] = (
                "Pure OCR text is insufficient to judge screen state or locate an unlabeled visual icon -> inspect screenshot."
            )

            header = (
                f"Autonomous Goal: {goal}\n"
                f"Recent Actions Taken: {json.dumps(recent_actions or [], ensure_ascii=False)}"
            )
            input_text = _format_dom_text_context(
                capped,
                rows_text=rows_text,
                desktop_w=desktop_w,
                desktop_h=desktop_h,
                extra_header=header,
            )

            l1_resp = self.query_decisions(
                input_data=input_text,
                questions={
                    "__safety_text": {
                        "type": "noul",
                        "instructions": (
                            "Does the Screen OCR text indicate a CAPTCHA challenge, slider puzzle, "
                            "SMS verification modal, or mandatory QR-code login wall?"
                        ),
                    },
                    "decision": {
                        "type": "choice",
                        "instructions": (
                            "Inspect the Screen OCR layout, `Autonomous Goal`, and `Recent Actions Taken`. "
                            f"What is the single best immediate UI action right now?{submit_rule}"
                        ),
                        "criteria": l1_decision_criteria,
                    },
                    "dom_pick": {
                        "type": "choice",
                        "instructions": (
                            "If clicking a UI control, popup dismiss button, or save/confirm button, "
                            "which OCR element `el_<id>` should be clicked next (without repeating "
                            f"`Recent Actions Taken`)? Select `__need_vision__` if unlabeled.{submit_rule}"
                        ),
                        "criteria": dom_criteria,
                    },
                },
                tier="L1_autopilot_text",
            )
            l1_calls += 1
            total_ms += int(l1_resp["_latency_ms"])
            ans = l1_resp["answers"]

            s_prob = float((ans.get("__safety_text") or {}).get("noul", 0.0))
            if s_prob >= self.settings.decision_safety_halt_prob:
                return {
                    "ok": True,
                    "jev_latency_ms": total_ms,
                    "l1_text_calls": l1_calls,
                    "l2_vision_calls": 0,
                    "safety": {"blocked": True, "captcha_or_login_wall_prob": round(s_prob, 4)},
                    "decision": "cannot_proceed",
                    "decision_confidence": 1.0,
                    "decision_probabilities": {},
                    "target": None,
                }

            dec_ans = ans.get("decision") or {}
            act_choice = str(dec_ans.get("choice") or "need_vision")
            act_conf = float(dec_ans.get("confidence", 0.0))
            act_probs = dec_ans.get("probabilities") or {}

            if act_choice in ("goal_complete", "scroll_down", "wait_loading", "cannot_proceed") and act_conf >= 0.60:
                return {
                    "ok": True,
                    "jev_latency_ms": total_ms,
                    "l1_text_calls": l1_calls,
                    "l2_vision_calls": 0,
                    "safety": {"blocked": False, "captcha_or_login_wall_prob": round(s_prob, 4)},
                    "decision": act_choice,
                    "decision_confidence": round(act_conf, 4),
                    "decision_probabilities": act_probs,
                    "target": None,
                }

            if act_choice in ("click_next_ui", "dismiss_popup", "confirm_save_dialog"):
                dp_ans = ans.get("dom_pick") or {}
                dp_key = str(dp_ans.get("choice") or "")
                dp_conf = float(dp_ans.get("confidence", 0.0))
                if dp_key in by_key and dp_conf >= self.settings.decision_l1_min_confidence:
                    el = by_key[dp_key]
                    return {
                        "ok": True,
                        "jev_latency_ms": total_ms,
                        "l1_text_calls": l1_calls,
                        "l2_vision_calls": 0,
                        "safety": {"blocked": False, "captcha_or_login_wall_prob": round(s_prob, 4)},
                        "decision": act_choice,
                        "decision_confidence": round(act_conf, 4),
                        "decision_probabilities": act_probs,
                        "target": {
                            "tier": "L1_text",
                            "confidence": round(dp_conf, 4),
                            "refined_zoom": False,
                            "matched_element_id": el.id,
                            "matched_text": el.text,
                            "center": dict(el.center),
                            "pixel_box": dict(el.box),
                        },
                    }

        # 2) L2 Visual Grid Escalation (only when OCR was empty or L1 requested vision!)
        g_size = max(4, min(15, int(self.settings.decision_grid_size)))
        grid_jpeg, _, _ = render_numbered_grid_jpeg(pil_img, grid_size=g_size, target_width=1280, quality=80)
        b64_grid = base64.b64encode(grid_jpeg).decode("ascii")

        p1_resp = self.query_decisions(
            input_data=[
                {"type": "image", "mime_type": "image/jpeg", "data": b64_grid},
                {
                    "type": "text",
                    "text": (
                        f"Desktop screenshot with {g_size}x{g_size} grid (A1..{_ROW_LETTERS[g_size - 1]}{g_size}).\n"
                        f"Autonomous Goal: {goal}\n"
                        f"Recent Actions Taken: {json.dumps(recent_actions or [], ensure_ascii=False)}"
                    ),
                },
            ],
            questions={
                "__safety_wall": {
                    "type": "noul",
                    "instructions": (
                        "Ignore the overlaid coordinate grid. Is there a CAPTCHA puzzle, slider "
                        "verification challenge, SMS verification modal, or QR-code login wall?"
                    ),
                },
                "decision": {
                    "type": "choice",
                    "instructions": (
                        "Inspect the screenshot, `Autonomous Goal`, and `Recent Actions Taken`. "
                        f"What is the single best immediate UI action to take right now?{submit_rule}"
                    ),
                    "criteria": decision_criteria,
                },
                "target_cell": {
                    "type": "choice",
                    "instructions": (
                        "If `decision` clicks a UI control, popup close icon (×), or dialog confirm button, "
                        "select the grid cell containing its clickable center; otherwise select `__not_visible__`."
                        f"{submit_rule}"
                    ),
                    "criteria": build_grid_criteria(g_size, include_not_visible=True),
                },
            },
            tier="L2_autopilot_grid_p1",
        )
        l2_calls += 1
        total_ms += int(p1_resp["_latency_ms"])
        p1_ans = p1_resp["answers"]

        s_prob = float((p1_ans.get("__safety_wall") or {}).get("noul", 0.0))
        s_blocked = s_prob >= self.settings.decision_safety_halt_prob

        dec_ans = p1_ans.get("decision") or {}
        act_choice = str(dec_ans.get("choice") or "cannot_proceed")
        act_conf = float(dec_ans.get("confidence", 0.0))
        act_probs = dec_ans.get("probabilities") or {}

        target_info: dict[str, Any] | None = None
        if not s_blocked and act_choice in ("click_next_ui", "dismiss_popup", "confirm_save_dialog"):
            c_ans = p1_ans.get("target_cell") or {}
            coarse = resolve_grid_choice_to_region(
                str(c_ans.get("choice") or ""),
                c_ans.get("probabilities"),
                float(c_ans.get("confidence", 0.0)),
                grid_size=g_size,
                origin_x=0,
                origin_y=0,
                region_w=desktop_w,
                region_h=desktop_h,
                desktop_w=desktop_w,
                desktop_h=desktop_h,
            )
            if coarse is not None:
                best = coarse
                refined = False
                if refine_low_confidence and self.settings.decision_refine_pass2:
                    x0, y0, x1, y1 = compute_grid_pass2_crop_window(
                        desktop_w, desktop_h, coarse["center"], grid_size=g_size
                    )
                    crop_jpeg, _, _ = render_numbered_grid_jpeg(
                        pil_img.crop((x0, y0, x1, y1)),
                        grid_size=g_size,
                        target_width=900,
                        quality=84,
                    )
                    try:
                        p2_resp = self.query_decisions(
                            input_data=[
                                {
                                    "type": "image",
                                    "mime_type": "image/jpeg",
                                    "data": base64.b64encode(crop_jpeg).decode("ascii"),
                                },
                                {
                                    "type": "text",
                                    "text": f"Zoomed crop for goal `{goal}` (action={act_choice}).",
                                },
                            ],
                            questions={
                                "fine_cell": {
                                    "type": "choice",
                                    "instructions": (
                                        f"Select the exact grid cell containing the clickable control "
                                        f"for `{act_choice}` to advance `{goal}`.{submit_rule}"
                                    ),
                                    "criteria": build_grid_criteria(g_size, include_not_visible=True),
                                }
                            },
                            tier="L2_autopilot_grid_p2",
                        )
                        l2_calls += 1
                        total_ms += int(p2_resp["_latency_ms"])
                        f_ans = p2_resp["answers"].get("fine_cell") or {}
                        fine = resolve_grid_choice_to_region(
                            str(f_ans.get("choice") or ""),
                            f_ans.get("probabilities"),
                            float(f_ans.get("confidence", 0.0)),
                            grid_size=g_size,
                            origin_x=x0,
                            origin_y=y0,
                            region_w=(x1 - x0),
                            region_h=(y1 - y0),
                            desktop_w=desktop_w,
                            desktop_h=desktop_h,
                        )
                        if fine is not None:
                            best = fine
                            refined = True
                    except Exception as exc:
                        self.telemetry.warning("Autopilot L2 Pass-2 skipped: %s", exc)

                target_info = {
                    "tier": "L2_grid_2pass" if refined else "L2_grid_1pass",
                    "confidence": best["confidence"],
                    "refined_zoom": refined,
                    "grid_cell": best["cell"],
                    "center": best["center"],
                    "pixel_box": best["pixel_box"],
                    "normalized_box": best["normalized_box"],
                }

        return {
            "ok": True,
            "jev_latency_ms": total_ms,
            "l1_text_calls": l1_calls,
            "l2_vision_calls": l2_calls,
            "safety": {
                "blocked": s_blocked,
                "captcha_or_login_wall_prob": round(s_prob, 4),
            },
            "decision": act_choice,
            "decision_confidence": round(act_conf, 4),
            "decision_probabilities": act_probs,
            "target": target_info,
        }


DECISION_CLIENT = GeminiDecisionClient()
SITE_MEMORY = SiteMemoryStore()

# Backward-compatible aliases
JevClient = GeminiDecisionClient
JEV_CLIENT = DECISION_CLIENT
