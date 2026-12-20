"""Unified cross-platform CLI entrypoint (`jcu` / `jist-computer-use`) for MCP, CLI agents, and HTTP server.

Subcommands:
- (default / `mcp`) : Start MCP server over `stdio` (used by `uvx jist-computer-use` & `mcp_config.json`)
- `doctor`          : Run cross-platform OS driver, RapidOCR, Gemini Decision 2, and permission check
- `install`         : Auto-configure MCP & high-speed playbooks across 9 AI Agents (Antigravity, Claude, Codex, Cursor, Windsurf, ...)
- `serve`           : Start local Streamable HTTP MCP + REST OpenAPI (`/openapi.json`) + Web PiP Monitor (`/monitor`)
- `map`             : Extract pure-text RapidOCR `[#ID]` Screen DOM (for CLI/Bash agents like OpenClaw/Aider)
- `click`           : Click/fill `[#ID]` from Screen DOM
- `flow`            : Run a multi-step `run_smart_flow` JSON playbook from file or inline JSON
- `autopilot`       : Run autonomous goal navigation (`RapidOCR + gemini-decision-2`)
- `windows`         : List open desktop windows & Chrome profiles
- `open-tabs`       : Open URLs reusing single Chrome window per profile
- `desktop`         : Inspect, start, or monitor the isolated background desktop (Linux `:99`, Win RDP, macOS VNC)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__


def _try_warm_daemon_request(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    port: int | None = None,
) -> dict[str, Any] | None:
    """Attempt fast execution against a running local `jcu serve` daemon (`127.0.0.1:8765`)."""
    eff_port = int(port or os.environ.get("JCU_HTTP_PORT", "8765"))
    tok = os.environ.get("JCU_HTTP_TOKEN", "").strip()
    url = f"http://127.0.0.1:{eff_port}{path}"
    headers = {"Content-Type": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25.0) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    return None


def _linux_package_install_hint() -> str:
    import shutil

    if shutil.which("apt-get") or shutil.which("apt"):
        return "sudo apt update && sudo apt install -y xdotool wmctrl xclip x11-utils tigervnc-standalone-server tigervnc-viewer openbox xcompmgr xdg-dbus-proxy"
    if shutil.which("dnf"):
        return "sudo dnf install -y xdotool wmctrl xclip xorg-x11-utils tigervnc-server tigervnc openbox xcompmgr xdg-dbus-proxy"
    if shutil.which("pacman"):
        return "sudo pacman -S --needed xdotool wmctrl xclip xorg-xprop tigervnc openbox xcompmgr xdg-dbus-proxy"
    if shutil.which("zypper"):
        return "sudo zypper install -y xdotool wmctrl xclip xprop tigervnc openbox xdg-dbus-proxy"
    return "Install via your distro package manager: xdotool wmctrl xclip xprop tigervnc openbox"


def write_env_key(gemini_key: str, env_path: Path | None = None) -> Path:
    """Write `GEMINI_API_KEY` into `.env` encoded as clean UTF-8 without BOM (prevents PowerShell UTF-16LE bugs)."""
    from .config import PROJECT_ROOT, _default_user_config_dir

    if env_path is not None:
        target = env_path
    elif (PROJECT_ROOT / "pyproject.toml").is_file() and os.access(PROJECT_ROOT, os.W_OK):
        target = PROJECT_ROOT / ".env"
    else:
        cfg_dir = _default_user_config_dir()
        cfg_dir.mkdir(parents=True, exist_ok=True)
        target = cfg_dir / ".env"

    lines: list[str] = []
    if target.is_file():
        raw_bytes = target.read_bytes()
        for enc in ("utf-8-sig", "utf-16", "utf-8"):
            try:
                lines = raw_bytes.decode(enc).splitlines()
                break
            except UnicodeDecodeError:
                continue

    clean_key = gemini_key.strip().strip("'").strip('"')
    replaced_key = False
    has_display = False
    out_lines: list[str] = []
    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("GEMINI_API_KEY="):
            out_lines.append(f"GEMINI_API_KEY={clean_key}")
            replaced_key = True
        else:
            if stripped.startswith("JCU_DISPLAY="):
                has_display = True
            out_lines.append(ln)
    if not replaced_key:
        out_lines.insert(0, f"GEMINI_API_KEY={clean_key}")
    if not has_display:
        out_lines.append("JCU_DISPLAY=auto")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(out_lines).rstrip() + "\n", encoding="utf-8")
    return target


def _cmd_doctor(as_json: bool = False, open_permissions: bool = False) -> int:
    import subprocess
    from .mcp_server import collect_environment_diagnostics

    diag = collect_environment_diagnostics()
    plat = diag.get("platform", "unknown")
    x11 = diag.get("x11", {})
    gem = diag.get("gemini_decision", {})
    bins = diag.get("binaries", {})

    remediations: list[str] = []
    if plat == "linux":
        missing_req = [b for b in ("xdotool", "wmctrl", "xclip") if not bins.get(b)]
        if missing_req:
            remediations.append(f"Install Linux X11 tools: {_linux_package_install_hint()}")
    elif plat == "macos":
        perms = x11.get("macos_permissions") or {}
        if perms.get("accessibility") is False:
            remediations.append(
                'Grant macOS Accessibility: open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"'
            )
            if open_permissions:
                subprocess.run(
                    ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
                    check=False,
                )
        if perms.get("screen_recording") is False:
            remediations.append(
                'Grant macOS Screen Recording: open "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"'
            )
            if open_permissions:
                subprocess.run(
                    ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"],
                    check=False,
                )
    if not gem.get("api_key_configured"):
        remediations.append(
            "Configure GEMINI_API_KEY (https://aistudio.google.com/apikey) via: jcu config --set-key YOUR_KEY"
        )
    diag["remediations"] = remediations

    if as_json:
        print(json.dumps(diag, ensure_ascii=False, indent=2))
    else:
        print(f"=== JistComputerUse (jist-computer-use) v{__version__} Doctor [{plat}] ===")
        print(
            f"[{'OK' if x11.get('connected') else 'WARN'}] Display        : {x11.get('display')} "
            f"[{x11.get('mode')}] ({x11.get('desktop_width', 0)}x{x11.get('desktop_height', 0)})"
        )
        if x11.get("macos_permissions"):
            perms = x11["macos_permissions"]
            print(
                f"     - macOS Perms  : Accessibility={perms.get('accessibility')}, "
                f"ScreenRecording={perms.get('screen_recording')}"
            )
        print(
            f"[{'OK' if gem.get('api_key_configured') else 'WARN'}] Gemini Decision: "
            f"key={gem.get('api_key_preview')} (model={gem.get('model')}, grid={gem.get('l2_grid_size')})"
        )
        print(f"[OK] Browser Binary : {bins.get('google-chrome')}")
        print(f"[OK] Log Directory  : {diag.get('logs', {}).get('log_dir')}")
        if remediations:
            print("\n--- Recommended Setup Actions ---")
            for r in remediations:
                print(f"  -> {r}")
    return 0 if diag["x11"].get("connected") else 1


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)

    # Backward compatibility with `server.py` (no args -> stdio MCP; `--doctor` -> JSON diagnostics)
    if not args_list:
        from .mcp_server import run_stdio_server

        run_stdio_server()
        return 0

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if args_list == ["--doctor"]:
        return _cmd_doctor(as_json=True)
    if args_list in (["-V"], ["--version"]):
        print(f"jist-computer-use {__version__}")
        return 0

    parser = argparse.ArgumentParser(
        prog="jcu",
        description=f"JistComputerUse (jist-computer-use v{__version__}) — Universal Cross-Platform Desktop Autopilot",
    )
    sub = parser.add_subparsers(dest="subcmd")

    sub.add_parser("mcp", help="Run MCP server over stdio (default when no subcommand is given)")

    p_doc = sub.add_parser("doctor", help="Run cross-platform desktop, RapidOCR, & API health check")
    p_doc.add_argument("--json", action="store_true", help="Output raw JSON diagnostics")
    p_doc.add_argument(
        "--open-permissions",
        action="store_true",
        help="On macOS, open System Settings Privacy panes if Accessibility/Screen Recording is missing",
    )

    p_cfg = sub.add_parser("config", help="Safely write UTF-8 .env settings across Windows/macOS/Linux")
    p_cfg.add_argument("--set-key", required=True, help="Save GEMINI_API_KEY into UTF-8 .env (hot-reloaded)")

    p_inst = sub.add_parser(
        "install",
        help="Install MCP config & high-speed playbooks into AI Agents (Antigravity, Claude, Codex, Cursor, Windsurf, ...)",
    )
    p_inst.add_argument(
        "--agent",
        default="auto",
        help="Comma-separated agents, 'auto' (detected on machine), or 'all'",
    )
    p_inst.add_argument(
        "--mode",
        choices=("auto", "local", "uvx"),
        default="auto",
        help="MCP command mode ('local' venv python vs portable 'uvx jist-computer-use')",
    )
    p_inst.add_argument("--symlink", action="store_true", help="Symlink skills/rules on POSIX")
    p_inst.add_argument("--dry-run", action="store_true", help="Preview targets without writing files")
    p_inst.add_argument("--list", action="store_true", help="List all supported AI Agent targets")

    p_srv = sub.add_parser(
        "serve",
        help="Start local Streamable HTTP MCP + REST OpenAPI (/openapi.json) + Web PiP Monitor (/monitor)",
    )
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--token", default="", help="Optional Bearer token (or set JCU_HTTP_TOKEN)")

    p_map = sub.add_parser("map", help="Extract pure-text RapidOCR [#ID] Screen DOM")
    p_map.add_argument("--query", default=None, help="Filter rows matching keywords")
    p_map.add_argument("--json", action="store_true", help="Output full JSON payload")

    p_clk = sub.add_parser("click", help="Click (and optionally fill) [#ID] from `jcu map`")
    p_clk.add_argument("element_id", type=int)
    p_clk.add_argument("--fill", default=None, help="Text to type/paste after clicking")
    p_clk.add_argument("--offset-x", type=int, default=0)
    p_clk.add_argument("--offset-y", type=int, default=0)
    p_clk.add_argument("--enter", action="store_true")

    p_flow = sub.add_parser("flow", help="Execute a multi-step `run_smart_flow` JSON file or string")
    p_flow.add_argument("spec", help="Path to JSON file or inline JSON (`{\"steps\": [...]}` or `[...]`)")
    p_flow.add_argument("--site", default=None)
    p_flow.add_argument("--allow-final-submit", action="store_true")

    p_auto = sub.add_parser("autopilot", help="Run autonomous goal navigation via RapidOCR + Gemini Decision 2")
    p_auto.add_argument("goal", help="Natural-language navigation/export goal")
    p_auto.add_argument("--max-steps", type=int, default=7)
    p_auto.add_argument("--window-id", type=int, default=None)

    sub.add_parser("windows", help="List open desktop windows and Chrome profiles")

    p_tabs = sub.add_parser("open-tabs", help="Open URLs in Chrome reusing single window per profile")
    p_tabs.add_argument("urls", nargs="+")
    p_tabs.add_argument("--profile", default=None)
    p_tabs.add_argument("--replace-tabs", action="store_true")

    p_desk = sub.add_parser(
        "desktop",
        help="Manage isolated background desktop (Linux :99, Windows RDP, macOS VNC)",
    )
    p_desk.add_argument("action", choices=("status", "start", "monitor"), nargs="?", default="status")

    ns = parser.parse_args(args_list)

    if ns.subcmd == "mcp":
        from .mcp_server import run_stdio_server

        run_stdio_server()
        return 0

    if ns.subcmd == "doctor":
        return _cmd_doctor(as_json=ns.json, open_permissions=ns.open_permissions)

    if ns.subcmd == "config":
        saved = write_env_key(ns.set_key)
        print(f"[OK] Saved GEMINI_API_KEY into {saved} (UTF-8, hot-reloaded immediately)")
        return 0

    if ns.subcmd == "install":
        from .installer import get_agent_specs, install_for_agents

        if ns.list:
            for name, spec in get_agent_specs().items():
                detected = spec.detect_dir.exists() or spec.mcp_config_path.exists()
                tag = "DETECTED" if detected else "available"
                print(f"  {name:<15} [{tag:<9}] {spec.label} -> {spec.mcp_config_path}")
            return 0
        res = install_for_agents(
            ns.agent,
            mode=ns.mode,
            use_symlinks=ns.symlink,
            dry_run=ns.dry_run,
        )
        for item in res["installed_agents"]:
            prefix = "[DRY-RUN]" if ns.dry_run else "[OK]"
            print(f"{prefix} {item['label']} ({item['agent']}) -> {item['mcp_config']}")
            if item.get("skill"):
                print(f"     - Skill : {item['skill']}")
            if item.get("rule"):
                print(f"     - Rule  : {item['rule']}")
        return 0

    if ns.subcmd == "serve":
        from .http_server import run_http_server

        print(
            f"[JCU v{__version__}] Listening on http://{ns.host}:{ns.port} "
            f"(OpenAPI: /openapi.json | MCP: /mcp | PiP Monitor: /monitor)",
            file=sys.stderr,
        )
        run_http_server(host=ns.host, port=ns.port, token=ns.token)
        return 0

    if ns.subcmd == "map":
        warm = _try_warm_daemon_request("POST", "/v1/screen-map", {"query_filter": ns.query})
        if warm is None:
            from .screen_dom import extract_screen_dom, format_screen_map_payload

            snap = extract_screen_dom(detail="high")
            warm = format_screen_map_payload(snap, query_filter=ns.query)
        if ns.json:
            print(json.dumps(warm, ensure_ascii=False, indent=2))
        else:
            print(warm.get("rows_view") or json.dumps(warm, ensure_ascii=False))
        return 0

    if ns.subcmd == "click":
        req_body = {
            "element_id": ns.element_id,
            "then_type_text": ns.fill,
            "offset_x": ns.offset_x,
            "offset_y": ns.offset_y,
            "press_enter": ns.enter,
        }
        res = _try_warm_daemon_request("POST", "/v1/click-element", req_body)
        if res is None:
            from .screen_dom import extract_screen_dom
            from .smart_flow import actuate_screen_element

            extract_screen_dom(detail="high")
            res = actuate_screen_element(
                ns.element_id,
                offset_x=ns.offset_x,
                offset_y=ns.offset_y,
                then_type_text=ns.fill,
                press_enter=ns.enter,
            )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if ns.subcmd == "flow":
        p = Path(ns.spec)
        raw_obj = json.loads(p.read_text(encoding="utf-8") if p.is_file() else ns.spec)
        if isinstance(raw_obj, list):
            steps = raw_obj
            site = ns.site
            allow_sub = ns.allow_final_submit
        else:
            steps = list(raw_obj.get("steps") or [])
            site = ns.site or raw_obj.get("site")
            allow_sub = ns.allow_final_submit or bool(raw_obj.get("allow_final_submit", False))
        res = _try_warm_daemon_request(
            "POST",
            "/v1/smart-flow",
            {"steps": steps, "site": site, "allow_final_submit": allow_sub},
        )
        if res is None:
            from .smart_flow import execute_smart_flow

            res = execute_smart_flow(steps=steps, site=site, allow_final_submit=allow_sub)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if ns.subcmd == "autopilot":
        res = _try_warm_daemon_request(
            "POST",
            "/v1/autopilot",
            {"goal": ns.goal, "max_steps": ns.max_steps, "window_id": ns.window_id},
        )
        if res is None:
            from .desktop_ops import activate_window_impl
            from .smart_flow import execute_autonomous_goal_loop

            if ns.window_id is not None:
                activate_window_impl(window_id=ns.window_id)
            res = execute_autonomous_goal_loop(goal=ns.goal, max_steps=ns.max_steps)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if ns.subcmd == "windows":
        res = _try_warm_daemon_request("GET", "/v1/windows")
        if res is None:
            from .desktop_ops import list_windows_data

            res = {"ok": True, **list_windows_data()}
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if ns.subcmd == "open-tabs":
        res = _try_warm_daemon_request(
            "POST",
            "/v1/open-tabs",
            {
                "urls": ns.urls,
                "profile": ns.profile,
                "replace_tabs": True if ns.replace_tabs else None,
            },
        )
        if res is None:
            from .desktop_ops import open_chrome_tabs_impl

            res = open_chrome_tabs_impl(
                urls=ns.urls,
                profile=ns.profile,
                replace_tabs=True if ns.replace_tabs else None,
            )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if ns.subcmd == "desktop":
        from .isolated_desktop import (
            ensure_isolated_session_running,
            get_isolated_desktop_status,
            load_or_create_isolated_session_config,
            open_cross_platform_pip_monitor,
        )

        if ns.action == "status":
            print(json.dumps(get_isolated_desktop_status(), ensure_ascii=False, indent=2))
            return 0
        if ns.action == "start":
            ok = ensure_isolated_session_running()
            print(json.dumps({"ok": ok, **get_isolated_desktop_status()}, ensure_ascii=False, indent=2))
            return 0 if ok else 1
        if ns.action == "monitor":
            cfg = load_or_create_isolated_session_config()
            res = open_cross_platform_pip_monitor(
                host=cfg.get("host", "127.0.0.1"),
                port=int(cfg.get("port", 8766)),
                token=str(cfg.get("token", "")),
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

    return 0
