"""Cross-process X11 display mutex (`flock`) and per-session Chrome window pinning.

Allows multiple Antigravity conversations (separate `server.py` stdio processes) to share
the isolated `:99` desktop concurrently without colliding on the cursor, clipboard, or
active window focus:
1. Reentrant OS-level `fcntl.flock` serializes physical actuation bursts per X11 `DISPLAY`
   (while LLMs spend ~70% of wall-clock time thinking lock-free).
2. Live PID window-claim registry (`claims_<display>.json`) automatically spawns a dedicated
   `--new-window` when a second concurrent conversation opens Chrome tabs on `:99`.
3. Per-session `pinned_window_id` is automatically re-activated at the start of every locked
   tool turn (and after cooperative `yield_display_lock` sleeps during long uploads), keeping
   `document.hasFocus() === true` on each conversation's own window.
"""

from __future__ import annotations

import fcntl
import json
import os
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .config import SETTINGS
from .logger import TELEMETRY


class DisplayLockTimeoutError(TimeoutError):
    """Raised when another process holds the X11 display lock longer than timeout_sec."""


_PROCESS_LOCK = threading.RLock()
_HELD_LOCKS: dict[str, dict[str, int]] = {}
_PINNED_WINDOWS: dict[str, int] = {}
_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _sanitize_display_key(display: str) -> str:
    cleaned = _SAFE_KEY_RE.sub("_", (display or ":99").strip())
    return cleaned or "_default"


def get_lock_dir(override_dir: Path | None = None) -> Path:
    """Return user-private lock & window-claim directory (0700)."""
    base = override_dir or SETTINGS.lock_dir
    if base is None:
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
        if xdg_runtime and os.path.isdir(xdg_runtime):
            base = Path(xdg_runtime) / "hcu"
        else:
            base = Path(f"/tmp/hcu_uid{os.getuid()}")
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base


def _lock_file_path(display: str, lock_dir: Path | None = None) -> Path:
    return get_lock_dir(lock_dir) / f"display_{_sanitize_display_key(display)}.lock"


def _claims_file_path(display: str, lock_dir: Path | None = None) -> Path:
    return get_lock_dir(lock_dir) / f"claims_{_sanitize_display_key(display)}.json"


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _acquire_os_flock(lock_path: Path, timeout_sec: float) -> tuple[int, int]:
    """Open `lock_path` and acquire an exclusive `flock` up to `timeout_sec`, returning `(fd, wait_ms)`."""
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    t0 = time.monotonic()
    deadline = t0 + max(0.05, float(timeout_sec))
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                wait_ms = round((time.monotonic() - t0) * 1000)
                return fd, wait_ms
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise DisplayLockTimeoutError(
                        f"Timed out after {timeout_sec:.1f}s waiting for X11 display lock ({lock_path})."
                    )
                time.sleep(random.uniform(0.022, 0.045))
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


@contextmanager
def display_lock(
    display: str,
    *,
    timeout_sec: float | None = None,
    lock_dir: Path | None = None,
) -> Iterator[int]:
    """Reentrant cross-process exclusive lock for `display`. Yields `lock_wait_ms`."""
    d_key = _sanitize_display_key(display)
    eff_timeout = (
        SETTINGS.display_lock_timeout_sec if timeout_sec is None else float(timeout_sec)
    )
    lock_path = _lock_file_path(display, lock_dir=lock_dir)

    with _PROCESS_LOCK:
        existing = _HELD_LOCKS.get(d_key)
        if existing is not None and existing["depth"] > 0:
            existing["depth"] += 1
            reentered = True
            wait_ms = 0
        else:
            reentered = False
            fd, wait_ms = _acquire_os_flock(lock_path, eff_timeout)
            _HELD_LOCKS[d_key] = {"fd": fd, "depth": 1}

    if wait_ms >= 50:
        TELEMETRY.info(
            "Acquired X11 display lock for DISPLAY=%s after waiting %d ms", display, wait_ms
        )

    try:
        yield wait_ms
    finally:
        with _PROCESS_LOCK:
            cur = _HELD_LOCKS.get(d_key)
            if cur is not None:
                if reentered and cur["depth"] > 1:
                    cur["depth"] -= 1
                else:
                    fd_to_close = cur["fd"]
                    _HELD_LOCKS.pop(d_key, None)
                    try:
                        fcntl.flock(fd_to_close, fcntl.LOCK_UN)
                    except OSError:
                        pass
                    try:
                        os.close(fd_to_close)
                    except OSError:
                        pass


