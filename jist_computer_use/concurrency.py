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

import getpass
import json
import os
import random
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_IS_WINDOWS_KERNEL = os.name == "nt"

if _IS_WINDOWS_KERNEL:
    import ctypes
    import msvcrt

    fcntl = None  # type: ignore[assignment]
else:
    import fcntl

    msvcrt = None  # type: ignore[assignment]

from .config import SETTINGS
from .logger import TELEMETRY


class DisplayLockTimeoutError(TimeoutError):
    """Raised when another process holds the X11 display lock longer than timeout_sec."""


_PROCESS_LOCK = threading.RLock()
_HELD_LOCKS: dict[str, dict[str, int]] = {}
_PINNED_WINDOWS: dict[str, int] = {}
_EPHEMERAL_WINDOWS: dict[str, set[int]] = {}
_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _sanitize_display_key(display: str) -> str:
    cleaned = _SAFE_KEY_RE.sub("_", (display or ":99").strip())
    return cleaned or "_default"


def get_lock_dir(override_dir: Path | None = None) -> Path:
    """Return user-private lock & window-claim directory across Linux, macOS, and Windows."""
    base = override_dir or SETTINGS.lock_dir
    if base is None:
        if _IS_WINDOWS_KERNEL:
            local_app = os.environ.get("LOCALAPPDATA", "").strip()
            root = Path(local_app) if local_app else Path(tempfile.gettempdir())
            base = root / "JistComputerUse" / "locks"
        elif sys.platform == "darwin" and hasattr(os, "getuid"):
            base = Path(tempfile.gettempdir()) / f"jcu_uid{os.getuid()}"
        else:
            xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
            if xdg_runtime and os.path.isdir(xdg_runtime):
                base = Path(xdg_runtime) / "jcu"
            elif hasattr(os, "getuid"):
                base = Path(tempfile.gettempdir()) / f"jcu_uid{os.getuid()}"
            else:
                safe_user = re.sub(r"[^A-Za-z0-9_.-]+", "_", getpass.getuser() or "user")
                base = Path(tempfile.gettempdir()) / f"jcu_{safe_user}"
    base.mkdir(parents=True, exist_ok=True)
    if not _IS_WINDOWS_KERNEL:
        try:
            os.chmod(base, 0o700)
        except OSError:
            pass
    return base


def _lock_file_path(display: str, lock_dir: Path | None = None) -> Path:
    return get_lock_dir(lock_dir) / f"display_{_sanitize_display_key(display)}.lock"


def _claims_file_path(display: str, lock_dir: Path | None = None) -> Path:
    return get_lock_dir(lock_dir) / f"claims_{_sanitize_display_key(display)}.json"


def _activity_file_path(display: str, lock_dir: Path | None = None) -> Path:
    return get_lock_dir(lock_dir) / f"activity_{_sanitize_display_key(display)}.json"


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if _IS_WINDOWS_KERNEL:
        # Never call os.kill(pid, 0) on Windows NT (0 == CTRL_C_EVENT!)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = ctypes.get_last_error() or kernel32.GetLastError()
            return err == 5  # ERROR_ACCESS_DENIED => process exists under another privilege
        try:
            exit_code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return int(exit_code.value) == STILL_ACTIVE
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _try_lock_fd_nonblocking(fd: int) -> None:
    """Acquire an exclusive non-blocking OS file lock on `fd` (raises BlockingIOError/OSError if busy)."""
    if _IS_WINDOWS_KERNEL:
        os.lseek(fd, 0, os.SEEK_SET)
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"1")
            os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[union-attr]
        except OSError as exc:
            raise BlockingIOError(str(exc)) from exc
    else:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[union-attr]


def _unlock_fd(fd: int) -> None:
    """Release an OS file lock acquired by `_try_lock_fd_nonblocking`."""
    if _IS_WINDOWS_KERNEL:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # type: ignore[union-attr]
        except OSError:
            pass
    else:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)  # type: ignore[union-attr]
        except OSError:
            pass


