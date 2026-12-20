#!/usr/bin/env python3
"""Entrypoint for the JistComputerUse (`jist-computer-use`) MCP server (stdio transport).

Usage:
  .venv/bin/python server.py            # Start MCP server over stdio (used by Antigravity)
  .venv/bin/python server.py --doctor   # Run local X11 & dependency self-check
"""

from __future__ import annotations

import json
import sys

from jist_computer_use.mcp_server import collect_environment_diagnostics, run_stdio_server


def main() -> None:
    if "--doctor" in sys.argv:
        diag = collect_environment_diagnostics()
        print(json.dumps(diag, ensure_ascii=False, indent=2))
        sys.exit(0 if diag["x11"].get("connected") else 1)

    run_stdio_server()


if __name__ == "__main__":
    main()
