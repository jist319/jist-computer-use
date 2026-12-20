"""Unit tests for safe file-dialog detection and run_batch execution/telemetry."""

from __future__ import annotations

from pathlib import Path

from jist_computer_use import desktop_ops
from jist_computer_use.batch import execute_batch_steps
from jist_computer_use.config import Settings
from jist_computer_use.desktop_ops import is_file_picker_window, select_file_dialog_impl
from jist_computer_use.logger import TelemetryLogger, read_action_records


def test_is_file_picker_window_excludes_maximized_browser_tab() -> None:
    maximized_chrome_upload_tab = {
        "window_id": 101,
        "wm_class": "google-chrome.Google-chrome",
        "title": "抖音创作者中心 - 上传视频 - Google Chrome",
        "bounds": {"x": 0, "y": 0, "width": 2560, "height": 1560},
    }
    assert is_file_picker_window(maximized_chrome_upload_tab) is False

    gtk_portal_dialog = {
        "window_id": 202,
        "wm_class": "xdg-desktop-portal-gtk.Xdg-desktop-portal-gtk",
        "title": "打开文件",
        "bounds": {"x": 520, "y": 240, "width": 980, "height": 680},
    }
    assert is_file_picker_window(gtk_portal_dialog) is True

    smaller_chrome_file_dialog = {
        "window_id": 303,
        "wm_class": "google-chrome.Google-chrome",
        "title": "打开",
        "bounds": {"x": 600, "y": 260, "width": 920, "height": 640},
    }
    assert is_file_picker_window(smaller_chrome_file_dialog) is True


def test_select_file_dialog_aborts_ctrl_l_when_no_dialog_opened(tmp_path: Path, monkeypatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    dummy_video = tmp_path / "demo.mp4"
    dummy_video.write_bytes(b"fake-mp4")

    # Simulate only a maximized Chrome browser window being open (no file dialog)
    monkeypatch.setattr(
        desktop_ops,
        "list_windows_data",
        lambda: {
            "active_window_id": 101,
            "windows": [
                {
                    "window_id": 101,
                    "wm_class": "google-chrome.Google-chrome",
                    "title": "小红书创作服务平台 - 上传视频",
                    "bounds": {"x": 0, "y": 0, "width": 2560, "height": 1600},
                }
            ],
        },
    )
    monkeypatch.setattr(desktop_ops, "_is_x11_transient_dialog", lambda _wid: False)

    xdotool_called = False

    def _forbid_subprocess(*_args, **_kwargs):
        nonlocal xdotool_called
        xdotool_called = True
        raise AssertionError("Should never invoke xdotool Ctrl+L when no dialog appeared!")

    monkeypatch.setattr(desktop_ops.subprocess, "run", _forbid_subprocess)

    res = select_file_dialog_impl(str(dummy_video), wait_for_dialog_ms=250)
    assert res["ok"] is False
    assert "aborted Ctrl+L" in res["error"]
    assert xdotool_called is False


def test_batch_executes_and_stops_on_first_error(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(
        project_root=tmp_path,
        log_dir=tmp_path / "logs",
        log_level="INFO",
        server_log_max_bytes=1024 * 1024,
        action_log_max_bytes=1024 * 1024,
        log_backup_count=1,
        redact_text=False,
        save_error_screenshots=False,
        max_error_screenshots=5,
        default_speed_factor=2.6,
        default_jitter=0.3,
    )
    tlog = TelemetryLogger(settings)

    steps = [
        {"action": "wait", "ms": 15},
        {"action": "non_existent_action"},
        {"action": "wait", "ms": 15},
    ]
    out = execute_batch_steps(steps, call_seq=7, telemetry=tlog)
    assert out["ok"] is False
    assert out["completed_steps"] == 1
    assert out["failed_step_index"] == 1
    assert len(out["results"]) == 2

    records = read_action_records(settings.action_log_path)
    assert len(records) == 2
    assert records[0]["ok"] is True
    assert records[1]["ok"] is False
