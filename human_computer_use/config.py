"""Centralized configuration for human-computer-use (including TypeSafe JEV settings)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_INITIAL_HOST_DISPLAY = os.environ.get("DISPLAY", "").strip() or ":1"


def parse_dotenv_file(env_path: Path) -> dict[str, str]:
    """Parse key=value entries from a .env file without mutating os.environ."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip("'").strip('"')
            if key:
                values[key] = val
    except OSError:
        pass
    return values


def _load_dotenv_if_present(env_path: Path) -> None:
    """Lightweight .env loader that preserves existing non-empty environment variables."""
    for key, val in parse_dotenv_file(env_path).items():
        if not os.environ.get(key):
            os.environ[key] = val


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(minimum, float(raw.strip()))
    except ValueError:
        return default


def resolve_typesafe_api_key(dotenv_path: Path | None = None) -> str:
    """Resolve TYPESAFE_API_KEY dynamically from env or .env (supports hot-reload after editing .env)."""
    for env_key in ("TYPESAFE_API_KEY", "HCU_TYPESAFE_API_KEY"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    disk_vals = parse_dotenv_file(dotenv_path or (PROJECT_ROOT / ".env"))
    for env_key in ("TYPESAFE_API_KEY", "HCU_TYPESAFE_API_KEY"):
        val = disk_vals.get(env_key, "").strip()
        if val:
            return val
    return ""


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
    default_speed_factor: float = 2.6
    default_jitter: float = 0.3
    typesafe_base_url: str = "https://api.typesafe.ai"
    typesafe_model: str = "jev-1.14.0"
    jev_min_visible_prob: float = 0.55
    jev_min_box_confidence: float = 0.60
    jev_refine_below_confidence: float = 0.78
    jev_safety_halt_prob: float = 0.72
    jev_timeout_sec: float = 15.0
    default_display: str = ""
    host_display: str = _INITIAL_HOST_DISPLAY
    auto_start_virtual_display: bool = True
    auto_open_viewer: bool = True
    virtual_chrome_user_data_dir: Path = Path.home() / ".config" / "google-chrome-agent"
    virtual_chrome_gpu_flags: str = (
        "--ozone-platform=x11 --use-gl=angle --use-angle=vulkan "
        "--enable-features=Vulkan,DefaultANGLEVulkan,VulkanFromANGLE "
        "--ignore-gpu-blocklist --enable-gpu-rasterization"
    )
    display_lock_timeout_sec: float = 120.0
    lock_dir: Path | None = None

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
    _load_dotenv_if_present(dotenv_path or (PROJECT_ROOT / ".env"))

    raw_log_dir = os.environ.get("HCU_LOG_DIR", "").strip()
    log_dir = Path(raw_log_dir).expanduser().resolve() if raw_log_dir else (PROJECT_ROOT / "logs")

    default_display = os.environ.get("HCU_DISPLAY", "").strip()
    host_display = os.environ.get("HCU_HOST_DISPLAY", "").strip() or _INITIAL_HOST_DISPLAY
    if default_display:
        os.environ["DISPLAY"] = default_display

    raw_chrome_dir = os.environ.get("HCU_CHROME_USER_DATA_DIR", "").strip()
    chrome_user_data_dir = (
        Path(raw_chrome_dir).expanduser().resolve()
        if raw_chrome_dir
        else (Path.home() / ".config" / "google-chrome-agent")
    )
    default_gpu_flags = (
        "--ozone-platform=x11 --use-gl=angle --use-angle=vulkan "
        "--enable-features=Vulkan,DefaultANGLEVulkan,VulkanFromANGLE "
        "--ignore-gpu-blocklist --enable-gpu-rasterization"
    )
    chrome_gpu_flags = os.environ.get("HCU_CHROME_GPU_FLAGS", default_gpu_flags).strip()

    raw_lock_dir = os.environ.get("HCU_LOCK_DIR", "").strip()
    lock_dir = Path(raw_lock_dir).expanduser().resolve() if raw_lock_dir else None

    return Settings(
        project_root=PROJECT_ROOT,
        log_dir=log_dir,
        log_level=os.environ.get("HCU_LOG_LEVEL", "INFO").strip().upper() or "INFO",
        server_log_max_bytes=_env_int("HCU_SERVER_LOG_MAX_MB", 5) * 1024 * 1024,
        action_log_max_bytes=_env_int("HCU_ACTION_LOG_MAX_MB", 10) * 1024 * 1024,
        log_backup_count=_env_int("HCU_LOG_BACKUP_COUNT", 5),
        redact_text=_env_bool("HCU_REDACT_TEXT", False),
        save_error_screenshots=_env_bool("HCU_SAVE_ERROR_SCREENSHOTS", True),
        max_error_screenshots=_env_int("HCU_MAX_ERROR_SCREENSHOTS", 30),
        default_speed_factor=_env_float("HCU_DEFAULT_SPEED_FACTOR", 2.6, minimum=0.3),
        default_jitter=_env_float("HCU_DEFAULT_JITTER", 0.3, minimum=0.0),
        typesafe_base_url=os.environ.get("TYPESAFE_BASE_URL", "https://api.typesafe.ai")
        .strip()
        .rstrip("/"),
        typesafe_model=os.environ.get("TYPESAFE_MODEL", "jev-1.14.0").strip() or "jev-1.14.0",
        jev_min_visible_prob=_env_float("HCU_JEV_MIN_VISIBLE_PROB", 0.55, minimum=0.05),
        jev_min_box_confidence=_env_float("HCU_JEV_MIN_BOX_CONFIDENCE", 0.60, minimum=0.05),
        jev_refine_below_confidence=_env_float(
            "HCU_JEV_REFINE_BELOW_CONFIDENCE", 0.78, minimum=0.0
        ),
        jev_safety_halt_prob=_env_float("HCU_JEV_SAFETY_HALT_PROB", 0.72, minimum=0.2),
        jev_timeout_sec=_env_float("HCU_JEV_TIMEOUT_SEC", 15.0, minimum=2.0),
        default_display=default_display,
        host_display=host_display,
        auto_start_virtual_display=_env_bool("HCU_AUTO_START_VIRTUAL_DISPLAY", True),
        auto_open_viewer=_env_bool("HCU_AUTO_OPEN_VIEWER", True),
        virtual_chrome_user_data_dir=chrome_user_data_dir,
        virtual_chrome_gpu_flags=chrome_gpu_flags,
        display_lock_timeout_sec=_env_float("HCU_DISPLAY_LOCK_TIMEOUT_SEC", 120.0, minimum=1.0),
        lock_dir=lock_dir,
    )


SETTINGS = load_settings()
