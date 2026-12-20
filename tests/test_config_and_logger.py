"""Unit tests for configuration, rotating logs, JSONL telemetry, and stdout isolation."""

from __future__ import annotations

import time
from pathlib import Path

from jist_computer_use.config import Settings, load_settings
from jist_computer_use.logger import (
    TelemetryLogger,
    read_action_records,
    sanitize_value,
    summarize_action_records,
)


def _make_settings(tmp_path: Path, redact_text: bool = False, max_shots: int = 3) -> Settings:
    return Settings(
        project_root=tmp_path,
        log_dir=tmp_path / "logs",
        log_level="DEBUG",
        server_log_max_bytes=1024 * 1024,
        action_log_max_bytes=1024 * 1024,
        log_backup_count=2,
        redact_text=redact_text,
        save_error_screenshots=True,
        max_error_screenshots=max_shots,
        default_speed_factor=2.6,
        default_jitter=0.3,
    )


def test_dotenv_loading(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("JCU_LOG_LEVEL", raising=False)
    monkeypatch.delenv("JCU_REDACT_TEXT", raising=False)
    monkeypatch.delenv("HCU_LOG_LEVEL", raising=False)
    monkeypatch.delenv("HCU_REDACT_TEXT", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("JCU_LOG_LEVEL=DEBUG\nJCU_REDACT_TEXT=true\n", encoding="utf-8")

    cfg = load_settings(dotenv_path=dotenv)
    assert cfg.log_level == "DEBUG"
    assert cfg.redact_text is True


def test_legacy_hcu_env_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("JCU_LOG_LEVEL", raising=False)
    monkeypatch.setenv("HCU_LOG_LEVEL", "WARNING")
    dotenv = tmp_path / ".env"
    dotenv.write_text("", encoding="utf-8")

    cfg = load_settings(dotenv_path=dotenv)
    assert cfg.log_level == "WARNING"


def test_sanitize_text_truncation_and_redaction() -> None:
    long_text = "这是一段用于测试自媒体后台自动填写的长正文内容\n" * 5
    preview_obj = sanitize_value("text", long_text, redact_text=False)
    assert preview_obj["length"] == len(long_text)
    assert "..." in preview_obj["preview"]
    assert "\n" not in preview_obj["preview"]

    redacted_obj = sanitize_value("text", long_text, redact_text=True)
    assert redacted_obj["length"] == len(long_text)
    assert redacted_obj["preview"].startswith("<REDACTED:")


def test_telemetry_dual_logs_and_no_stdout_leak(tmp_path: Path, capsys) -> None:
    settings = _make_settings(tmp_path, max_shots=2)
    tlog = TelemetryLogger(settings)

    seq1, gap1 = tlog.next_call_context()
    assert seq1 == 1
    assert gap1 is None
    tlog.record_event(
        event="tool_call",
        tool="click",
        ok=True,
        duration_ms=280,
        params={"x": 640, "y": 400},
        result={"clicked_at": {"x": 1280, "y": 800}},
        call_seq=seq1,
        idle_gap_ms=gap1,
    )
    tlog.mark_call_finished()

    time.sleep(0.03)
    seq2, gap2 = tlog.next_call_context()
    assert seq2 == 2
    assert gap2 is not None and gap2 >= 20

    # Save 3 error snapshots with max_shots=2 to verify automatic pruning
    shot1 = tlog.save_error_snapshot(lambda: b"jpeg1", "fail_a")
    time.sleep(0.01)
    shot2 = tlog.save_error_snapshot(lambda: b"jpeg2", "fail_b")
    time.sleep(0.01)
    shot3 = tlog.save_error_snapshot(lambda: b"jpeg3", "fail_c")
    assert shot1 and shot2 and shot3
    remaining = list(settings.error_shots_dir.glob("*.jpg"))
    assert len(remaining) == 2

    tlog.record_event(
        event="tool_call",
        tool="select_file_dialog",
        ok=False,
        duration_ms=1500,
        params={"file_path": "/tmp/demo.mp4"},
        error="Dialog timeout",
        call_seq=seq2,
        idle_gap_ms=gap2,
        error_screenshot=shot3,
    )
    tlog.mark_call_finished()

    # CRITICAL for MCP stdio: nothing must ever be written to stdout!
    captured = capsys.readouterr()
    assert captured.out == ""

    assert settings.server_log_path.is_file()
    records = read_action_records(settings.action_log_path)
    assert len(records) == 2
    summary = summarize_action_records(records, session_id=tlog.session_id)
    assert summary["tool_call_count"] == 2
    assert summary["error_count"] == 1
    assert summary["total_local_exec_ms"] == 1780
    assert summary["total_llm_wait_gap_ms"] >= 20
