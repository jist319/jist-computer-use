"""Cross-platform OS backend, multi-agent installer, CLI, and OpenAPI HTTP server unit tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from starlette.testclient import TestClient

from jist_computer_use import __version__, x11_driver
from jist_computer_use.backends import (
    PhysicalCursorYieldGuard,
    default_host_chrome_user_data_dir,
    find_chrome_binary,
    translate_shortcut_for_os,
)
from jist_computer_use.backends.macos_quartz import resolve_macos_keycode
from jist_computer_use.backends.windows_win32 import resolve_win32_vk
from jist_computer_use.cli import main as cli_main
from jist_computer_use.http_server import create_http_app
from jist_computer_use.installer import SUPPORTED_AGENTS, install_for_agents


def test_version_is_v3() -> None:
    assert __version__.startswith("3.")


def test_shortcut_translation_across_linux_windows_and_macos() -> None:
    # Linux & Windows preserve Ctrl chords
    assert translate_shortcut_for_os("ctrl+v", "linux") == "ctrl+v"
    assert translate_shortcut_for_os("ctrl+1", "windows") == "ctrl+1"

    # macOS translates standard single-key Ctrl app shortcuts to Command (`super+...`)
    assert translate_shortcut_for_os("ctrl+v", "macos") == "super+v"
    assert translate_shortcut_for_os("ctrl+a", "macos") == "super+a"
    assert translate_shortcut_for_os("ctrl+w", "macos") == "super+w"
    assert translate_shortcut_for_os("ctrl+5", "macos") == "super+5"
    assert translate_shortcut_for_os("ctrl+shift+t", "macos") == "super+shift+t"

    # macOS preserves Control+Tab for browser tab cycling
    assert translate_shortcut_for_os("ctrl+Tab", "macos") == "ctrl+Tab"
    assert translate_shortcut_for_os("ctrl+shift+Tab", "macos") == "ctrl+shift+Tab"


def test_win32_and_macos_keycode_tables() -> None:
    assert resolve_win32_vk("Control_L") == 0xA2
    assert resolve_win32_vk("Return") == 0x0D
    assert resolve_win32_vk("v") == ord("V")
    assert resolve_win32_vk("5") == ord("5")
    assert resolve_win32_vk("F5") == 0x74

    assert resolve_macos_keycode("v") == (0x09, False)
    assert resolve_macos_keycode("V") == (0x09, True)
    assert resolve_macos_keycode("#") == (0x14, True)
    assert resolve_macos_keycode("Return") == (0x24, False)
    assert resolve_macos_keycode("Super_L") == (0x37, False)


def test_cross_platform_chrome_paths_and_display_targets(monkeypatch) -> None:
    assert "Chrome" in str(default_host_chrome_user_data_dir("windows"))
    assert "Application Support" in str(default_host_chrome_user_data_dir("macos"))
    assert "google-chrome" in str(default_host_chrome_user_data_dir("linux"))
    assert find_chrome_binary("windows")
    assert find_chrome_binary("macos")
    assert find_chrome_binary("linux")

    monkeypatch.setattr(sys, "platform", "win32")
    assert x11_driver.resolve_display_target("virtual") == "win32:rdp"
    assert x11_driver.resolve_display_target("host") == "win32:console"

    monkeypatch.setattr(sys, "platform", "darwin")
    assert x11_driver.resolve_display_target("virtual") == "macos:vnc"
    assert x11_driver.resolve_display_target("host") == "macos:console"


def test_physical_cursor_yield_guard() -> None:
    guard = PhysicalCursorYieldGuard(drift_threshold_px=30, yield_pause_sec=0.01)
    guard.record_expected(500, 500)
    assert guard.check_and_yield_if_human_moved((510, 505)) is False
    assert guard.check_and_yield_if_human_moved((700, 700)) is True


def test_universal_multi_agent_installer_all_9_agents(tmp_path: Path) -> None:
    # Seed an existing unrelated MCP server in Claude Code & Codex to ensure non-destructive merging
    (tmp_path / ".claude.json").write_text(
        json.dumps({"mcpServers": {"existing-tool": {"command": "node", "args": ["a.js"]}}}),
        encoding="utf-8",
    )
    (tmp_path / ".codex").mkdir(parents=True)
    (tmp_path / ".codex" / "config.toml").write_text(
        'model = "o3"\n\n[mcp_servers.other]\ncommand = "npx"\nargs = ["other-mcp"]\n',
        encoding="utf-8",
    )

    for plat in ("linux", "windows", "macos"):
        home = tmp_path / f"home_{plat}"
        home.mkdir(parents=True, exist_ok=True)
        if plat == "linux":
            (home / ".claude.json").write_text(
                (tmp_path / ".claude.json").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (home / ".codex").mkdir(parents=True, exist_ok=True)
            (home / ".codex" / "config.toml").write_text(
                (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8"), encoding="utf-8"
            )

        res = install_for_agents(
            "all",
            mode="uvx",
            home_dir=home,
            platform_name=plat,
            use_symlinks=False,
            dry_run=False,
            gemini_api_key="AIzaSy_dummy_installer_test",
        )
        assert res["ok"] is True
        assert len(res["installed_agents"]) == len(SUPPORTED_AGENTS) == 11

        # Verify Cursor .mdc frontmatter
        cursor_mdc = (home / ".cursor" / "rules" / "jist-computer-use.mdc").read_text(encoding="utf-8")
        assert "alwaysApply: true" in cursor_mdc

        # Verify VS Code `servers` schema
        vscode_item = next(i for i in res["installed_agents"] if i["agent"] == "vscode")
        vscode_json = json.loads(Path(vscode_item["mcp_config"]).read_text(encoding="utf-8"))
        assert vscode_json["servers"]["jist-computer-use"]["command"] == "uvx"
        assert vscode_json["servers"]["jist-computer-use"]["type"] == "stdio"

        if plat == "linux":
            # Verify non-destructive merge on Claude Code & Codex TOML
            claude_cfg = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
            assert "existing-tool" in claude_cfg["mcpServers"]
            assert claude_cfg["mcpServers"]["jist-computer-use"]["command"] == "uvx"

            codex_toml = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
            assert "[mcp_servers.other]" in codex_toml
            assert '[mcp_servers."jist-computer-use"]' in codex_toml
            assert 'command = "uvx"' in codex_toml


def test_http_openapi_and_web_pip_monitor_endpoints() -> None:
    app = create_http_app(auth_token="secret123")
    client = TestClient(app)

    # Public metadata & monitor HTML work cleanly
    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True

    r_openapi = client.get("/openapi.json")
    assert r_openapi.status_code == 200
    spec = r_openapi.json()
    assert spec["openapi"] == "3.1.0"
    assert "/v1/smart-flow" in spec["paths"]

    r_mon = client.get("/monitor")
    assert r_mon.status_code == 200
    assert "接管操作" in r_mon.text

    # Protected endpoints require Bearer token or ?token=
    assert client.get("/v1/diagnostics").status_code == 401
    r_diag = client.get("/v1/diagnostics", headers={"Authorization": "Bearer secret123"})
    assert r_diag.status_code == 200
    assert "version" in r_diag.json()


def test_cli_entrypoints(capsys, tmp_path: Path, monkeypatch) -> None:
    from jist_computer_use import config as cfg_mod
    from jist_computer_use.cli import write_env_key

    # Verify parse_dotenv_file handles Windows PowerShell UTF-16LE BOM and Notepad UTF-8 BOM without crashing
    utf16_env = tmp_path / ".env.utf16"
    utf16_env.write_bytes("GEMINI_API_KEY=AIza_from_powershell_utf16\r\nJCU_DISPLAY=auto\r\n".encode("utf-16"))
    assert cfg_mod.parse_dotenv_file(utf16_env)["GEMINI_API_KEY"] == "AIza_from_powershell_utf16"

    utf8_bom_env = tmp_path / ".env.utf8bom"
    utf8_bom_env.write_bytes(b"\xef\xbb\xbfGEMINI_API_KEY=AIza_from_utf8_bom\r\n")
    assert cfg_mod.parse_dotenv_file(utf8_bom_env)["GEMINI_API_KEY"] == "AIza_from_utf8_bom"

    # Verify _resolve_smart_default_display prevents Linux `:99` from leaking onto Windows/macOS
    monkeypatch.setattr(cfg_mod.sys, "platform", "win32")
    assert cfg_mod._resolve_smart_default_display(":99", "win32:console") == "win32:console"
    assert cfg_mod._resolve_smart_default_display("auto", "win32:console") == "win32:console"
    assert cfg_mod._resolve_smart_default_display("win32:rdp", "win32:console") == "win32:rdp"

    monkeypatch.setattr(cfg_mod.sys, "platform", "darwin")
    assert cfg_mod._resolve_smart_default_display(":99", "macos:console") == "macos:console"
    assert cfg_mod._resolve_smart_default_display("macos:vnc", "macos:console") == "macos:vnc"

    env_file = tmp_path / ".env"
    # Simulate PowerShell UTF-16LE BOM .env file and verify write_env_key converts cleanly to UTF-8
    env_file.write_bytes("JCU_LOG_LEVEL=INFO\r\n".encode("utf-16"))
    write_env_key("AIzaSy_utf8_clean_key", env_path=env_file)
    txt = env_file.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=AIzaSy_utf8_clean_key" in txt
    assert "JCU_DISPLAY=auto" in txt

    assert cli_main(["--version"]) == 0
    out_ver = capsys.readouterr().out
    assert "jist-computer-use 3." in out_ver

    assert cli_main(["install", "--list"]) == 0
    out_list = capsys.readouterr().out
    assert "antigravity" in out_list
    assert "claude-code" in out_list
    assert "cursor" in out_list

    assert cli_main(["install", "--agent", "all", "--dry-run"]) == 0
    out_dry = capsys.readouterr().out
    assert "[DRY-RUN]" in out_dry
