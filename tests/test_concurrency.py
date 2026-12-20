"""Unit and multiprocessing tests for cross-process display locking and multi-session window isolation."""

from __future__ import annotations

import multiprocessing as mp
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from jist_computer_use import desktop_ops, x11_driver
from jist_computer_use.concurrency import (
    DisplayLockTimeoutError,
    display_lock,
    get_other_claimed_windows,
    get_pinned_window,
    pin_session_window,
    yield_display_lock,
)
from jist_computer_use.desktop_ops import build_chrome_launch_command, open_chrome_tabs_impl


def _child_hold_lock(lock_dir_str: str, ready_evt: Any, release_evt: Any, out_q: Any) -> None:
    lock_dir = Path(lock_dir_str)
    with display_lock(":99", timeout_sec=5.0, lock_dir=lock_dir) as wait_ms:
        out_q.put(("acquired", os.getpid(), wait_ms, time.monotonic()))
        ready_evt.set()
        release_evt.wait(timeout=3.0)
        out_q.put(("releasing", os.getpid(), time.monotonic()))


def test_cross_process_display_lock_mutual_exclusion(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    ready_evt = ctx.Event()
    release_evt = ctx.Event()
    out_q = ctx.Queue()

    p = ctx.Process(
        target=_child_hold_lock,
        args=(str(tmp_path), ready_evt, release_evt, out_q),
    )
    p.start()
    try:
        assert ready_evt.wait(timeout=5.0)
        # While child holds :99 lock, short timeout must raise DisplayLockTimeoutError
        with pytest.raises(DisplayLockTimeoutError):
            with display_lock(":99", timeout_sec=0.12, lock_dir=tmp_path):
                pass

        # Independent display :100 must NOT block at all
        with display_lock(":100", timeout_sec=0.2, lock_dir=tmp_path) as wait_other:
            assert wait_other < 50

        # Release child after 150ms and verify parent acquires cleanly with measurable wait_ms
        def _delayed_release() -> None:
            time.sleep(0.15)
            release_evt.set()

        import threading

        t = threading.Thread(target=_delayed_release, daemon=True)
        t.start()
        with display_lock(":99", timeout_sec=3.0, lock_dir=tmp_path) as parent_wait_ms:
            parent_acq_ts = time.monotonic()
            assert parent_wait_ms >= 80
    finally:
        release_evt.set()
        p.join(timeout=3.0)

    events = []
    while not out_q.empty():
        events.append(out_q.get_nowait())
    releasing_events = [e for e in events if e[0] == "releasing"]
    assert releasing_events
    assert parent_acq_ts >= releasing_events[0][2]


def test_reentrant_lock_and_cooperative_yield(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    ready_evt = ctx.Event()
    release_evt = ctx.Event()
    out_q = ctx.Queue()
    reacquired_calls: list[int] = []

    with display_lock(":99", timeout_sec=2.0, lock_dir=tmp_path) as w1:
        assert w1 == 0
        # Nested re-entry in same process succeeds immediately
        with display_lock(":99", timeout_sec=0.1, lock_dir=tmp_path) as w2:
            assert w2 == 0

            # Start sibling process that wants :99 lock during our yield window
            p = ctx.Process(
                target=_child_hold_lock,
                args=(str(tmp_path), ready_evt, release_evt, out_q),
            )
            p.start()
            try:
                with yield_display_lock(
                    ":99",
                    timeout_sec=3.0,
                    lock_dir=tmp_path,
                    on_reacquire=lambda: reacquired_calls.append(1),
                ) as did_yield:
                    assert did_yield is True
                    # Child must acquire the lock while we yielded it!
                    assert ready_evt.wait(timeout=3.0)
                    release_evt.set()
                    p.join(timeout=3.0)
            finally:
                release_evt.set()
                if p.is_alive():
                    p.join(timeout=2.0)

    assert reacquired_calls == [1]


def test_window_claims_prune_dead_pids_and_auto_new_window(tmp_path: Path, monkeypatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    # Claim window 101 by parent PID (guaranteed alive across Linux, macOS, & Windows and != current PID)
    other_alive_pid = os.getppid()
    pin_session_window(101, ":99", pid=other_alive_pid, lock_dir=tmp_path)
    # Claim window 999 by dead PID 99999999 -> must be pruned automatically
    pin_session_window(999, ":99", pid=99999999, lock_dir=tmp_path)

    other = get_other_claimed_windows(":99", lock_dir=tmp_path)
    assert other == {101: other_alive_pid}

    # Verify build_chrome_launch_command adds --new-window when requested
    patched = replace(
        desktop_ops.SETTINGS,
        host_display=":1",
        virtual_chrome_user_data_dir=tmp_path / "chrome-agent",
        lock_dir=tmp_path,
    )
    monkeypatch.setattr(desktop_ops, "SETTINGS", patched)
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)
    monkeypatch.setenv("DISPLAY", ":99")

    cmd_nw, _ = build_chrome_launch_command(
        "/opt/google/chrome/chrome",
        ["https://www.bilibili.com"],
        display=":99",
        new_window=True,
    )
    assert "--new-window" in cmd_nw

    # Simulate open_chrome_tabs_impl when window 101 is claimed by live PID 1:
    # must automatically trigger --new-window and pin newly appeared window 202!
    pin_session_window(None, ":99", lock_dir=tmp_path)
    monkeypatch.setattr(
        desktop_ops,
        "get_other_claimed_windows",
        lambda dpy: get_other_claimed_windows(dpy, lock_dir=tmp_path),
    )
    orig_pin = desktop_ops.pin_session_window
    monkeypatch.setattr(
        desktop_ops,
        "pin_session_window",
        lambda wid, dpy: orig_pin(wid, dpy, lock_dir=tmp_path),
    )

    state = {"spawned": False}

    def _fake_list_windows():
        wins = [
            {
                "window_id": 101,
                "wm_class": "google-chrome.Google-chrome",
                "title": "Douyin - Google Chrome",
                "focused": True,
                "bounds": {"x": 0, "y": 0, "width": 2560, "height": 1600},
            }
        ]
        if state["spawned"]:
            wins.append(
                {
                    "window_id": 202,
                    "wm_class": "google-chrome.Google-chrome",
                    "title": "Bilibili - Google Chrome",
                    "focused": True,
                    "bounds": {"x": 0, "y": 0, "width": 2560, "height": 1600},
                }
            )
        return {"active_window_id": wins[-1]["window_id"], "windows": wins}

    launched_cmds: list[list[str]] = []

    class _DummyPopen:
        def __init__(self, cmd, **_kwargs):
            launched_cmds.append(list(cmd))
            state["spawned"] = True

    monkeypatch.setattr(desktop_ops, "list_windows_data", _fake_list_windows)
    monkeypatch.setattr(desktop_ops, "activate_window_impl", lambda **_kw: {"ok": True})
    monkeypatch.setattr(desktop_ops.subprocess, "Popen", _DummyPopen)

    res = open_chrome_tabs_impl(["https://www.bilibili.com"], wait_ms=300)
    assert res["ok"] is True
    assert res["new_window"] is True
    assert res["target_window_id"] == 202
    assert get_pinned_window(":99") == 202
    assert any("--new-window" in " ".join(c) for c in launched_cmds)


def test_claim_ttl_expiry_and_single_window_atomic_rotation(tmp_path: Path, monkeypatch) -> None:
    import sys

    from jist_computer_use import concurrency
    from jist_computer_use.concurrency import record_window_activity
    from jist_computer_use.desktop_ops import (
        record_window_profile,
        reap_stale_ephemeral_chrome_windows,
    )

    monkeypatch.setattr(sys, "platform", "linux")

    agent_dir = tmp_path / "chrome-agent"
    agent_dir.mkdir(parents=True)
    (agent_dir / "Local State").write_text(
        '{"profile":{"info_cache":{"Default":{"name":"您的 Chrome"},"Profile 1":{"name":"A学长"}}}}',
        encoding="utf-8",
    )
    lock_dir = tmp_path / "locks"
    patched = replace(
        desktop_ops.SETTINGS,
        default_display=":99",
        host_display=":1",
        virtual_chrome_user_data_dir=agent_dir,
        window_claim_ttl_sec=180.0,
        single_window_per_profile=True,
        stale_window_rotate_sec=600.0,
        chrome_idle_hibernate_sec=1500.0,
        lock_dir=lock_dir,
    )
    monkeypatch.setattr(desktop_ops, "SETTINGS", patched)
    monkeypatch.setattr(x11_driver, "SETTINGS", patched)
    monkeypatch.setattr(concurrency, "SETTINGS", patched)
    monkeypatch.setenv("DISPLAY", ":99")

    now = time.time()
    # 1) Stale claim (>180s ago) by live parent PID must expire automatically so window 101 is reusable
    pin_session_window(101, ":99", pid=os.getppid(), lock_dir=lock_dir, now=now - 240.0)
    assert get_other_claimed_windows(":99", lock_dir=lock_dir, now=now) == {}

    record_window_profile(101, {"directory": "Profile 1", "name": "A学长"}, display=":99")
    # Window 101 was used recently (30s ago < 600s): LLM passing new_window=True must be suppressed!
    record_window_activity(101, ":99", ephemeral=False, lock_dir=lock_dir, now=now - 30.0)

    live_wins: list[dict[str, Any]] = [
        {
            "window_id": 101,
            "wm_class": "google-chrome.Google-chrome",
            "title": "视频号助手 - Google Chrome",
            "focused": True,
            "bounds": {"x": 0, "y": 0, "width": 2560, "height": 1600},
        }
    ]
    launched_cmds: list[list[str]] = []
    closed_wids: list[int] = []
    next_wid = {"val": 300}

    def _fake_list_windows():
        return {
            "active_window_id": live_wins[-1]["window_id"] if live_wins else None,
            "windows": list(live_wins),
        }

    def _fake_close_window(window_id=None, **_kwargs):
        wid = int(window_id)
        closed_wids.append(wid)
        live_wins[:] = [w for w in live_wins if int(w["window_id"]) != wid]
        concurrency.remove_window_activity(wid, ":99", lock_dir=lock_dir)
        return {"ok": True, "action": "close_window", "window_id": wid, "closed": True}

    class _DummyPopen:
        def __init__(self, cmd, **_kwargs):
            launched_cmds.append(list(cmd))
            if "--new-window" in cmd:
                next_wid["val"] += 1
                live_wins.append(
                    {
                        "window_id": next_wid["val"],
                        "wm_class": "google-chrome.Google-chrome",
                        "title": "Fresh - Google Chrome",
                        "focused": True,
                        "bounds": {"x": 0, "y": 0, "width": 2560, "height": 1600},
                    }
                )

    monkeypatch.setattr(desktop_ops, "list_windows_data", _fake_list_windows)
    monkeypatch.setattr(desktop_ops, "close_window_impl", _fake_close_window)
    monkeypatch.setattr(desktop_ops, "activate_window_impl", lambda **_kw: {"ok": True})
    monkeypatch.setattr(desktop_ops.subprocess, "Popen", _DummyPopen)

    # 1b) With `replace_tabs=False`, LLM passing `new_window=True` must be suppressed and append into 101!
    res_reuse = open_chrome_tabs_impl(
        ["https://channels.weixin.qq.com"],
        profile="A学长",
        new_window=True,
        replace_tabs=False,
        wait_ms=100,
    )
    assert res_reuse["ok"] is True
    assert res_reuse["suppressed_new_window"] is True
    assert res_reuse["new_window"] is False
    assert res_reuse["target_window_id"] == 101
    assert "--new-window" not in launched_cmds[-1]
    assert closed_wids == []

    # 2) Default `replace_tabs=None` on `:99` must IMMEDIATELY atomically open fresh 301 & close old 101
    #    (even when `profile_windows` cache was cleared and window 101 was used 30s ago!)
    desktop_ops._profile_windows_file(":99").unlink(missing_ok=True)
    res_rot = open_chrome_tabs_impl(
        ["https://member.bilibili.com"],
        profile="A学长",
        wait_ms=200,
    )
    assert res_rot["ok"] is True
    assert res_rot["target_window_id"] == 301
    assert res_rot["rotated_old_window_id"] == 101
    assert res_rot["new_window"] is False
    assert "--profile-directory=Profile 1" in launched_cmds[-1]
    assert [w["window_id"] for w in live_wins] == [301]

    # 3) Ephemeral second window spawned during active contention is reaped once expired (>180s)
    live_wins.append(
        {
            "window_id": 404,
            "wm_class": "google-chrome.Google-chrome",
            "title": "Temp Concurrency - Google Chrome",
            "focused": False,
            "bounds": {"x": 0, "y": 0, "width": 2560, "height": 1600},
        }
    )
    record_window_activity(
        404, ":99", ephemeral=True, owner_pid=99999999, lock_dir=lock_dir, now=time.time() - 300.0
    )
    reaped = reap_stale_ephemeral_chrome_windows(":99")
    assert reaped == [404]
    assert [w["window_id"] for w in live_wins] == [301]
