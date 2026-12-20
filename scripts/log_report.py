#!/usr/bin/env python3
"""Analyze structured execution logs (`logs/actions.jsonl`) for JistComputerUse (`jist-computer-use`).

Highlights:
- Breaks down total elapsed time into Local Execution Time vs. LLM Vision/Thinking Wait Time.
- Lists per-tool invocation counts, failure counts, and average execution latency.
- Displays recent action timeline and error snapshot paths.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jist_computer_use.config import SETTINGS
from jist_computer_use.logger import read_action_records, summarize_action_records


def _fmt_sec(ms: int) -> str:
    if ms < 1000:
        return f"{ms} ms"
    return f"{ms / 1000:.2f} s"


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze jist-computer-use action logs")
    parser.add_argument(
        "--file",
        type=Path,
        default=SETTINGS.action_log_path,
        help="Path to actions.jsonl (default: logs/actions.jsonl)",
    )
    parser.add_argument("--session", type=str, default=None, help="Filter by exact session_id")
    parser.add_argument("--limit", type=int, default=500, help="Max recent JSONL records to load")
    parser.add_argument("--tail", type=int, default=15, help="Number of recent events to print")
    parser.add_argument("--json", action="store_true", help="Output summary as JSON")
    args = parser.parse_args()

    records = read_action_records(args.file, limit=args.limit)
    if not records:
        print(f"No action log records found at: {args.file}")
        print("Tip: Trigger any jist-computer-use MCP tool first to populate logs/actions.jsonl.")
        return 0

    summary = summarize_action_records(records, session_id=args.session)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    sessions = sorted({str(r.get("session_id")) for r in records if r.get("session_id")})
    print(f"=== JistComputerUse (jist-computer-use) Log Report ({args.file}) ===")
    print(f"Loaded records   : {len(records)} (sessions: {len(sessions)}, latest: {sessions[-1] if sessions else '-'})")
    if args.session:
        print(f"Session filter   : {args.session}")
    dec_calls = summary.get("decision_api_call_count", summary.get("jev_api_call_count", 0))
    l1_calls = summary.get("l1_text_call_count", 0)
    l2_calls = summary.get("l2_vision_call_count", 0)
    dec_ms = summary.get("total_decision_api_ms", summary.get("total_jev_api_ms", 0))
    in_toks = summary.get("total_decision_input_tokens", 0)
    est_usd = (in_toks / 1_000_000.0) * 0.10
    print(
        f"Tool calls       : {summary['tool_call_count']} "
        f"(sub-steps: {summary['batch_step_count']}, "
        f"Decision API: {dec_calls} [L1_text={l1_calls}, L2_img={l2_calls}] / {_fmt_sec(dec_ms)} / "
        f"{in_toks} in_toks (~${est_usd:.4f}), "
        f"errors: {summary['error_count']})"
    )

    exec_ms = summary["total_local_exec_ms"]
    wait_ms = summary["total_llm_wait_gap_ms"]
    share_pct = summary["llm_wait_share"] * 100
    print("\n--- Latency Breakdown (Active Turn Window) ---")
    print(f"Local X11 Exec   : {_fmt_sec(exec_ms):>10}  ({100 - share_pct:5.1f}%)")
    print(f"LLM Think / Wait : {_fmt_sec(wait_ms):>10}  ({share_pct:5.1f}%)")

    if summary["by_tool"]:
        print("\n--- Per-Tool Breakdown ---")
        print(f"{'TOOL':<22} {'CALLS':>6} {'ERRORS':>7} {'TOTAL EXEC':>12} {'AVG EXEC':>10}")
        for tool_name, stats in sorted(
            summary["by_tool"].items(), key=lambda kv: kv[1]["exec_ms"], reverse=True
        ):
            calls = stats["calls"]
            avg_ms = round(stats["exec_ms"] / calls) if calls else 0
            print(
                f"{tool_name:<22} {calls:>6} {stats['errors']:>7} "
                f"{_fmt_sec(stats['exec_ms']):>12} {_fmt_sec(avg_ms):>10}"
            )

    filtered_tail = [
        r for r in records if (args.session is None or r.get("session_id") == args.session)
    ][-max(0, args.tail) :]
    if filtered_tail:
        print(f"\n--- Last {len(filtered_tail)} Events ---")
        for r in filtered_tail:
            ts = str(r.get("ts", ""))[11:23]
            status = "OK  " if r.get("ok", True) else "FAIL"
            gap = f" gap={r['idle_gap_ms']}ms" if r.get("idle_gap_ms") is not None else ""
            err = f" err={r['error']}" if r.get("error") else ""
            print(
                f"[{ts}] {status} {str(r.get('tool', '')):<26} "
                f"dur={int(r.get('duration_ms') or 0):>4}ms{gap}{err}"
            )

    if summary["recent_errors"]:
        print("\n--- Recent Errors ---")
        for err_item in summary["recent_errors"]:
            print(
                f"- {err_item['ts']} | {err_item['tool']} | {err_item['error']} "
                f"| shot={err_item.get('error_screenshot') or '-'}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