@contextmanager
def yield_display_lock(
    display: str,
    *,
    timeout_sec: float | None = None,
    lock_dir: Path | None = None,
    on_reacquire: Callable[[], None] | None = None,
) -> Iterator[bool]:
    """Temporarily release `display_lock` during passive waits (e.g. video upload polling)
    so sibling conversations can execute turns, then re-acquire and restore window focus."""
    d_key = _sanitize_display_key(display)
    eff_timeout = (
        SETTINGS.display_lock_timeout_sec if timeout_sec is None else float(timeout_sec)
    )
    lock_path = _lock_file_path(display, lock_dir=lock_dir)

    with _PROCESS_LOCK:
        cur = _HELD_LOCKS.get(d_key)
        if cur is None or cur["depth"] <= 0:
            yielded = False
            saved_depth = 0
        else:
            yielded = True
            saved_depth = cur["depth"]
            fd_to_close = cur["fd"]
            _HELD_LOCKS.pop(d_key, None)
            try:
                fcntl.flock(fd_to_close, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd_to_close)
            except OSError:
                pass

    if not yielded:
        yield False
        return

    try:
        yield True
    finally:
        with _PROCESS_LOCK:
            fd, _ = _acquire_os_flock(lock_path, eff_timeout)
            _HELD_LOCKS[d_key] = {"fd": fd, "depth": saved_depth}
        if on_reacquire is not None:
            try:
                on_reacquire()
            except Exception as exc:
                TELEMETRY.debug("on_reacquire hook error: %s", exc)


def _read_live_claims(display: str, lock_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    path = _claims_file_path(display, lock_dir=lock_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
    except Exception:
        return {}

    alive: dict[str, dict[str, Any]] = {}
    for pid_str, info in raw.items():
        try:
            pid = int(pid_str)
            wid = int((info or {}).get("window_id", 0))
        except (TypeError, ValueError):
            continue
        if wid > 0 and is_pid_alive(pid):
            alive[str(pid)] = {"window_id": wid, "ts": float((info or {}).get("ts", 0.0))}
    return alive


def _write_live_claims(
    display: str,
    claims: dict[str, dict[str, Any]],
    lock_dir: Path | None = None,
) -> None:
    path = _claims_file_path(display, lock_dir=lock_dir)
    tmp_path = path.with_suffix(".tmp")
    try:
        tmp_path.write_text(json.dumps(claims, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError:
        pass


def pin_session_window(
    window_id: int | None,
    display: str,
    *,
    pid: int | None = None,
    lock_dir: Path | None = None,
) -> None:
    """Pin `window_id` to this MCP server process for `display` and publish live PID claim."""
    d_key = (display or ":99").strip()
    eff_pid = os.getpid() if pid is None else int(pid)
    if not window_id:
        _PINNED_WINDOWS.pop(d_key, None)
        claims = _read_live_claims(d_key, lock_dir=lock_dir)
        if str(eff_pid) in claims:
            claims.pop(str(eff_pid), None)
            _write_live_claims(d_key, claims, lock_dir=lock_dir)
        return

    wid = int(window_id)
    if eff_pid == os.getpid():
        _PINNED_WINDOWS[d_key] = wid
    claims = _read_live_claims(d_key, lock_dir=lock_dir)
    claims[str(eff_pid)] = {"window_id": wid, "ts": time.time()}
    _write_live_claims(d_key, claims, lock_dir=lock_dir)


def get_pinned_window(display: str) -> int | None:
    return _PINNED_WINDOWS.get((display or ":99").strip())


def get_other_claimed_windows(
    display: str,
    *,
    current_pid: int | None = None,
    lock_dir: Path | None = None,
) -> dict[int, int]:
    """Return `{window_id: owner_pid}` for windows claimed by OTHER live MCP server PIDs."""
    my_pid = os.getpid() if current_pid is None else int(current_pid)
    claims = _read_live_claims(display, lock_dir=lock_dir)
    other: dict[int, int] = {}
    for pid_str, info in claims.items():
        pid = int(pid_str)
        if pid != my_pid:
            other[int(info["window_id"])] = pid
    return other
