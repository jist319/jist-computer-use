"""Centralized configuration for JistComputerUse (`jist-computer-use`, including Gemini Decision 2 settings)."""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _x11_socket_exists(display: str) -> bool:
    cleaned = (display or "").strip()
    if not cleaned.startswith(":"):
        return False
    num_part = cleaned[1:].split(".", 1)[0]
    if not num_part.isdigit():
        return False
    return os.path.exists(f"/tmp/.X11-unix/X{num_part}")


def _detect_live_linux_host_display(exclude_display: str = "") -> str:
    """Detect the active physical Linux X11 host display (`:0`, `:1`, etc.) dynamically."""
    excl = (exclude_display or "").strip()
    if excl.lower() == "auto":
        excl = ""

    candidates: list[str] = []
    env_dpy = os.environ.get("DISPLAY", "").strip()
    if env_dpy and env_dpy != excl:
        candidates.append(env_dpy)

    if shutil.which("systemctl"):
        try:
            proc = subprocess.run(
                ["systemctl", "--user", "show-environment"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    if line.startswith("DISPLAY="):
                        sys_dpy = line.split("=", 1)[1].strip()
                        if sys_dpy and sys_dpy != excl:
                            candidates.append(sys_dpy)
                        break
        except Exception:
            pass

    if hasattr(os, "getuid"):
        uid = os.getuid()
        sock_nums: list[int] = []
        try:
            for entry in Path("/tmp/.X11-unix").iterdir():
                name = entry.name
                if not (name.startswith("X") and name[1:].isdigit()):
                    continue
                num = int(name[1:])
                if num >= 90 or f":{num}" == excl:
                    continue
                try:
                    if entry.stat().st_uid == uid:
                        sock_nums.append(num)
                except OSError:
                    continue
        except OSError:
            pass
        for num in sorted(sock_nums):
            candidates.append(f":{num}")

    seen: set[str] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        if _x11_socket_exists(cand):
            return cand

    return env_dpy if (env_dpy and env_dpy != excl) else ":0"


def _default_host_display() -> str:
    if sys.platform == "win32":
        return "win32:console"
    if sys.platform == "darwin":
        return "macos:console"
    return _detect_live_linux_host_display()


def _resolve_smart_default_display(raw_display: str, host_display: str) -> str:
    """Resolve `JCU_DISPLAY` safely so `:99` in `.env` never breaks Windows/macOS, and `auto` picks `:99` on Linux when TigerVNC is installed."""
    cleaned = (raw_display or "").strip()
    low = cleaned.lower()

    if sys.platform == "win32":
        if not cleaned or low == "auto" or cleaned.startswith(":"):
            return "win32:console"
        return cleaned

    if sys.platform == "darwin":
        if not cleaned or low == "auto" or cleaned.startswith(":"):
            return "macos:console"
        return cleaned

    # Linux
    if not cleaned or low == "auto":
        has_vnc = bool(
            shutil.which("Xtigervnc") or os.path.exists(os.path.expanduser("~/.local/bin/Xtigervnc"))
        )
        has_ob = bool(
            shutil.which("openbox") or os.path.exists(os.path.expanduser("~/.local/bin/openbox"))
        )
        if has_vnc and has_ob:
            return ":99"
        return host_display
    return cleaned


def _default_agent_chrome_dir() -> Path:
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / "Google" / "Chrome-Agent"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome-Agent"
    return Path.home() / ".config" / "google-chrome-agent"


def _default_chrome_gpu_flags() -> str:
    if sys.platform.startswith("linux"):
        return "--ozone-platform=x11 --use-gl=angle --use-angle=vulkan --ignore-gpu-blocklist"
    return "--ignore-gpu-blocklist"


def _default_user_config_dir() -> Path:
    if sys.platform == "win32":
        app_data = os.environ.get("APPDATA", "").strip() or os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(app_data) if app_data else (Path.home() / "AppData" / "Roaming")
        return base / "JistComputerUse"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "JistComputerUse"
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_cfg) if xdg_cfg else (Path.home() / ".config")
    return base / "jist-computer-use"


def _default_log_dir() -> Path:
    # Keep repo-local `logs/` when running from a writable source checkout; fall back to user cache/log dir for `uvx` installs
    if (PROJECT_ROOT / "pyproject.toml").is_file() and os.access(PROJECT_ROOT, os.W_OK):
        return PROJECT_ROOT / "logs"
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else Path(tempfile.gettempdir())
        return base / "JistComputerUse" / "logs"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "JistComputerUse"
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg_cache) if xdg_cache else (Path.home() / ".cache")
    return base / "jist-computer-use" / "logs"


