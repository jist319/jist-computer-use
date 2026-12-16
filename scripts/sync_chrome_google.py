#!/usr/bin/env python3
"""Surgical online Google/YouTube session cookie sync from host Chrome to `:99` Agent Chrome.

- Reads `~/.config/google-chrome/Default/Cookies` (plus `-wal`/`-shm`) in a temporary snapshot
  so the user's running daily Chrome on `:1` is NEVER locked, closed, or modified.
- Copies ONLY Google-ecosystem cookies (`*.google.*`, `*.youtube.com`, `*.gmail.com`,
  `*.gstatic.com`, `*.googleusercontent.com`, `*.antigravity.google`) into
  `~/.config/google-chrome-agent/Default/Cookies` (preserving all other creator-platform
  sessions logged into `:99` independently!).
- Does NOT enable Chrome Sync cloud history write-back, so automated browsing in `:99`
  never pollutes the user's main Chrome history or open tabs.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

GOOGLE_HOST_SQL_FILTER = """
(
    host_key LIKE '%.google.%'
    OR host_key LIKE 'google.%'
    OR host_key LIKE '%google.com'
    OR host_key LIKE '%.google'
    OR host_key LIKE '%youtube.com'
    OR host_key LIKE '%youtu.be'
    OR host_key LIKE '%gmail.com'
    OR host_key LIKE '%gstatic.com'
    OR host_key LIKE '%googleusercontent.com'
    OR host_key LIKE '%ggpht.com'
)
"""


def _find_cookie_db(profile_subdir: Path) -> Path | None:
    for rel in (Path("Cookies"), Path("Network") / "Cookies"):
        candidate = profile_subdir / rel
        if candidate.is_file():
            return candidate
    return None


def _snapshot_sqlite_with_wal(src_db: Path, dst_dir: Path) -> Path:
    snap_db = dst_dir / src_db.name
    for suffix in ("", "-wal", "-shm", "-journal"):
        s = Path(str(src_db) + suffix)
        if s.is_file():
            shutil.copy2(s, Path(str(snap_db) + suffix))
    return snap_db


def sync_google_cookies(
    host_chrome_dir: Path,
    agent_chrome_dir: Path,
    profile_name: str = "Default",
    disable_chrome_signin: bool = False,
) -> dict[str, object]:
    host_prof = host_chrome_dir / profile_name
    src_db = _find_cookie_db(host_prof)
    if src_db is None:
        raise FileNotFoundError(f"Host Chrome Cookies DB not found under {host_prof}")

    agent_prof = agent_chrome_dir / profile_name
    agent_prof.mkdir(parents=True, exist_ok=True)
    (agent_chrome_dir / "First Run").touch(exist_ok=True)

    # Copy Bookmarks if agent profile doesn't have one yet
    src_bm = host_prof / "Bookmarks"
    dst_bm = agent_prof / "Bookmarks"
    if src_bm.is_file() and not dst_bm.is_file():
        shutil.copy2(src_bm, dst_bm)

    # CRITICAL: Disable Chrome DICE AccountReconcilor ("Allow Chrome sign-in = false") in Agent
    # Preferences so opening chrome://newtab never auto-clears web SID/LSID Gaia cookies when
    # the Chrome browser profile avatar itself is intentionally kept signed out of Cloud Sync!
    pref_path = agent_prof / "Preferences"
    pref_data: dict[str, object] = {}
    if pref_path.is_file():
        try:
            loaded = json.loads(pref_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                pref_data = loaded
        except Exception:
            pref_data = {}
    if disable_chrome_signin:
        signin_cfg = pref_data.get("signin")
        if not isinstance(signin_cfg, dict):
            signin_cfg = {}
        signin_cfg["allowed"] = False
        signin_cfg["allowed_on_next_startup"] = False
        pref_data["signin"] = signin_cfg
    prof_cfg = pref_data.get("profile")
    if not isinstance(prof_cfg, dict):
        prof_cfg = {}
    prof_cfg["exit_type"] = "Normal"
    prof_cfg["exited_cleanly"] = True
    pref_data["profile"] = prof_cfg
    pref_path.write_text(json.dumps(pref_data, ensure_ascii=False), encoding="utf-8")

    dst_db = _find_cookie_db(agent_prof) or (agent_prof / "Cookies")

    with tempfile.TemporaryDirectory(prefix="hcu_gsync_") as td_str:
        td = Path(td_str)
        snap_src = _snapshot_sqlite_with_wal(src_db, td)

        # If destination Cookies DB does not exist yet, bootstrap schema from snapshot
        # and wipe all non-Google rows so zero non-Google cookies leak!
        bootstrapped = False
        if not dst_db.is_file():
            dst_db.parent.mkdir(parents=True, exist_ok=True)
            src_conn = sqlite3.connect(str(snap_src))
            dst_conn = sqlite3.connect(str(dst_db))
            with dst_conn:
                src_conn.backup(dst_conn)
            src_conn.close()
            with dst_conn:
                dst_conn.execute(f"DELETE FROM cookies WHERE NOT {GOOGLE_HOST_SQL_FILTER}")
            dst_conn.execute("VACUUM")
            total_google = dst_conn.execute("SELECT count(*) FROM cookies").fetchone()[0]
            hosts = [
                r[0]
                for r in dst_conn.execute(
                    "SELECT DISTINCT host_key FROM cookies ORDER BY host_key"
                ).fetchall()
            ]
            dst_conn.close()
            bootstrapped = True
            return {
                "ok": True,
                "bootstrapped": bootstrapped,
                "synced_cookies": int(total_google),
                "preserved_non_google_cookies": 0,
                "host_count": len(hosts),
                "target_db": str(dst_db),
            }

        src_conn = sqlite3.connect(str(snap_src))
        dst_conn = sqlite3.connect(str(dst_db))
        try:
            src_cols = [r[1] for r in src_conn.execute("PRAGMA table_info(cookies)").fetchall()]
            dst_cols = [r[1] for r in dst_conn.execute("PRAGMA table_info(cookies)").fetchall()]
            common_cols = [c for c in dst_cols if c in src_cols]
            if not common_cols or "host_key" not in common_cols or "encrypted_value" not in common_cols:
                raise RuntimeError("Incompatible Chromium Cookies table schema")

            col_csv = ", ".join(common_cols)
            placeholders = ", ".join("?" for _ in common_cols)
            rows = src_conn.execute(
                f"SELECT {col_csv} FROM cookies WHERE {GOOGLE_HOST_SQL_FILTER}"
            ).fetchall()

            with dst_conn:
                dst_conn.execute(f"DELETE FROM cookies WHERE {GOOGLE_HOST_SQL_FILTER}")
                dst_conn.executemany(
                    f"INSERT OR REPLACE INTO cookies ({col_csv}) VALUES ({placeholders})",
                    rows,
                )

            non_google_cnt = dst_conn.execute(
                f"SELECT count(*) FROM cookies WHERE NOT {GOOGLE_HOST_SQL_FILTER}"
            ).fetchone()[0]
            hosts = sorted({r[common_cols.index("host_key")] for r in rows})
            return {
                "ok": True,
                "bootstrapped": bootstrapped,
                "synced_cookies": len(rows),
                "preserved_non_google_cookies": int(non_google_cnt),
                "host_count": len(hosts),
                "target_db": str(dst_db),
            }
        finally:
            src_conn.close()
            dst_conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sync Google/YouTube login cookies from host Chrome into Agent Chrome (:99)"
    )
    parser.add_argument(
        "--host-dir",
        type=Path,
        default=Path.home() / ".config" / "google-chrome",
    )
    parser.add_argument(
        "--agent-dir",
        type=Path,
        default=Path.home() / ".config" / "google-chrome-agent",
    )
    parser.add_argument("--profile", default="Default")
    args = parser.parse_args()

    res = sync_google_cookies(
        host_chrome_dir=args.host_dir.expanduser().resolve(),
        agent_chrome_dir=args.agent_dir.expanduser().resolve(),
        profile_name=args.profile,
    )
    print(
        f"[OK] Synced {res['synced_cookies']} Google/YouTube cookies across {res['host_count']} domains "
        f"-> {res['target_db']} (preserved {res['preserved_non_google_cookies']} non-Google cookies)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
