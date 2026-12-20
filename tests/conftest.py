"""Global pytest fixtures ensuring tests never touch live `$XDG_RUNTIME_DIR/jcu` runtime state."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_jcu_runtime_lock_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect `JCU_LOCK_DIR` and `SETTINGS.lock_dir` to an isolated per-test temp directory."""
    from jist_computer_use import concurrency, config, desktop_ops, x11_driver

    isolated_lock_dir = tmp_path / "_jcu_pytest_locks"
    isolated_lock_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JCU_LOCK_DIR", str(isolated_lock_dir))

    for mod in (config, concurrency, desktop_ops, x11_driver):
        cur = getattr(mod, "SETTINGS", None)
        if cur is not None and hasattr(cur, "lock_dir"):
            monkeypatch.setattr(mod, "SETTINGS", replace(cur, lock_dir=isolated_lock_dir))