def _acquire_os_flock(lock_path: Path, timeout_sec: float) -> tuple[int, int]:
    """Open `lock_path` and acquire an exclusive OS lock up to `timeout_sec`, returning `(fd, wait_ms)`."""
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(lock_path), flags, 0o600)
    t0 = time.monotonic()
    deadline = t0 + max(0.05, float(timeout_sec))
    try:
        while True:
            try:
                _try_lock_fd_nonblocking(fd)
                wait_ms = round((time.monotonic() - t0) * 1000)
                return fd, wait_ms
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise DisplayLockTimeoutError(
                        f"Timed out after {timeout_sec:.1f}s waiting for display lock ({lock_path})."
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
                    _unlock_fd(fd_to_close)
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
            _unlock_fd(fd_to_close)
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


@contextmanager
def try_nonblocking_display_lock(
    display: str,
    *,
    lock_dir: Path | None = None,
) -> Iterator[bool]:
    """Attempt to acquire an exclusive non-blocking `flock` on `display` (for background GC/hibernation)."""
    d_key = _sanitize_display_key(display)
    lock_path = _lock_file_path(display, lock_dir=lock_dir)
    fd = -1
    acquired = False
    with _PROCESS_LOCK:
        existing = _HELD_LOCKS.get(d_key)
        if existing is not None and existing["depth"] > 0:
            yield False
            return
        try:
            flags = os.O_CREAT | os.O_RDWR
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY
            fd = os.open(str(lock_path), flags, 0o600)
            _try_lock_fd_nonblocking(fd)
            _HELD_LOCKS[d_key] = {"fd": fd, "depth": 1}
            acquired = True
        except (BlockingIOError, OSError):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            fd = -1

    if not acquired:
        yield False
        return

    try:
        yield True
    finally:
        with _PROCESS_LOCK:
            cur = _HELD_LOCKS.pop(d_key, None)
            fd_to_close = cur["fd"] if cur is not None else fd
            if fd_to_close >= 0:
                _unlock_fd(fd_to_close)
                try:
                    os.close(fd_to_close)
                except OSError:
                    pass


def _read_live_claims(
    display: str,
    lock_dir: Path | None = None,
    *,
    claim_ttl_sec: float | None = None,
    now: float | None = None,
) -> dict[str, dict[str, Any]]:
    path = _claims_file_path(display, lock_dir=lock_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
    except Exception:
        return {}

    eff_now = time.time() if now is None else float(now)
    ttl = SETTINGS.window_claim_ttl_sec if claim_ttl_sec is None else float(claim_ttl_sec)
    alive: dict[str, dict[str, Any]] = {}
    dirty = False
    for pid_str, info in raw.items():
        try:
            pid = int(pid_str)
            wid = int((info or {}).get("window_id", 0))
            ts = float((info or {}).get("ts", 0.0))
        except (TypeError, ValueError):
            dirty = True
            continue
        if wid <= 0 or not is_pid_alive(pid):
            dirty = True
            continue
        if ttl > 0.0 and ts > 0.0 and (eff_now - ts) > ttl:
            dirty = True
            continue
        alive[str(pid)] = {"window_id": wid, "ts": ts}

    if dirty:
        _write_live_claims(display, alive, lock_dir=lock_dir)
    return alive


def _write_live_claims(
    display: str,
    claims: dict[str, dict[str, Any]],
    lock_dir: Path | None = None,
) -> None:
    path = _claims_file_path(display, lock_dir=lock_dir)
    tmp_path = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp_path.write_text(json.dumps(claims, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError:
        pass


def _read_activity_state(display: str, lock_dir: Path | None = None) -> dict[str, Any]:
    path = _activity_file_path(display, lock_dir=lock_dir)
    if not path.is_file():
        return {"last_active_ts": 0.0, "windows": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {"last_active_ts": 0.0, "windows": {}}
        wins = raw.get("windows")
        if not isinstance(wins, dict):
            raw["windows"] = {}
        return raw
    except Exception:
        return {"last_active_ts": 0.0, "windows": {}}


def _write_activity_state(
    display: str,
    state: dict[str, Any],
    lock_dir: Path | None = None,
) -> None:
    path = _activity_file_path(display, lock_dir=lock_dir)
    tmp_path = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError:
        pass


def record_window_activity(
    window_id: int,
    display: str,
    *,
    ephemeral: bool | None = None,
    owner_pid: int | None = None,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> None:
    """Record per-window activity timestamp and optional `ephemeral` concurrency flag."""
    if not window_id or int(window_id) <= 0:
        return
    d_key = (display or ":99").strip()
    eff_now = time.time() if now is None else float(now)
    eff_pid = os.getpid() if owner_pid is None else int(owner_pid)
    wid = int(window_id)

    if ephemeral is True and eff_pid == os.getpid():
        with _PROCESS_LOCK:
            _EPHEMERAL_WINDOWS.setdefault(d_key, set()).add(wid)
    elif ephemeral is False and eff_pid == os.getpid():
        with _PROCESS_LOCK:
            if d_key in _EPHEMERAL_WINDOWS:
                _EPHEMERAL_WINDOWS[d_key].discard(wid)

    state = _read_activity_state(d_key, lock_dir=lock_dir)
    state["last_active_ts"] = max(float(state.get("last_active_ts") or 0.0), eff_now)
    wins = state.setdefault("windows", {})
    entry = dict(wins.get(str(wid)) or {})
    entry["last_used_ts"] = eff_now
    entry["owner_pid"] = eff_pid
    if ephemeral is not None:
        entry["ephemeral"] = bool(ephemeral)
    else:
        entry.setdefault("ephemeral", False)
    wins[str(wid)] = entry
    _write_activity_state(d_key, state, lock_dir=lock_dir)


def remove_window_activity(
    window_id: int,
    display: str,
    *,
    lock_dir: Path | None = None,
) -> None:
    d_key = (display or ":99").strip()
    wid = int(window_id)
    with _PROCESS_LOCK:
        if d_key in _EPHEMERAL_WINDOWS:
            _EPHEMERAL_WINDOWS[d_key].discard(wid)
    state = _read_activity_state(d_key, lock_dir=lock_dir)
    wins = state.get("windows")
    if isinstance(wins, dict) and str(wid) in wins:
        wins.pop(str(wid), None)
        _write_activity_state(d_key, state, lock_dir=lock_dir)


def get_window_idle_seconds(
    window_id: int,
    display: str,
    *,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> float | None:
    """Return seconds since `window_id` was last used, or `None` if never tracked."""
    d_key = (display or ":99").strip()
    state = _read_activity_state(d_key, lock_dir=lock_dir)
    entry = (state.get("windows") or {}).get(str(int(window_id)))
    if not isinstance(entry, dict):
        return None
    ts = float(entry.get("last_used_ts") or 0.0)
    if ts <= 0.0:
        return None
    eff_now = time.time() if now is None else float(now)
    return max(0.0, eff_now - ts)


def is_window_ephemeral(
    window_id: int,
    display: str,
    *,
    lock_dir: Path | None = None,
) -> bool:
    d_key = (display or ":99").strip()
    wid = int(window_id)
    with _PROCESS_LOCK:
        if wid in _EPHEMERAL_WINDOWS.get(d_key, set()):
            return True
    state = _read_activity_state(d_key, lock_dir=lock_dir)
    entry = (state.get("windows") or {}).get(str(wid))
    return bool(isinstance(entry, dict) and entry.get("ephemeral"))


def get_stale_ephemeral_windows(
    display: str,
    *,
    live_wids: set[int] | None = None,
    claim_ttl_sec: float | None = None,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> list[int]:
    """Return temporary concurrency windows whose owner session exited or went idle past `claim_ttl_sec`."""
    d_key = (display or ":99").strip()
    eff_now = time.time() if now is None else float(now)
    ttl = SETTINGS.window_claim_ttl_sec if claim_ttl_sec is None else float(claim_ttl_sec)
    active_claims = _read_live_claims(
        d_key, lock_dir=lock_dir, claim_ttl_sec=ttl, now=eff_now
    )
    actively_claimed_wids = {int(info["window_id"]) for info in active_claims.values()}

    state = _read_activity_state(d_key, lock_dir=lock_dir)
    wins = state.get("windows") or {}
    stale: list[int] = []
    dirty = False

    for wid_str in list(wins.keys()):
        try:
            wid = int(wid_str)
        except (TypeError, ValueError):
            wins.pop(wid_str, None)
            dirty = True
            continue
        if live_wids is not None and wid not in live_wids:
            wins.pop(wid_str, None)
            dirty = True
            continue
        entry = wins.get(wid_str) or {}
        if not entry.get("ephemeral"):
            continue
        if wid in actively_claimed_wids:
            continue
        owner_pid = int(entry.get("owner_pid") or 0)
        last_ts = float(entry.get("last_used_ts") or 0.0)
        owner_dead = owner_pid <= 0 or not is_pid_alive(owner_pid)
        idle_expired = ttl > 0.0 and last_ts > 0.0 and (eff_now - last_ts) > ttl
        if owner_dead or idle_expired:
            stale.append(wid)

    if dirty:
        _write_activity_state(d_key, state, lock_dir=lock_dir)
    return stale


def pop_session_ephemeral_windows(display: str | None = None) -> list[tuple[str, int]]:
    """Pop all ephemeral `(display, window_id)` entries spawned by this MCP process (for `atexit`)."""
    out: list[tuple[str, int]] = []
    with _PROCESS_LOCK:
        if display is not None:
            d_key = display.strip()
            for wid in sorted(_EPHEMERAL_WINDOWS.pop(d_key, set())):
                out.append((d_key, wid))
        else:
            for d_key, wids in list(_EPHEMERAL_WINDOWS.items()):
                for wid in sorted(wids):
                    out.append((d_key, wid))
            _EPHEMERAL_WINDOWS.clear()
    return out


def touch_display_activity(
    display: str,
    *,
    window_id: int | None = None,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> None:
    """Refresh `display` global activity timestamp and renew this process's window claim TTL."""
    d_key = (display or ":99").strip()
    eff_now = time.time() if now is None else float(now)
    pinned = window_id if window_id is not None else _PINNED_WINDOWS.get(d_key)

    state = _read_activity_state(d_key, lock_dir=lock_dir)
    state["last_active_ts"] = eff_now
    state["last_active_pid"] = os.getpid()
    if pinned and int(pinned) > 0:
        wins = state.setdefault("windows", {})
        entry = dict(wins.get(str(int(pinned))) or {})
        entry["last_used_ts"] = eff_now
        entry.setdefault("owner_pid", os.getpid())
        entry.setdefault("ephemeral", False)
        wins[str(int(pinned))] = entry
    _write_activity_state(d_key, state, lock_dir=lock_dir)

    my_wid = _PINNED_WINDOWS.get(d_key)
    if my_wid and my_wid > 0:
        claims = _read_live_claims(d_key, lock_dir=lock_dir, now=eff_now)
        claims[str(os.getpid())] = {"window_id": int(my_wid), "ts": eff_now}
        _write_live_claims(d_key, claims, lock_dir=lock_dir)


def get_display_idle_seconds(
    display: str,
    *,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> float | None:
    """Return seconds since any MCP session or takeover user last touched `display`."""
    d_key = (display or ":99").strip()
    state = _read_activity_state(d_key, lock_dir=lock_dir)
    ts = float(state.get("last_active_ts") or 0.0)
    if ts <= 0.0:
        return None
    eff_now = time.time() if now is None else float(now)
    return max(0.0, eff_now - ts)


def clear_display_window_tracking(
    display: str,
    *,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> None:
    """Reset window claims and activity entries after `:99` Chrome hibernation/shutdown."""
    d_key = (display or ":99").strip()
    eff_now = time.time() if now is None else float(now)
    with _PROCESS_LOCK:
        _PINNED_WINDOWS.pop(d_key, None)
        _EPHEMERAL_WINDOWS.pop(d_key, None)
    _write_live_claims(d_key, {}, lock_dir=lock_dir)
    state = _read_activity_state(d_key, lock_dir=lock_dir)
    state["windows"] = {}
    state["last_hibernated_ts"] = eff_now
    _write_activity_state(d_key, state, lock_dir=lock_dir)


def pin_session_window(
    window_id: int | None,
    display: str,
    *,
    pid: int | None = None,
    ephemeral: bool | None = None,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> None:
    """Pin `window_id` to this MCP server process for `display` and publish live PID claim."""
    d_key = (display or ":99").strip()
    eff_pid = os.getpid() if pid is None else int(pid)
    eff_now = time.time() if now is None else float(now)
    if not window_id:
        if eff_pid == os.getpid():
            _PINNED_WINDOWS.pop(d_key, None)
        claims = _read_live_claims(d_key, lock_dir=lock_dir, now=eff_now)
        if str(eff_pid) in claims:
            claims.pop(str(eff_pid), None)
            _write_live_claims(d_key, claims, lock_dir=lock_dir)
        return

    wid = int(window_id)
    if eff_pid == os.getpid():
        _PINNED_WINDOWS[d_key] = wid
    claims = _read_live_claims(d_key, lock_dir=lock_dir, now=eff_now)
    claims[str(eff_pid)] = {"window_id": wid, "ts": eff_now}
    _write_live_claims(d_key, claims, lock_dir=lock_dir)
    record_window_activity(
        wid,
        d_key,
        ephemeral=ephemeral,
        owner_pid=eff_pid,
        lock_dir=lock_dir,
        now=eff_now,
    )


def get_pinned_window(display: str) -> int | None:
    return _PINNED_WINDOWS.get((display or ":99").strip())


def get_other_claimed_windows(
    display: str,
    *,
    current_pid: int | None = None,
    claim_ttl_sec: float | None = None,
    lock_dir: Path | None = None,
    now: float | None = None,
) -> dict[int, int]:
    """Return `{window_id: owner_pid}` for windows actively claimed by OTHER live MCP server PIDs."""
    my_pid = os.getpid() if current_pid is None else int(current_pid)
    claims = _read_live_claims(
        display,
        lock_dir=lock_dir,
        claim_ttl_sec=claim_ttl_sec,
        now=now,
    )
    other: dict[int, int] = {}
    for pid_str, info in claims.items():
        pid = int(pid_str)
        if pid != my_pid:
            other[int(info["window_id"])] = pid
    return other
