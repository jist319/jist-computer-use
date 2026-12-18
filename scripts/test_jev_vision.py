#!/usr/bin/env python3
"""Live X11 desktop benchmark for Gemini Decision 2 (L1 pure-text DOM + L2 15x15 visual grid).

Captures the current X11 screen (does NOT move the mouse), runs L1 pure-text RapidOCR
decision (and on-demand or forced L2 15x15 two-pass visual grid grounding), prints
millisecond latency, tier used, token usage, and saves an annotated preview image to
`logs/jev_last_preview.jpg`.

Examples:
  .venv/bin/python scripts/test_jev_vision.py
  .venv/bin/python scripts/test_jev_vision.py --target "浏览器地址栏" --force-l2-grid
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from PIL import ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from human_computer_use.config import SETTINGS, resolve_gemini_api_key
from human_computer_use.decision_client import (
    DECISION_CLIENT,
    DecisionConfigError,
    capture_native_pil,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Test Gemini Decision 2 L1 pure-text & L2 15x15 visual grid on live X11 screen"
    )
    parser.add_argument(
        "--target",
        action="append",
        dest="targets",
        help="UI element description to locate (repeatable)",
    )
    parser.add_argument(
        "--force-l2-grid",
        action="store_true",
        help="Skip L1 pure-text RapidOCR and benchmark L2 15x15 visual grid grounding directly",
    )
    parser.add_argument(
        "--no-refine",
        action="store_true",
        help="Disable L2 Pass-2 native crop grid refinement",
    )
    args = parser.parse_args()

    api_key = resolve_gemini_api_key(PROJECT_ROOT / ".env")
    if not api_key:
        print("[ACTION REQUIRED] GEMINI_API_KEY is not set yet.")
        print(f"Open {PROJECT_ROOT / '.env'} and set:\n  GEMINI_API_KEY=<your_gemini_api_key>\n")
        return 1

    target_descs = args.targets or [
        "当前活动窗口顶部的标题栏或浏览器标签文字",
        "窗口右上角的关闭按钮(×)或控制图标",
    ]
    targets = [{"id": f"target_{i}", "description": d} for i, d in enumerate(target_descs)]

    print(
        f"Capturing live X11 desktop and querying Gemini Decision 2 ({SETTINGS.gemini_decision_model}, "
        f"use_l1_dom={not args.force_l2_grid})..."
    )
    t_cap = time.perf_counter()
    pil_img = capture_native_pil()
    cap_ms = (time.perf_counter() - t_cap) * 1000

    try:
        res = DECISION_CLIENT.inspect_desktop_frame(
            pil_img,
            targets=targets,
            use_screen_dom_l1=not args.force_l2_grid,
            refine_low_confidence=not args.no_refine,
        )
    except DecisionConfigError as exc:
        print(f"[ERROR] {exc}")
        return 1

    sent_kb = res["sent_image_size"]["bytes"] / 1024
    print(
        f"\n[OK] Screen capture  : {cap_ms:.1f} ms ({pil_img.size[0]}x{pil_img.size[1]} -> "
        f"uploaded image: {res['sent_image_size']['width']}x{res['sent_image_size']['height']}, {sent_kb:.1f} KB)"
    )
    print(
        f"[OK] Decision latency: {res['decision_latency_ms']} ms | model={res.get('model')} | "
        f"L1_text_calls={res.get('l1_text_calls')} | L2_vision_calls={res.get('l2_vision_calls')} | "
        f"usage={res.get('usage')}"
    )
    print(
        f"[OK] Safety check    : blocked={res['safety']['blocked']} "
        f"(captcha/login_wall_prob={res['safety']['captcha_or_login_wall_prob']})\n"
    )

    annotated = pil_img.copy()
    draw = ImageDraw.Draw(annotated)

    for _tid, info in res["targets"].items():
        pbox = info["pixel_box"]
        ctr = info["center"]
        status = "ACTIONABLE" if info["actionable"] else "LOW/HIDDEN"
        tier_tag = info.get("tier", "unknown")
        matched_note = (
            f" | ocr=#{info['matched_element_id']} \"{info['matched_text']}\""
            if info.get("matched_element_id") is not None
            else (f" | cell={info['grid_cell']}" if info.get("grid_cell") else "")
        )
        print(
            f"- [{status}] [{tier_tag}] {info['description']}\n"
            f"    visible_prob={info['visible_prob']:.3f} | confidence={info['confidence']:.3f}{matched_note}\n"
            f"    click_center=({ctr['x']}, {ctr['y']}) | box=({pbox['left']}, {pbox['top']})..({pbox['right']}, {pbox['bottom']})"
        )
        color = (0, 230, 118) if info["actionable"] else (255, 171, 0)
        if pbox["right"] > pbox["left"] and pbox["bottom"] > pbox["top"]:
            draw.rectangle(
                [pbox["left"], pbox["top"], pbox["right"], pbox["bottom"]],
                outline=color,
                width=4,
            )
        r = 9
        draw.ellipse([ctr["x"] - r, ctr["y"] - r, ctr["x"] + r, ctr["y"] + r], fill=(255, 61, 0))

    SETTINGS.log_dir.mkdir(parents=True, exist_ok=True)
    preview_path = SETTINGS.log_dir / "jev_last_preview.jpg"
    annotated.save(preview_path, format="JPEG", quality=84)
    print(f"\nSaved annotated bounding-box preview -> {preview_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
