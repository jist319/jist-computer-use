"""Unit and multiprocessing tests for cross-process display locking and multi-session window isolation."""

from __future__ import annotations

import multiprocessing as mp
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from human_computer_use import desktop_ops, x11_driver
from human_computer_use.concurrency import (
    DisplayLockTimeoutError,
    display_lock,
    get_other_claimed_windows,
    get_pinned_window,
    pin_session_window,
    yield_display_lock,
)
from human_computer_use.desktop_ops import build_chrome_launch_command, open_chrome_tabs_impl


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
    # Claim window 101 by PID 1 (init/systemd - guaranteed alive and != current PID)
    pin_session_window(101, ":99", pid=1, lock_dir=tmp_path)
    # Claim window 999 by dead PID 99999999 -> must be pruned automatically
    pin_session_window(999, ":99", pid=99999999, lock_dir=tmp_path)

    other = get_other_claimed_windows(":99", lock_dir=tmp_path)
    assert other == {101: 1}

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
