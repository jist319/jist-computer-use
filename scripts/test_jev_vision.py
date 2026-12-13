#!/usr/bin/env python3
"""Live X11 desktop vision benchmark for TypeSafe JEV (`jev-1.14.0`).

Captures the current X11 screen (does NOT move the mouse), queries JEV in parallel
for one or more UI targets, prints millisecond latency & pixel coordinates, and saves
an annotated bounding-box preview image to `logs/jev_last_preview.jpg`.

Examples:
  .venv/bin/python scripts/test_jev_vision.py
  .venv/bin/python scripts/test_jev_vision.py --target "浏览器地址栏" --target "上传视频按钮"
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

from human_computer_use.config import SETTINGS, resolve_typesafe_api_key
from human_computer_use.jev_client import JEV_CLIENT, JevConfigError, capture_native_pil


def main() -> int:
    parser = argparse.ArgumentParser(description="Test TypeSafe JEV vision localization on live X11 screen")
    parser.add_argument(
        "--target",
        action="append",
        dest="targets",
        help="UI element description to locate (repeatable)",
    )
    parser.add_argument(
        "--no-refine",
        action="store_true",
        help="Disable Pass-2 native crop zoom refinement",
    )
    args = parser.parse_args()

    api_key = resolve_typesafe_api_key(PROJECT_ROOT / ".env")
    if not api_key:
        print(f"[ACTION REQUIRED] TYPESAFE_API_KEY is not set yet.")
        print(f"Open {PROJECT_ROOT / '.env'} and set:\n  TYPESAFE_API_KEY=<your_typesafe_key>\n")
        return 1

    target_descs = args.targets or [
        "当前活动窗口顶部的标题栏或浏览器地址栏",
        "屏幕左侧或底部的导航栏/任务栏区域",
    ]
    targets = [{"id": f"target_{i}", "description": d} for i, d in enumerate(target_descs)]

    print(f"Capturing live X11 desktop and querying TypeSafe JEV ({SETTINGS.typesafe_model})...")
    t_cap = time.perf_counter()
    pil_img = capture_native_pil()
    cap_ms = (time.perf_counter() - t_cap) * 1000

    try:
        res = JEV_CLIENT.inspect_desktop_frame(
            pil_img,
            targets=targets,
            refine_low_confidence=not args.no_refine,
        )
    except JevConfigError as exc:
        print(f"[ERROR] {exc}")
        return 1

    print(
        f"\n[OK] Screen capture: {cap_ms:.1f} ms ({pil_img.size[0]}x{pil_img.size[1]} -> "
        f"sent {res['sent_image_size']['width']}x{res['sent_image_size']['height']}, "
        f"{res['sent_image_size']['bytes'] / 1024:.1f} KB)"
    )
    print(
        f"[OK] JEV API latency: {res['jev_latency_ms']} ms | model={res.get('model')} | "
        f"usage={res.get('usage')}"
    )
    print(
        f"[OK] Safety check   : blocked={res['safety']['blocked']} "
        f"(captcha/login_wall_prob={res['safety']['captcha_or_login_wall_prob']})\n"
    )

    annotated = pil_img.copy()
    draw = ImageDraw.Draw(annotated)

    for tid, info in res["targets"].items():
        pbox = info["pixel_box"]
        ctr = info["center"]
        status = "ACTIONABLE" if info["actionable"] else "LOW/HIDDEN"
        zoom_tag = " [zoom-refined]" if info["refined_zoom"] else ""
        print(
            f"- [{status}] {info['description']}\n"
            f"    visible_prob={info['visible_prob']:.3f} | confidence={info['confidence']:.3f}{zoom_tag}\n"
            f"    click_center=({ctr['x']}, {ctr['y']}) | box=({pbox['left']}, {pbox['top']})..({pbox['right']}, {pbox['bottom']})"
        )
        color = (0, 230, 118) if info["actionable"] else (255, 171, 0)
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
