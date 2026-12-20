#!/usr/bin/env python3
"""Entrypoint for JistComputerUse (`jist-computer-use` / `jcu`).

Supports:
  python server.py              # Start MCP server over stdio (default for MCP clients)
  python server.py --doctor     # Run cross-platform JSON diagnostics
  jcu install --agent all       # Configure MCP + Skills across all AI Agents
  jcu serve --port 8765         # Start HTTP OpenAPI + Streamable MCP + Web PiP server
  jcu map / click / flow / ...  # Direct CLI subcommands for terminal agents
"""

from __future__ import annotations

import sys

from jist_computer_use.cli import main as cli_main


def main() -> None:
    rc = cli_main()
    if rc:
        sys.exit(rc)


if __name__ == "__main__":
    main()
