"""Dual-channel logging and structured telemetry for JistComputerUse (`jist-computer-use`).

IMPORTANT (MCP stdio safety):
Never write logs to sys.stdout, because MCP stdio transport uses stdout exclusively
for JSON-RPC framing. All human-readable logs write to rotating `logs/server.log`
(and WARNING+ to sys.stderr), while structured action telemetry writes to
rotating `logs/actions.jsonl`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from .config import SETTINGS, Settings


def _local_iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def sanitize_text_preview(text: str, redact: bool = False, max_chars: int = 40) -> str:
    if redact:
        return f"<REDACTED:{len(text)} chars>"
    compact = text.replace("\r", "\\r").replace("\n", "\\n")
    if len(compact) <= max_chars:
        return compact
    return f"{compact[:max_chars]}...(+{len(compact) - max_chars} chars)"


def sanitize_value(key: str, value: Any, redact_text: bool = False) -> Any:
    """Prevent multi-kilobyte text payloads or base64 blobs from bloating logs."""
    if key in ("text", "password", "token", "secret") and isinstance(value, str):
        force_redact = redact_text or key in ("password", "token", "secret")
        return {
            "length": len(value),
            "preview": sanitize_text_preview(value, redact=force_redact),
        }
    if isinstance(value, dict):
        return {str(k): sanitize_value(str(k), v, redact_text=redact_text) for k, v in value.items()}
    if isinstance(value, list):
        if len(value) > 25:
            head = [sanitize_value(key, item, redact_text=redact_text) for item in value[:25]]
            head.append(f"...(+{len(value) - 25} more items)")
            return head
        return [sanitize_value(key, item, redact_text=redact_text) for item in value]
    if isinstance(value, str) and len(value) > 300:
        return f"{value[:300]}...(+{len(value) - 300} chars)"
    return value


class TelemetryLogger:
    """Manages rotating server.log, structured actions.jsonl, and error snapshots."""

    def __init__(self, settings: Settings = SETTINGS) -> None:
        self.settings = settings
        self.session_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
        self._call_seq = 0
        self._last_call_end_mono: float | None = None

        self.settings.log_dir.mkdir(parents=True, exist_ok=True)

        logger_name = f"jist_computer_use.{id(self)}"
        self.logger = logging.getLogger(logger_name)
        level = getattr(logging, self.settings.log_level, logging.INFO)
        self.logger.setLevel(level)
        self.logger.propagate = False
        self.logger.handlers.clear()

        fmt = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-7s | [%(session_id)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        file_handler = RotatingFileHandler(
            self.settings.server_log_path,
            maxBytes=self.settings.server_log_max_bytes,
            backupCount=self.settings.log_backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(fmt)
        file_handler.addFilter(self._inject_session_filter)
        self.logger.addHandler(file_handler)

        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler.setLevel(logging.WARNING)
        stderr_handler.setFormatter(fmt)
        stderr_handler.addFilter(self._inject_session_filter)
        self.logger.addHandler(stderr_handler)

        action_logger_name = f"jist_computer_use.actions.{id(self)}"
        self._action_logger = logging.getLogger(action_logger_name)
        self._action_logger.setLevel(logging.INFO)
        self._action_logger.propagate = False
        self._action_logger.handlers.clear()

        action_handler = RotatingFileHandler(
            self.settings.action_log_path,
            maxBytes=self.settings.action_log_max_bytes,
            backupCount=self.settings.log_backup_count,
            encoding="utf-8",
        )
        action_handler.setFormatter(logging.Formatter("%(message)s"))
        self._action_logger.addHandler(action_handler)

    def _inject_session_filter(self, record: logging.LogRecord) -> bool:
        record.session_id = self.session_id
        return True

    def info(self, msg: str, *args: Any) -> None:
        self.logger.info(msg, *args)

    def debug(self, msg: str, *args: Any) -> None:
        self.logger.debug(msg, *args)

    def warning(self, msg: str, *args: Any) -> None:
        self.logger.warning(msg, *args)

    def error(self, msg: str, *args: Any, exc_info: bool = False) -> None:
        self.logger.error(msg, *args, exc_info=exc_info)

    def next_call_context(self) -> tuple[int, int | None]:
        """Return (call_seq, idle_gap_ms_since_previous_call)."""
        self._call_seq += 1
        now = time.perf_counter()
        idle_ms: int | None = None
        if self._last_call_end_mono is not None:
            idle_ms = max(0, round((now - self._last_call_end_mono) * 1000))
        return self._call_seq, idle_ms

    def mark_call_finished(self) -> None:
        self._last_call_end_mono = time.perf_counter()

    def save_error_snapshot(
        self,
        jpeg_provider: Callable[[], bytes] | None,
        label: str,
    ) -> str | None:
        """Save a diagnostic desktop JPEG when an action fails and prune old shots."""
        if not self.settings.save_error_screenshots or jpeg_provider is None:
            return None
        try:
            jpeg_bytes = jpeg_provider()
            self.settings.error_shots_dir.mkdir(parents=True, exist_ok=True)
            safe_label = re.sub(r"[^a-zA-Z0-9_.-]+", "_", label).strip("_") or "error"
            ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            out_path = self.settings.error_shots_dir / f"{ts}_{safe_label}.jpg"
            out_path.write_bytes(jpeg_bytes)
            self._prune_error_snapshots()
            return str(out_path)
        except Exception as exc:
            self.warning("Failed to save error screenshot (%s): %s", label, exc)
            return None

    def _prune_error_snapshots(self) -> None:
        try:
            shots = sorted(
                self.settings.error_shots_dir.glob("*.jpg"),
                key=lambda p: p.stat().st_mtime,
            )
            excess = len(shots) - self.settings.max_error_screenshots
            for old_file in shots[: max(0, excess)]:
                old_file.unlink(missing_ok=True)
        except OSError:
            pass

    def record_event(
        self,
        *,
        event: str,
        tool: str,
        ok: bool,
        duration_ms: int,
        params: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        call_seq: int | None = None,
        idle_gap_ms: int | None = None,
        error_screenshot: str | None = None,
    ) -> dict[str, Any]:
        safe_params = sanitize_value("params", params or {}, redact_text=self.settings.redact_text)
        safe_result = sanitize_value("result", result or {}, redact_text=self.settings.redact_text)

        entry: dict[str, Any] = {
            "ts": _local_iso_now(),
            "session_id": self.session_id,
            "call_seq": call_seq,
            "event": event,
            "tool": tool,
            "ok": ok,
            "duration_ms": duration_ms,
            "idle_gap_ms": idle_gap_ms,
            "params": safe_params,
            "result": safe_result,
            "error": error,
        }
        if error_screenshot:
            entry["error_screenshot"] = error_screenshot

        self._action_logger.info(json.dumps(entry, ensure_ascii=False))

        gap_note = f" (idle_gap={idle_gap_ms}ms)" if idle_gap_ms is not None else ""
        if ok:
            self.info(
                "%s %-20s ok=True  dur=%4dms%s params=%s",
                event.upper(),
                tool,
                duration_ms,
                gap_note,
                json.dumps(safe_params, ensure_ascii=False),
            )
        else:
            self.warning(
                "%s %-20s ok=False dur=%4dms%s err=%s shot=%s",
                event.upper(),
                tool,
                duration_ms,
                gap_note,
                error,
                error_screenshot or "-",
            )
        return entry


def read_action_records(action_log_path: Path, limit: int = 200) -> list[dict[str, Any]]:
    """Read the last `limit` structured records from actions.jsonl."""
    if not action_log_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    try:
        lines = action_log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        for raw in lines[-max(1, limit) :]:
            raw = raw.strip()
            if not raw:
                continue
            try:
                records.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return records


def summarize_action_records(
    records: list[dict[str, Any]],
    session_id: str | None = None,
) -> dict[str, Any]:
    """Compute latency breakdown (local execution vs LLM idle wait gap) and tool stats."""
    filtered = [
        r for r in records if (session_id is None or r.get("session_id") == session_id)
    ]
    tool_calls = [r for r in filtered if r.get("event") == "tool_call"]
    batch_steps = [r for r in filtered if r.get("event") in ("batch_step", "smart_step")]
    decision_calls = [r for r in filtered if r.get("event") in ("decision_api", "jev_api")]
    l1_text_calls = [
        r for r in decision_calls if not bool((r.get("params") or {}).get("with_image", False))
    ]
    l2_vision_calls = [
        r for r in decision_calls if bool((r.get("params") or {}).get("with_image", False))
    ]
    total_decision_ms = sum(int(r.get("duration_ms") or 0) for r in decision_calls)
    total_decision_input_tokens = sum(
        int((((r.get("result") or {}).get("usage") or {}).get("input_tokens")) or 0)
        for r in decision_calls
    )

    total_exec_ms = sum(int(r.get("duration_ms") or 0) for r in tool_calls)
    # Cap huge idle gaps (> 5 minutes = separate human tasks) when estimating active turn wait
    active_idle_gaps = [
        int(r["idle_gap_ms"])
        for r in tool_calls
        if r.get("idle_gap_ms") is not None and int(r["idle_gap_ms"]) <= 300_000
    ]
    total_llm_wait_ms = sum(active_idle_gaps)

    by_tool: dict[str, dict[str, int]] = {}
    errors: list[dict[str, Any]] = []
    for r in tool_calls:
        tname = str(r.get("tool", "unknown"))
        bucket = by_tool.setdefault(tname, {"calls": 0, "errors": 0, "exec_ms": 0})
        bucket["calls"] += 1
        bucket["exec_ms"] += int(r.get("duration_ms") or 0)
        if not r.get("ok", True):
            bucket["errors"] += 1
            errors.append(
                {
                    "ts": r.get("ts"),
                    "tool": tname,
                    "error": r.get("error"),
                    "error_screenshot": r.get("error_screenshot"),
                }
            )

    total_active_ms = total_exec_ms + total_llm_wait_ms
    llm_wait_ratio = (
        round(total_llm_wait_ms / total_active_ms, 4) if total_active_ms > 0 else 0.0
    )

    return {
        "session_filter": session_id,
        "tool_call_count": len(tool_calls),
        "batch_step_count": len(batch_steps),
        "decision_api_call_count": len(decision_calls),
        "l1_text_call_count": len(l1_text_calls),
        "l2_vision_call_count": len(l2_vision_calls),
        "total_decision_api_ms": total_decision_ms,
        "total_decision_input_tokens": total_decision_input_tokens,
        "jev_api_call_count": len(decision_calls),
        "total_jev_api_ms": total_decision_ms,
        "error_count": len(errors),
        "total_local_exec_ms": total_exec_ms,
        "total_llm_wait_gap_ms": total_llm_wait_ms,
        "llm_wait_share": llm_wait_ratio,
        "by_tool": by_tool,
        "recent_errors": errors[-10:],
    }


TELEMETRY = TelemetryLogger(SETTINGS)
