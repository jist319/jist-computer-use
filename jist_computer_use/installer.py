"""Universal Multi-Agent MCP & Skill Installer (`jcu install`) across Linux, Windows, and macOS.

Configures `jist-computer-use` (both MCP server entry AND high-speed playbooks/skills/rules) for:
- `antigravity`    : Google Antigravity (`~/.gemini/config/mcp_config.json` + `rules/` + `skills/`)
- `claude-code`    : Anthropic Claude Code (`~/.claude.json` + `~/.claude/skills/jist-computer-use/SKILL.md`)
- `claude-desktop` : Claude Desktop (`claude_desktop_config.json` on Win/macOS/Linux)
- `codex`          : OpenAI Codex CLI (`~/.codex/config.toml` + `~/.codex/skills/jist-computer-use/SKILL.md`)
- `cursor`         : Cursor IDE (`~/.cursor/mcp.json` + `~/.cursor/rules/jist-computer-use.mdc`)
- `windsurf`       : Windsurf IDE (`~/.codeium/windsurf/mcp_config.json` + `skills/jist-computer-use/SKILL.md`)
- `gemini-cli`     : Google Gemini CLI (`~/.gemini/settings.json` + `~/.gemini/skills/jist-computer-use/SKILL.md`)
- `vscode`         : VS Code GitHub Copilot Agent (`mcp.json`)
- `cline`          : Cline / Roo Code (`cline_mcp_settings.json`)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .backends import current_platform
from .config import PROJECT_ROOT, resolve_gemini_api_key
from .playbooks import UNIVERSAL_RULE_MD, get_rule_markdown, get_skill_markdown

InstallMode = Literal["auto", "local", "uvx"]

SUPPORTED_AGENTS: tuple[str, ...] = (
    "antigravity",
    "claude-code",
    "claude-desktop",
    "codex",
    "cursor",
    "windsurf",
    "gemini-cli",
    "vscode",
    "cline",
    "roo-code",
    "trae",
)


@dataclass(frozen=True)
class AgentTargetSpec:
    name: str
    label: str
    detect_dir: Path
    mcp_config_path: Path
    config_format: Literal["mcpServers_json", "vscode_servers_json", "codex_toml"]
    skill_path: Path | None = None
    rule_path: Path | None = None
    rule_format: Literal["md", "cursor_mdc", "antigravity_md"] = "md"


def _vscode_user_dir(home: Path, plat: str) -> Path:
    if plat == "windows":
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
        return appdata / "Code" / "User"
    if plat == "darwin" or plat == "macos":
        return home / "Library" / "Application Support" / "Code" / "User"
    return home / ".config" / "Code" / "User"


def _claude_desktop_dir(home: Path, plat: str) -> Path:
    if plat == "windows":
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
        return appdata / "Claude"
    if plat == "macos":
        return home / "Library" / "Application Support" / "Claude"
    return home / ".config" / "Claude"


def get_agent_specs(home_dir: Path | None = None, platform_name: str | None = None) -> dict[str, AgentTargetSpec]:
    """Build cross-platform configuration path specs for all 9 supported AI Agent hosts."""
    home = (home_dir or Path.home()).expanduser().resolve()
    plat = platform_name or current_platform()
    vs_user = _vscode_user_dir(home, plat)
    claude_desk = _claude_desktop_dir(home, plat)
    cline_dir = vs_user / "globalStorage" / "saoudrizwan.claude-dev" / "settings"
    roo_dir = vs_user / "globalStorage" / "rooveterinaryinc.roo-cline" / "settings"
    if plat == "windows":
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
        trae_dir = appdata / "Trae" / "User"
    elif plat in ("darwin", "macos"):
        trae_dir = home / "Library" / "Application Support" / "Trae" / "User"
    else:
        trae_dir = home / ".config" / "Trae" / "User"

    specs = [
        AgentTargetSpec(
            name="antigravity",
            label="Google Antigravity",
            detect_dir=home / ".gemini" / "config",
            mcp_config_path=home / ".gemini" / "config" / "mcp_config.json",
            config_format="mcpServers_json",
            skill_path=home / ".gemini" / "config" / "skills" / "jist-computer-use" / "SKILL.md",
            rule_path=home / ".gemini" / "config" / "rules" / "jist-computer-use.md",
            rule_format="antigravity_md",
        ),
        AgentTargetSpec(
            name="claude-code",
            label="Anthropic Claude Code",
            detect_dir=home / ".claude",
            mcp_config_path=home / ".claude.json",
            config_format="mcpServers_json",
            skill_path=home / ".claude" / "skills" / "jist-computer-use" / "SKILL.md",
        ),
        AgentTargetSpec(
            name="claude-desktop",
            label="Anthropic Claude Desktop",
            detect_dir=claude_desk,
            mcp_config_path=claude_desk / "claude_desktop_config.json",
            config_format="mcpServers_json",
        ),
        AgentTargetSpec(
            name="codex",
            label="OpenAI Codex CLI",
            detect_dir=home / ".codex",
            mcp_config_path=home / ".codex" / "config.toml",
            config_format="codex_toml",
            skill_path=home / ".codex" / "skills" / "jist-computer-use" / "SKILL.md",
        ),
        AgentTargetSpec(
            name="cursor",
            label="Cursor IDE",
            detect_dir=home / ".cursor",
            mcp_config_path=home / ".cursor" / "mcp.json",
            config_format="mcpServers_json",
            rule_path=home / ".cursor" / "rules" / "jist-computer-use.mdc",
            rule_format="cursor_mdc",
        ),
        AgentTargetSpec(
            name="windsurf",
            label="Windsurf IDE",
            detect_dir=home / ".codeium" / "windsurf",
            mcp_config_path=home / ".codeium" / "windsurf" / "mcp_config.json",
            config_format="mcpServers_json",
            skill_path=home / ".codeium" / "windsurf" / "skills" / "jist-computer-use" / "SKILL.md",
        ),
        AgentTargetSpec(
            name="gemini-cli",
            label="Google Gemini CLI",
            detect_dir=home / ".gemini",
            mcp_config_path=home / ".gemini" / "settings.json",
            config_format="mcpServers_json",
            skill_path=home / ".gemini" / "skills" / "jist-computer-use" / "SKILL.md",
        ),
        AgentTargetSpec(
            name="vscode",
            label="VS Code GitHub Copilot Agent",
            detect_dir=vs_user,
            mcp_config_path=vs_user / "mcp.json",
            config_format="vscode_servers_json",
            rule_path=vs_user / "prompts" / "jist-computer-use.instructions.md",
        ),
        AgentTargetSpec(
            name="cline",
            label="Cline (VS Code)",
            detect_dir=cline_dir,
            mcp_config_path=cline_dir / "cline_mcp_settings.json",
            config_format="mcpServers_json",
        ),
        AgentTargetSpec(
            name="roo-code",
            label="Roo Code (VS Code)",
            detect_dir=roo_dir,
            mcp_config_path=roo_dir / "mcp_settings.json",
            config_format="mcpServers_json",
        ),
        AgentTargetSpec(
            name="trae",
            label="Trae IDE",
            detect_dir=trae_dir,
            mcp_config_path=trae_dir / "mcp.json",
            config_format="mcpServers_json",
            rule_path=home / ".trae" / "rules" / "jist-computer-use.md",
        ),
    ]
    return {s.name: s for s in specs}


def build_mcp_server_entry(
    mode: InstallMode = "auto",
    *,
    gemini_api_key: str | None = None,
) -> dict[str, Any]:
    """Construct the cross-platform `command` + `args` + `env` block for `jist-computer-use`."""
    is_editable_repo = (PROJECT_ROOT / "server.py").is_file()
    eff_mode: Literal["local", "uvx"]
    if mode == "auto":
        eff_mode = "local" if is_editable_repo else ("uvx" if shutil.which("uvx") else "local")
    else:
        eff_mode = mode

    if eff_mode == "uvx":
        cmd = "uvx"
        args = ["jist-computer-use"]
    elif is_editable_repo:
        cmd = sys.executable
        args = [str((PROJECT_ROOT / "server.py").resolve())]
    else:
        jcu_bin = shutil.which("jist-computer-use") or shutil.which("jcu")
        if jcu_bin:
            cmd = jcu_bin
            args = []
        else:
            cmd = sys.executable
            args = ["-m", "jist_computer_use.cli", "mcp"]

    env: dict[str, str] = {}
    plat = current_platform()
    if plat == "linux":
        local_bin = str(Path.home() / ".local" / "bin")
        env["PATH"] = f"{local_bin}:/usr/local/bin:/usr/bin:/bin"
    elif plat == "macos":
        local_bin = str(Path.home() / ".local" / "bin")
        env["PATH"] = f"{local_bin}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

    key = (gemini_api_key if gemini_api_key is not None else resolve_gemini_api_key()).strip()
    if key and not is_editable_repo:
        env["GEMINI_API_KEY"] = key

    entry: dict[str, Any] = {"command": cmd, "args": args}
    if env:
        entry["env"] = env
    return entry


def _merge_json_mcp_config(
    path: Path,
    server_entry: dict[str, Any],
    *,
    root_key: Literal["mcpServers", "servers"],
    dry_run: bool = False,
) -> None:
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    container = data.get(root_key)
    if not isinstance(container, dict):
        container = {}
        data[root_key] = container

    entry_copy = dict(server_entry)
    if root_key == "servers":
        entry_copy = {"type": "stdio", **entry_copy}
    container["jist-computer-use"] = entry_copy

    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _merge_codex_toml_config(
    path: Path,
    server_entry: dict[str, Any],
    *,
    dry_run: bool = False,
) -> None:
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    # Remove any prior [mcp_servers.jist-computer-use] / [mcp_servers."jist-computer-use"] section cleanly
    pattern = re.compile(
        r'(?ms)^\[mcp_servers\.(?:"jist-computer-use"|jist-computer-use)(?:\.env)?\]\n.*?(?=^\[|\Z)'
    )
    cleaned = pattern.sub("", existing).rstrip()

    cmd_escaped = json.dumps(str(server_entry["command"]))
    args_escaped = json.dumps([str(a) for a in server_entry.get("args", [])])
    lines = [
        '[mcp_servers."jist-computer-use"]',
        f"command = {cmd_escaped}",
        f"args = {args_escaped}",
    ]
    env_map = server_entry.get("env") or {}
    if env_map:
        lines.append("")
        lines.append('[mcp_servers."jist-computer-use".env]')
        for k, v in env_map.items():
            lines.append(f"{k} = {json.dumps(str(v))}")

    new_text = (cleaned + "\n\n" + "\n".join(lines) + "\n").lstrip()
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new_text, encoding="utf-8")


def _format_rule_for_target(fmt: str) -> str:
    if fmt == "cursor_mdc":
        return (
            "---\n"
            "description: High-speed zero-CDP desktop & creator-platform rules for jist-computer-use MCP\n"
            "globs:\n"
            "alwaysApply: true\n"
            "---\n\n"
            + UNIVERSAL_RULE_MD
        )
    if fmt == "antigravity_md":
        return get_rule_markdown()
    return UNIVERSAL_RULE_MD


def _install_linux_desktop_icon(home: Path) -> bool:
    if current_platform() != "linux":
        return False
    icon_png = PROJECT_ROOT / "assets" / "icon.png"
    icon_svg = PROJECT_ROOT / "assets" / "icon.svg"
    if not icon_png.is_file():
        return False
    try:
        hicolor_base = home / ".local" / "share" / "icons" / "hicolor"
        dst_png = hicolor_base / "256x256" / "apps" / "jist-computer-use.png"
        dst_png.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon_png, dst_png)
        if icon_svg.is_file():
            dst_svg = hicolor_base / "scalable" / "apps" / "jist-computer-use.svg"
            dst_svg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(icon_svg, dst_svg)
        apps_dir = home / ".local" / "share" / "applications"
        apps_dir.mkdir(parents=True, exist_ok=True)
        monitor_py = PROJECT_ROOT / "scripts" / "agent_monitor.py"
        (apps_dir / "jist-computer-use.desktop").write_text(
            "[Desktop Entry]\n"
            "Version=1.0\n"
            "Type=Application\n"
            "Name=JistComputerUse Monitor\n"
            "Comment=JistComputerUse Background Desktop PiP Monitor\n"
            f"Exec=/usr/bin/python3 {monitor_py}\n"
            f"Icon={icon_png}\n"
            "Terminal=false\n"
            "Categories=Utility;Development;\n"
            "StartupWMClass=JistComputerUse\n"
            "NoDisplay=true\n",
            encoding="utf-8",
        )
        if shutil.which("gtk-update-icon-cache"):
            subprocess.run(
                ["gtk-update-icon-cache", "-f", "-t", str(hicolor_base)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        return True
    except OSError:
        return False


def install_for_agents(
    agents: list[str] | str = "auto",
    *,
    mode: InstallMode = "auto",
    home_dir: Path | None = None,
    platform_name: str | None = None,
    use_symlinks: bool = False,
    dry_run: bool = False,
    gemini_api_key: str | None = None,
) -> dict[str, Any]:
    """Install `jist-computer-use` MCP config + high-speed skills/rules into target AI Agents."""
    home = (home_dir or Path.home()).expanduser().resolve()
    plat = platform_name or current_platform()
    specs = get_agent_specs(home_dir=home, platform_name=plat)

    if isinstance(agents, str):
        raw_tokens = [t.strip().lower() for t in agents.split(",") if t.strip()]
    else:
        raw_tokens = [str(t).strip().lower() for t in agents if str(t).strip()]

    if not raw_tokens or raw_tokens == ["auto"]:
        selected = [
            name
            for name, spec in specs.items()
            if spec.detect_dir.exists() or spec.mcp_config_path.exists()
        ]
        if not selected:
            selected = ["antigravity"]
    elif "all" in raw_tokens:
        selected = list(SUPPORTED_AGENTS)
    else:
        unknown = [t for t in raw_tokens if t not in specs]
        if unknown:
            raise ValueError(
                f"Unknown agent(s): {unknown}. Supported: {', '.join(SUPPORTED_AGENTS)}, auto, all"
            )
        selected = raw_tokens

    server_entry = build_mcp_server_entry(mode=mode, gemini_api_key=gemini_api_key)
    skill_md = get_skill_markdown()
    installed_results: list[dict[str, Any]] = []

    src_skill_dir = PROJECT_ROOT / "customizations" / "skills" / "jist-computer-use"
    src_rule_file = PROJECT_ROOT / "customizations" / "rules" / "jist-computer-use.md"

    for name in selected:
        spec = specs[name]
        if spec.config_format == "mcpServers_json":
            _merge_json_mcp_config(
                spec.mcp_config_path, server_entry, root_key="mcpServers", dry_run=dry_run
            )
        elif spec.config_format == "vscode_servers_json":
            _merge_json_mcp_config(
                spec.mcp_config_path, server_entry, root_key="servers", dry_run=dry_run
            )
        elif spec.config_format == "codex_toml":
            _merge_codex_toml_config(spec.mcp_config_path, server_entry, dry_run=dry_run)

        written_skill: str | None = None
        if spec.skill_path is not None:
            written_skill = str(spec.skill_path)
            if not dry_run:
                skill_dir = spec.skill_path.parent
                if use_symlinks and plat != "windows" and src_skill_dir.is_dir():
                    skill_dir.parent.mkdir(parents=True, exist_ok=True)
                    if skill_dir.is_symlink() or skill_dir.is_file():
                        skill_dir.unlink()
                    elif skill_dir.is_dir():
                        shutil.rmtree(skill_dir)
                    skill_dir.symlink_to(src_skill_dir)
                else:
                    if skill_dir.is_symlink():
                        skill_dir.unlink()
                    skill_dir.mkdir(parents=True, exist_ok=True)
                    spec.skill_path.write_text(skill_md, encoding="utf-8")

        written_rule: str | None = None
        if spec.rule_path is not None:
            written_rule = str(spec.rule_path)
            if not dry_run:
                spec.rule_path.parent.mkdir(parents=True, exist_ok=True)
                if (
                    use_symlinks
                    and plat != "windows"
                    and spec.rule_format == "antigravity_md"
                    and src_rule_file.is_file()
                ):
                    if spec.rule_path.is_symlink() or spec.rule_path.is_file():
                        spec.rule_path.unlink()
                    spec.rule_path.symlink_to(src_rule_file)
                else:
                    if spec.rule_path.is_symlink():
                        spec.rule_path.unlink()
                    spec.rule_path.write_text(
                        _format_rule_for_target(spec.rule_format), encoding="utf-8"
                    )

        installed_results.append(
            {
                "agent": name,
                "label": spec.label,
                "mcp_config": str(spec.mcp_config_path),
                "skill": written_skill,
                "rule": written_rule,
            }
        )

    icon_installed = False
    if not dry_run and "antigravity" in selected:
        icon_installed = _install_linux_desktop_icon(home)

    return {
        "ok": True,
        "platform": plat,
        "dry_run": dry_run,
        "mcp_entry": server_entry,
        "installed_agents": installed_results,
        "desktop_icon_registered": icon_installed,
    }
