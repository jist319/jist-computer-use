"""Unit tests for isolated virtual X11 display (:99) routing, Chrome launch isolation, and display switching."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from jist_computer_use import desktop_ops, x11_driver
from jist_computer_use.config import load_settings
from jist_computer_use.desktop_ops import (
    build_chrome_launch_command,
    get_recorded_window_profiles,
    list_chrome_profiles,
    open_chrome_tabs_impl,
    record_window_profile,
    resolve_chrome_profile,
)
from jist_computer_use.x11_driver import is_virtual_display, resolve_display_target


def test_display_alias_resolution(monkeypatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    patched = replace(x11_driver.SETTINGS, default_display=":99", host_display=":1")
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)

    assert resolve_display_target("virtual") == ":99"
    assert resolve_display_target("background") == ":99"
    assert resolve_display_target("agent") == ":99"
    assert resolve_display_target("host") == ":1"
    assert resolve_display_target("main") == ":1"
    assert resolve_display_target(":99") == ":99"
    assert resolve_display_target("99") == ":99"
    assert resolve_display_target(":1.0") == ":1.0"

    with pytest.raises(ValueError):
        resolve_display_target("invalid_display")


def test_is_virtual_display(monkeypatch) -> None:
    patched = replace(x11_driver.SETTINGS, host_display=":1")
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)
    assert is_virtual_display(":99") is True
    assert is_virtual_display(":1") is False


def test_dotenv_display_config_loading(tmp_path: Path, monkeypatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("JCU_DISPLAY", raising=False)
    monkeypatch.delenv("JCU_HOST_DISPLAY", raising=False)
    monkeypatch.delenv("JCU_AUTO_START_VIRTUAL_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":1")

    profile_dir = tmp_path / "chrome-agent"
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        f"JCU_DISPLAY=:99\nJCU_HOST_DISPLAY=:1\nJCU_CHROME_USER_DATA_DIR={profile_dir}\n",
        encoding="utf-8",
    )

    cfg = load_settings(dotenv_path=dotenv)
    assert cfg.default_display == ":99"
    assert cfg.host_display == ":1"
    assert cfg.auto_start_virtual_display is True
    assert cfg.virtual_chrome_user_data_dir == profile_dir.resolve()


def test_build_chrome_launch_command_virtual_vs_host(tmp_path: Path, monkeypatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    profile_dir = tmp_path / "chrome-agent"
    patched = replace(
        desktop_ops.SETTINGS,
        host_display=":1",
        virtual_chrome_user_data_dir=profile_dir,
        virtual_chrome_gpu_flags="--ozone-platform=x11 --use-gl=angle --use-angle=vulkan --ignore-gpu-blocklist",
    )
    monkeypatch.setattr(desktop_ops, "SETTINGS", patched)
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")

    v_cmd, v_env = build_chrome_launch_command(
        "/opt/google/chrome/chrome",
        ["https://creator.douyin.com"],
        display=":99",
    )
    joined = " ".join(v_cmd)
    assert f"--user-data-dir={profile_dir}" in joined
    assert "--use-angle=vulkan" in joined
    assert v_env["DISPLAY"] == ":99"
    assert "WAYLAND_DISPLAY" not in v_env
    assert v_env["GTK_USE_PORTAL"] == "0"
    if "dbus_proxy_" in v_env.get("DBUS_SESSION_BUS_ADDRESS", ""):
        assert v_env["XDG_CURRENT_DESKTOP"] == "GNOME"
        assert "--password-store=basic" not in joined
    else:
        assert v_env["XDG_CURRENT_DESKTOP"] == "Openbox"
        assert "--password-store=basic" in joined
    assert (profile_dir / "First Run").is_file()

    h_cmd, h_env = build_chrome_launch_command(
        "/opt/google/chrome/chrome",
        ["https://example.com"],
        display=":1",
    )
    assert h_cmd == ["/opt/google/chrome/chrome", "https://example.com"]
    assert h_env["DISPLAY"] == ":1"


def test_auto_open_viewer_setting_and_host_skip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("JCU_AUTO_OPEN_VIEWER", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("JCU_AUTO_OPEN_VIEWER=false\n", encoding="utf-8")
    cfg = load_settings(dotenv_path=dotenv)
    assert cfg.auto_open_viewer is False

    patched = replace(x11_driver.SETTINGS, auto_open_viewer=False, host_display=":1")
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)
    assert x11_driver.ensure_virtual_viewer_open(":99") is False


def test_surgical_google_cookie_sync_preserves_other_agent_sites(tmp_path: Path) -> None:
    import sqlite3
    import sys

    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    from sync_chrome_google import sync_google_cookies

    host_dir = tmp_path / "host-chrome"
    agent_dir = tmp_path / "agent-chrome"
    (host_dir / "Default").mkdir(parents=True)
    (agent_dir / "Default").mkdir(parents=True)

    schema_sql = """
    CREATE TABLE cookies (
        creation_utc INTEGER NOT NULL,
        host_key TEXT NOT NULL,
        name TEXT NOT NULL,
        encrypted_value BLOB NOT NULL,
        path TEXT NOT NULL,
        PRIMARY KEY (host_key, name, path)
    );
    """
    for db_p, rows in [
        (
            host_dir / "Default" / "Cookies",
            [
                (1, ".google.com", "SID", b"v11_google_sid", "/"),
                (2, ".youtube.com", "LOGIN_INFO", b"v11_yt", "/"),
                (3, ".douyin.com", "sessionid", b"v11_host_douyin_must_not_copy", "/"),
            ],
        ),
        (
            agent_dir / "Default" / "Cookies",
            [
                (10, ".xiaohongshu.com", "web_session", b"v11_agent_xhs_must_stay", "/"),
                (11, ".google.com", "SID", b"v11_old_google", "/"),
            ],
        ),
    ]:
        c = sqlite3.connect(str(db_p))
        c.executescript(schema_sql)
        c.executemany("INSERT INTO cookies VALUES (?, ?, ?, ?, ?)", rows)
        c.commit()
        c.close()

    res = sync_google_cookies(host_dir, agent_dir)
    assert res["ok"] is True
    assert res["synced_cookies"] == 2
    assert res["preserved_non_google_cookies"] == 1

    c_out = sqlite3.connect(str(agent_dir / "Default" / "Cookies"))
    final_rows = c_out.execute(
        "SELECT host_key, name, encrypted_value FROM cookies ORDER BY host_key"
    ).fetchall()
    c_out.close()
    assert final_rows == [
        (".google.com", "SID", b"v11_google_sid"),
        (".xiaohongshu.com", "web_session", b"v11_agent_xhs_must_stay"),
        (".youtube.com", "LOGIN_INFO", b"v11_yt"),
    ]


def test_chrome_multi_profile_resolution_and_safety_guard(tmp_path: Path, monkeypatch) -> None:
    import json
    import sys

    from jist_computer_use import concurrency

    monkeypatch.setattr(sys, "platform", "linux")

    agent_dir = tmp_path / "chrome-agent"
    agent_dir.mkdir(parents=True)
    local_state = {
        "profile": {
            "info_cache": {
                "Profile 1": {
                    "name": "A学长",
                    "gaia_name": "",
                    "user_name": "",
                },
                "Default": {
                    "name": "您的 Chrome",
                    "gaia_name": "Creator User",
                    "user_name": "creator@example.com",
                },
            }
        }
    }
    (agent_dir / "Local State").write_text(
        json.dumps(local_state, ensure_ascii=False), encoding="utf-8"
    )

    lock_dir = tmp_path / "locks"
    patched = replace(
        desktop_ops.SETTINGS,
        default_display=":99",
        host_display=":1",
        virtual_chrome_user_data_dir=agent_dir,
        lock_dir=lock_dir,
    )
    monkeypatch.setattr(desktop_ops, "SETTINGS", patched)
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)
    monkeypatch.setattr(concurrency, "SETTINGS", patched)
    monkeypatch.setattr(desktop_ops, "get_active_display", lambda: ":99")

    profiles = list_chrome_profiles(":99")
    assert [p["directory"] for p in profiles] == ["Default", "Profile 1"]
    assert profiles[0]["index"] == 1
    assert profiles[1]["index"] == 2
    assert profiles[1]["name"] == "A学长"

    assert resolve_chrome_profile("A学长", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("a学长", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("学长", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("Profile 1", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("profile1", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("2", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("第二个", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("第2个个人资料", ":99")["directory"] == "Profile 1"
    assert resolve_chrome_profile("资料2", ":99")["directory"] == "Profile 1"

    assert resolve_chrome_profile("Default", ":99")["directory"] == "Default"
    assert resolve_chrome_profile("默认", ":99")["directory"] == "Default"
    assert resolve_chrome_profile("第一个", ":99")["directory"] == "Default"
    assert resolve_chrome_profile("creator@example.com", ":99")["directory"] == "Default"
    assert resolve_chrome_profile("不存在的号", ":99") is None

    v_cmd, _ = build_chrome_launch_command(
        "/opt/google/chrome/chrome",
        ["https://creator.douyin.com"],
        display=":99",
        profile_directory="Profile 1",
    )
    assert "--profile-directory=Profile 1" in v_cmd

    h_cmd, _ = build_chrome_launch_command(
        "/opt/google/chrome/chrome",
        ["https://example.com"],
        display=":1",
        profile_directory="Profile 1",
    )
    assert h_cmd == [
        "/opt/google/chrome/chrome",
        "--profile-directory=Profile 1",
        "https://example.com",
    ]

    # Typo safety guard: must NOT silently open in Default!
    bad_res = open_chrome_tabs_impl(
        urls=["https://creator.douyin.com"],
        profile="不存在的号",
    )
    assert bad_res["ok"] is False
    assert "Refusing to open in another profile" in bad_res["error"]
    assert len(bad_res["available_profiles"]) == 2

    # Window <-> Profile persistence & stale window pruning
    record_window_profile(12345, profiles[1], display=":99")
    record_window_profile(99999, profiles[0], display=":99")
    pruned = get_recorded_window_profiles(":99", live_wids={12345})
    assert pruned == {12345: {"directory": "Profile 1", "name": "A学长"}}


def test_chrome_memory_saver_and_25min_idle_hibernation(tmp_path: Path, monkeypatch) -> None:
    import json
    import sys
    import time

    from jist_computer_use import concurrency
    from jist_computer_use.concurrency import touch_display_activity
    from jist_computer_use.desktop_ops import (
        ensure_chrome_memory_saver_configured,
        hibernate_idle_virtual_chrome,
    )

    monkeypatch.setattr(sys, "platform", "linux")
    fake_wmctrl = tmp_path / "wmctrl"
    fake_wmctrl.write_text("", encoding="utf-8")
    monkeypatch.setattr(desktop_ops.shutil, "which", lambda c: str(fake_wmctrl) if c == "wmctrl" else None)

    agent_dir = tmp_path / "chrome-agent"
    (agent_dir / "Default").mkdir(parents=True)
    (agent_dir / "Profile 1").mkdir(parents=True)
    (agent_dir / "Default" / "Preferences").write_text(
        '{"profile":{"exit_type":"Crashed","exited_cleanly":false}}',
        encoding="utf-8",
    )
    (agent_dir / "Profile 1" / "Preferences").write_text(
        '{"profile":{"exit_type":"Crashed","exited_cleanly":false}}',
        encoding="utf-8",
    )

    monkeypatch.setattr(desktop_ops, "_is_agent_chrome_running", lambda _d: False)
    assert ensure_chrome_memory_saver_configured(agent_dir) is True

    ls = json.loads((agent_dir / "Local State").read_text(encoding="utf-8"))
    assert ls["performance_tuning"]["high_efficiency_mode"]["state"] == 2
    for sub in ("Default", "Profile 1"):
        pref = json.loads((agent_dir / sub / "Preferences").read_text(encoding="utf-8"))
        assert pref["profile"]["exit_type"] == "Normal"
        assert pref["profile"]["exited_cleanly"] is True

    # Verify 25-minute (1500s) idle hibernation guards
    lock_dir = tmp_path / "locks"
    patched = replace(
        desktop_ops.SETTINGS,
        default_display=":99",
        host_display=":1",
        virtual_chrome_user_data_dir=agent_dir,
        chrome_idle_hibernate_sec=1500.0,
        lock_dir=lock_dir,
    )
    monkeypatch.setattr(desktop_ops, "SETTINGS", patched)
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)
    monkeypatch.setattr(concurrency, "SETTINGS", patched)

    # Never hibernate physical host display :1
    host_res = hibernate_idle_virtual_chrome(":1")
    assert host_res["hibernated"] is False
    assert host_res["skipped_reason"] == "not_virtual_display"

    # Recently active (5 minutes ago < 25 minutes) -> skip
    touch_display_activity(":99", lock_dir=lock_dir, now=time.time() - 300.0)
    active_res = hibernate_idle_virtual_chrome(":99")
    assert active_res["hibernated"] is False
    assert active_res["skipped_reason"] == "recently_active"

    # Idle for 26 minutes (1560s >= 1500s), no downloads -> hibernate & clear window claims!
    touch_display_activity(":99", window_id=777, lock_dir=lock_dir, now=time.time() - 1560.0)
    running_state = {"alive": True}
    monkeypatch.setattr(desktop_ops, "_is_agent_chrome_running", lambda _d: running_state["alive"])
    monkeypatch.setattr(desktop_ops, "has_active_crdownloads", lambda: False)
    monkeypatch.setattr(
        desktop_ops.subprocess,
        "check_output",
        lambda *_a, **_kw: "0x01000003 0 google-chrome.Google-chrome debian Tab - Google Chrome\n",
    )

    def _fake_run(cmd, **_kw):
        if "wmctrl" in str(cmd[0]) and "-c" in cmd:
            running_state["alive"] = False

        class _R:
            returncode = 0

        return _R()

    monkeypatch.setattr(desktop_ops.subprocess, "run", _fake_run)
    hib_res = hibernate_idle_virtual_chrome(":99")
    assert hib_res["ok"] is True
    assert hib_res["hibernated"] is True
    assert hib_res["closed_windows"] == 1
    assert running_state["alive"] is False


def test_dotenv_auto_host_display_detection(tmp_path: Path, monkeypatch) -> None:
    import sys

    from jist_computer_use import config as cfg_mod

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("JCU_DISPLAY", raising=False)
    monkeypatch.delenv("JCU_HOST_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setattr(cfg_mod, "_detect_live_linux_host_display", lambda exclude_display="": ":0")

    dotenv = tmp_path / ".env"
    dotenv.write_text("JCU_DISPLAY=:99\nJCU_HOST_DISPLAY=auto\n", encoding="utf-8")

    cfg = load_settings(dotenv_path=dotenv)
    assert cfg.default_display == ":99"
    assert cfg.host_display == ":0"