_INITIAL_HOST_DISPLAY = _default_host_display()


def parse_dotenv_file(env_path: Path) -> dict[str, str]:
    """Parse key=value entries from a .env file (UTF-8, UTF-8-BOM, or Windows PowerShell UTF-16) without mutating os.environ."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    try:
        raw_bytes = env_path.read_bytes()
        text = ""
        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw_bytes.decode("utf-16", errors="replace")
        else:
            text = raw_bytes.decode("utf-8-sig", errors="replace")
        for raw_line in text.splitlines():
            line = raw_line.strip().lstrip("\ufeff")
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip("'").strip('"')
            if key:
                values[key] = val
    except (OSError, UnicodeError):
        pass
    return values


def _load_dotenv_if_present(env_path: Path) -> None:
    """Lightweight .env loader that preserves existing non-empty environment variables."""
    for key, val in parse_dotenv_file(env_path).items():
        if not os.environ.get(key):
            os.environ[key] = val


def _env_raw(names: str | tuple[str, ...]) -> str | None:
    """Look up primary `JCU_*` env var with automatic fallback to legacy `HCU_*` alias."""
    candidates = (names,) if isinstance(names, str) else names
    for name in candidates:
        val = os.environ.get(name)
        if val is not None:
            return val
    if isinstance(names, str) and names.startswith("JCU_"):
        legacy = "HCU_" + names[4:]
        return os.environ.get(legacy)
    return None


def _env_str(names: str | tuple[str, ...], default: str = "") -> str:
    raw = _env_raw(names)
    if raw is None:
        return default
    return raw.strip()


def _env_bool(names: str | tuple[str, ...], default: bool) -> bool:
    raw = _env_raw(names)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(names: str | tuple[str, ...], default: int, minimum: int = 1) -> int:
    raw = _env_raw(names)
    if raw is None:
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def _env_float(names: str | tuple[str, ...], default: float, minimum: float = 0.0) -> float:
    raw = _env_raw(names)
    if raw is None:
        return default
    try:
        return max(minimum, float(raw.strip()))
    except ValueError:
        return default


def resolve_gemini_api_key(dotenv_path: Path | None = None) -> str:
    """Resolve GEMINI_API_KEY dynamically from env or .env (supports hot-reload across repo, cwd, & user config)."""
    key_names = ("GEMINI_API_KEY", "JCU_GEMINI_API_KEY", "HCU_GEMINI_API_KEY", "GOOGLE_API_KEY")
    for env_key in key_names:
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    candidates = (
        [dotenv_path]
        if dotenv_path is not None
        else [
            PROJECT_ROOT / ".env",
            Path.cwd() / ".env",
            _default_user_config_dir() / ".env",
        ]
    )
    for path in candidates:
        disk_vals = parse_dotenv_file(path)
        for env_key in key_names:
            val = disk_vals.get(env_key, "").strip()
            if val:
                return val
    return ""


# Backward-compatible alias for legacy external imports
resolve_typesafe_api_key = resolve_gemini_api_key


@dataclass(frozen=True)
class Settings:
    project_root: Path = PROJECT_ROOT
    log_dir: Path = PROJECT_ROOT / "logs"
    log_level: str = "INFO"
    server_log_max_bytes: int = 5 * 1024 * 1024
    action_log_max_bytes: int = 10 * 1024 * 1024
    log_backup_count: int = 5
    redact_text: bool = False
    save_error_screenshots: bool = True
    max_error_screenshots: int = 30
    default_speed_factor: float = 1.9
    default_jitter: float = 0.3
    gemini_base_url: str = "https://generativelanguage.googleapis.com"
    gemini_decision_model: str = "gemini-decision-2"
    decision_l1_min_confidence: float = 0.72
    decision_min_visible_prob: float = 0.55
    decision_min_confidence: float = 0.58
    decision_grid_size: int = 15
    decision_refine_pass2: bool = True
    decision_safety_halt_prob: float = 0.72
    decision_timeout_sec: float = 15.0
    smart_step_auto_heal_retries: int = 2
    default_display: str = ""
    host_display: str = _INITIAL_HOST_DISPLAY
    auto_start_virtual_display: bool = True
    auto_open_viewer: bool = True
    virtual_chrome_user_data_dir: Path = _default_agent_chrome_dir()
    virtual_chrome_gpu_flags: str = _default_chrome_gpu_flags()
    display_lock_timeout_sec: float = 120.0
    window_claim_ttl_sec: float = 180.0
    single_window_per_profile: bool = True
    stale_window_rotate_sec: float = 600.0
    chrome_idle_hibernate_sec: float = 1500.0
    lock_dir: Path | None = None

    @property
    def jev_min_visible_prob(self) -> float:
        return self.decision_min_visible_prob

    @property
    def jev_min_box_confidence(self) -> float:
        return self.decision_min_confidence

    @property
    def jev_safety_halt_prob(self) -> float:
        return self.decision_safety_halt_prob

    @property
    def jev_timeout_sec(self) -> float:
        return self.decision_timeout_sec

    @property
    def server_log_path(self) -> Path:
        return self.log_dir / "server.log"

    @property
    def action_log_path(self) -> Path:
        return self.log_dir / "actions.jsonl"

    @property
    def error_shots_dir(self) -> Path:
        return self.log_dir / "error_shots"

    @property
    def site_memory_path(self) -> Path:
        return self.log_dir / "site_memory.json"


def load_settings(dotenv_path: Path | None = None) -> Settings:
    if dotenv_path is not None:
        _load_dotenv_if_present(dotenv_path)
    else:
        for candidate in (PROJECT_ROOT / ".env", Path.cwd() / ".env", _default_user_config_dir() / ".env"):
            _load_dotenv_if_present(candidate)

    raw_log_dir = _env_str("JCU_LOG_DIR")
    log_dir = Path(raw_log_dir).expanduser().resolve() if raw_log_dir else _default_log_dir()

    raw_default_display = _env_str("JCU_DISPLAY")
    raw_host_display = _env_str("JCU_HOST_DISPLAY")
    if not raw_host_display or raw_host_display.lower() == "auto":
        host_display = (
            _detect_live_linux_host_display(exclude_display=raw_default_display)
            if sys.platform.startswith("linux")
            else _INITIAL_HOST_DISPLAY
        )
    else:
        host_display = raw_host_display
    default_display = _resolve_smart_default_display(raw_default_display, host_display)
    if (
        raw_default_display
        and raw_default_display.lower() != "auto"
        and sys.platform.startswith("linux")
        and default_display.startswith(":")
    ):
        os.environ["DISPLAY"] = default_display

    raw_chrome_dir = _env_str("JCU_CHROME_USER_DATA_DIR")
    chrome_user_data_dir = (
        Path(raw_chrome_dir).expanduser().resolve()
        if raw_chrome_dir
        else _default_agent_chrome_dir()
    )
    default_gpu_flags = _default_chrome_gpu_flags()
    chrome_gpu_flags = _env_str("JCU_CHROME_GPU_FLAGS", default_gpu_flags)

    raw_lock_dir = _env_str("JCU_LOCK_DIR")
    lock_dir = Path(raw_lock_dir).expanduser().resolve() if raw_lock_dir else None

    raw_base_url = (
        _env_raw("JCU_GEMINI_BASE_URL")
        or os.environ.get("GEMINI_BASE_URL")
        or "https://generativelanguage.googleapis.com"
    )
    grid_sz = min(15, max(4, _env_int("JCU_DECISION_GRID_SIZE", 15, minimum=4)))

    return Settings(
        project_root=PROJECT_ROOT,
        log_dir=log_dir,
        log_level=_env_str("JCU_LOG_LEVEL", "INFO").upper() or "INFO",
        server_log_max_bytes=_env_int("JCU_SERVER_LOG_MAX_MB", 5) * 1024 * 1024,
        action_log_max_bytes=_env_int("JCU_ACTION_LOG_MAX_MB", 10) * 1024 * 1024,
        log_backup_count=_env_int("JCU_LOG_BACKUP_COUNT", 5),
        redact_text=_env_bool("JCU_REDACT_TEXT", False),
        save_error_screenshots=_env_bool("JCU_SAVE_ERROR_SCREENSHOTS", True),
        max_error_screenshots=_env_int("JCU_MAX_ERROR_SCREENSHOTS", 30),
        default_speed_factor=_env_float("JCU_DEFAULT_SPEED_FACTOR", 1.9, minimum=0.3),
        default_jitter=_env_float("JCU_DEFAULT_JITTER", 0.3, minimum=0.0),
        gemini_base_url=raw_base_url.strip().rstrip("/"),
        gemini_decision_model=(
            _env_str("JCU_GEMINI_DECISION_MODEL")
            or os.environ.get("GEMINI_DECISION_MODEL", "gemini-decision-2").strip()
            or "gemini-decision-2"
        ),
        decision_l1_min_confidence=_env_float("JCU_DECISION_L1_MIN_CONFIDENCE", 0.72, minimum=0.1),
        decision_min_visible_prob=_env_float(
            "JCU_DECISION_MIN_VISIBLE_PROB",
            _env_float("JCU_JEV_MIN_VISIBLE_PROB", 0.55, minimum=0.05),
            minimum=0.05,
        ),
        decision_min_confidence=_env_float(
            "JCU_DECISION_MIN_CONFIDENCE",
            _env_float("JCU_JEV_MIN_BOX_CONFIDENCE", 0.58, minimum=0.05),
            minimum=0.05,
        ),
        decision_grid_size=grid_sz,
        decision_refine_pass2=_env_bool("JCU_DECISION_REFINE_PASS2", True),
        decision_safety_halt_prob=_env_float(
            "JCU_DECISION_SAFETY_HALT_PROB",
            _env_float("JCU_JEV_SAFETY_HALT_PROB", 0.72, minimum=0.2),
            minimum=0.2,
        ),
        decision_timeout_sec=_env_float(
            "JCU_DECISION_TIMEOUT_SEC",
            _env_float("JCU_JEV_TIMEOUT_SEC", 15.0, minimum=2.0),
            minimum=2.0,
        ),
        smart_step_auto_heal_retries=_env_int("JCU_SMART_STEP_AUTO_HEAL_RETRIES", 2, minimum=0),
        default_display=default_display,
        host_display=host_display,
        auto_start_virtual_display=_env_bool("JCU_AUTO_START_VIRTUAL_DISPLAY", True),
        auto_open_viewer=_env_bool("JCU_AUTO_OPEN_VIEWER", True),
        virtual_chrome_user_data_dir=chrome_user_data_dir,
        virtual_chrome_gpu_flags=chrome_gpu_flags,
        display_lock_timeout_sec=_env_float("JCU_DISPLAY_LOCK_TIMEOUT_SEC", 120.0, minimum=1.0),
        window_claim_ttl_sec=_env_float("JCU_CLAIM_TTL_SEC", 180.0, minimum=0.0),
        single_window_per_profile=_env_bool("JCU_SINGLE_WINDOW_PER_PROFILE", True),
        stale_window_rotate_sec=_env_float("JCU_STALE_WINDOW_ROTATE_SEC", 600.0, minimum=0.0),
        chrome_idle_hibernate_sec=_env_float("JCU_CHROME_IDLE_HIBERNATE_SEC", 1500.0, minimum=0.0),
        lock_dir=lock_dir,
    )


SETTINGS = load_settings()
