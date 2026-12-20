#!/usr/bin/env python3
"""Environment & performance self-check for JistComputerUse (`jist-computer-use`, does not move the cursor)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jist_computer_use import __version__
from jist_computer_use.config import SETTINGS
from jist_computer_use.mcp_server import collect_environment_diagnostics
from jist_computer_use.screen_dom import extract_screen_dom, prewarm_screen_dom
from jist_computer_use.x11_driver import capture_raw_jpeg_bytes, get_controller


def main() -> int:
    print(f"=== JistComputerUse (jist-computer-use) v{__version__} Environment Doctor ===\n")
    diag = collect_environment_diagnostics()

    ok = True
    x11 = diag["x11"]
    if x11.get("connected"):
        mode_tag = x11.get("mode", "host_physical")
        print(
            f"[OK] X11 Display      : DISPLAY={x11.get('display')} [{mode_tag}] "
            f"({x11['desktop_width']}x{x11['desktop_height']}, "
            f"cursor=({x11['cursor']['x']}, {x11['cursor']['y']}))"
        )
        if mode_tag == "virtual_background":
            print(
                f"     - Agent Chrome   : {x11.get('virtual_chrome_user_data_dir')} "
                f"(host={x11.get('host_display')}, auto_wake={x11.get('auto_start_virtual_display')})"
            )
    else:
        ok = False
        print(f"[FAIL] X11 Display    : DISPLAY={x11.get('display')} -> {x11.get('error')}")

    # Benchmark native biomechanical human trajectory generation (pure math, no XTEST emission)
    t0 = time.perf_counter()
    ctrl = get_controller(num_points=45)
    xy, dt = ctrl.generate_trajectory((100.0, 100.0), (1400.0, 900.0), seed=42)
    traj_ms = (time.perf_counter() - t0) * 1000
    print(f"[OK] Human Kinematics : {len(xy)} trajectory points generated in {traj_ms:.2f} ms")

    # Benchmark mss screenshot capture + Local ONNX Screen DOM (if X11 connected)
    if x11.get("connected"):
        t1 = time.perf_counter()
        jpeg = capture_raw_jpeg_bytes(max_width=1280, max_height=800, quality=68)
        shot_ms = (time.perf_counter() - t1) * 1000
        print(
            f"[OK] Screen Capture   : 1280x800 JPEG ({len(jpeg) / 1024:.1f} KB) captured in {shot_ms:.1f} ms"
        )
        try:
            prewarm_screen_dom(background=False)
            snap = extract_screen_dom(detail="standard", update_cache=False)
            print(
                f"[OK] Local Screen DOM : {len(snap.elements)} UI elements extracted via RapidOCR ONNX in {snap.ocr_ms} ms"
            )
        except Exception as exc:
            ok = False
            print(f"[FAIL] Local Screen DOM: RapidOCR failed -> {exc}")

    # Check OS-specific desktop binaries
    plat = diag.get("platform", "linux")
    if plat == "linux":
        required_bins: tuple[str, ...] = ("xdotool", "wmctrl", "xclip")
        optional_bins: tuple[str, ...] = ("xprop", "google-chrome", "Xtigervnc", "openbox", "xtigervncviewer")
    elif plat == "macos":
        required_bins = ("osascript", "pbcopy", "pbpaste")
        optional_bins = ("google-chrome", "open")
    else:
        required_bins = ("powershell",)
        optional_bins = ("google-chrome", "mstsc", "qwinsta", "cmdkey")

    for b in required_bins:
        p = diag["binaries"].get(b)
        if p:
            print(f"[OK] Binary {b:<10}: {p}")
        else:
            ok = False
            print(f"[FAIL] Binary {b:<8}: MISSING")

    for b in optional_bins:
        p = diag["binaries"].get(b)
        status = "[OK]" if p else "[WARN]"
        print(f"{status} Binary {b:<9}: {p or 'not found'}")

    # Check Gemini Decision 2 configuration
    dec = diag.get("gemini_decision") or diag.get("jev") or {}
    if dec.get("api_key_configured"):
        print(
            f"[OK] Gemini Decision 2: key={dec['api_key_preview']} "
            f"(model={dec['model']}, L2_grid={dec.get('l2_grid_size', '15x15')}, url={dec['base_url']})"
        )
    else:
        print(
            f"[WARN] Gemini Decision: GEMINI_API_KEY not set yet in {dec.get('env_file')} "
            "(paste GEMINI_API_KEY=<your_key> into .env — hot-reloaded automatically)"
        )

    # Check log directory & files
    SETTINGS.log_dir.mkdir(parents=True, exist_ok=True)
    writable = os.access(SETTINGS.log_dir, os.W_OK)
    if writable:
        print(f"[OK] Log Directory    : {SETTINGS.log_dir}")
        print(f"     - Runtime Log    : {SETTINGS.server_log_path}")
        print(f"     - Action JSONL   : {SETTINGS.action_log_path}")
        print(f"     - Error Shots    : {SETTINGS.error_shots_dir}")
    else:
        ok = False
        print(f"[FAIL] Log Directory  : Not writable ({SETTINGS.log_dir})")

    # Check Antigravity global mcp_config.json registration
    mcp_cfg_path = Path.home() / ".gemini" / "config" / "mcp_config.json"
    if mcp_cfg_path.is_file():
        try:
            cfg = json.loads(mcp_cfg_path.read_text(encoding="utf-8"))
            entry = (cfg.get("mcpServers") or {}).get("jist-computer-use") or {}
            expected_server = str(PROJECT_ROOT / "server.py")
            actual_args = entry.get("args") or []
            if expected_server in actual_args:
                print(f"[OK] MCP Registration : {mcp_cfg_path} -> {expected_server}")
            else:
                print(
                    f"[WARN] MCP Registration: {mcp_cfg_path} points to {actual_args} "
                    f"(expected {expected_server})"
                )
        except Exception as exc:
            print(f"[WARN] MCP Registration: Could not parse {mcp_cfg_path} ({exc})")

    print("\nOverall Status:", "READY" if ok else "ISSUES DETECTED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
