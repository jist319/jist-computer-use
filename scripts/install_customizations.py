#!/usr/bin/env python3
"""Install or sync JistComputerUse MCP config, rules, and skills across AI Agents.

Backward-compatible wrapper around `jist_computer_use.installer.install_for_agents`:
- Defaults to installing for Google Antigravity with live symlinks on Linux/macOS (`--copy` copies regular files).
- Pass `--agent all` (or `--agent claude-code,codex,cursor,windsurf,...`) to configure other AI Agents too!
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jist_computer_use.installer import SUPPORTED_AGENTS, install_for_agents


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install JistComputerUse MCP config, rules & skills for Antigravity and other AI Agents"
    )
    parser.add_argument(
        "--agent",
        default="antigravity",
        help=f"Target agent(s): 'auto', 'all', or comma-separated ({', '.join(SUPPORTED_AGENTS)})",
    )
    parser.add_argument(
        "--mode",
        choices=("auto", "local", "uvx"),
        default="auto",
        help="MCP launch mode ('local' venv vs portable 'uvx jist-computer-use')",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="Copy files instead of creating live symlinks on POSIX",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview installation paths without modifying disk",
    )
    args = parser.parse_args()

    res = install_for_agents(
        args.agent,
        mode=args.mode,
        use_symlinks=not args.copy,
        dry_run=args.dry_run,
    )
    for item in res["installed_agents"]:
        tag = "[DRY-RUN]" if args.dry_run else "[OK]"
        print(f"{tag} {item['label']} ({item['agent']})")
        print(f"     - MCP Config : {item['mcp_config']}")
        if item.get("rule"):
            print(f"     - Rule       : {item['rule']}")
        if item.get("skill"):
            print(f"     - Skill      : {item['skill']}")
    if res.get("desktop_icon_registered"):
        print("[OK] Desktop icon : ~/.local/share/applications/jist-computer-use.desktop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
