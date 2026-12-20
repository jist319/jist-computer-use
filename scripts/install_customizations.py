#!/usr/bin/env python3
"""Install or sync global Antigravity rules and skills from `customizations/` into `~/.gemini/config/`.

By default creates symlinks so edits inside this repository take effect globally right away
and stay version-controlled in Git. Pass `--copy` to copy regular files instead.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_RULE = PROJECT_ROOT / "customizations" / "rules" / "jist-computer-use.md"
SRC_SKILL_DIR = PROJECT_ROOT / "customizations" / "skills" / "jist-computer-use"


def _install_item(src: Path, dst: Path, use_copy: bool) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)

    if use_copy:
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        return "copied"

    dst.symlink_to(src)
    return "symlinked"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install global Antigravity rules & skills for jist-computer-use"
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=Path.home() / ".gemini" / "config",
        help="Target Antigravity global config directory (default: ~/.gemini/config)",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="Copy files instead of creating live symlinks",
    )
    args = parser.parse_args()

    cfg_dir: Path = args.config_dir.expanduser().resolve()
    # Remove legacy human-computer-use symlinks if still present
    for legacy in (cfg_dir / "rules" / "human-computer-use.md", cfg_dir / "skills" / "human-computer-use"):
        if legacy.is_symlink() or legacy.is_file():
            legacy.unlink()

    dst_rule = cfg_dir / "rules" / "jist-computer-use.md"
    dst_skill = cfg_dir / "skills" / "jist-computer-use"

    mode_rule = _install_item(SRC_RULE, dst_rule, use_copy=args.copy)
    mode_skill = _install_item(SRC_SKILL_DIR, dst_skill, use_copy=args.copy)

    print(f"[OK] Global rule  ({mode_rule}) : {dst_rule} -> {SRC_RULE}")
    print(f"[OK] Global skill ({mode_skill}) : {dst_skill} -> {SRC_SKILL_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
