"""Runtime paths, portable directory discovery, and application defaults."""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path


APP_NAME = "Arknights TTS Reader 2.1"
APP_VERSION = "2.1.0"


def project_root() -> Path:
    """Resolve the portable application root directory (beside EXE when frozen)."""
    override = os.environ.get("ARK_DATA_ROOT_BASE")
    if override:
        return Path(override).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundle_root() -> Path:
    """Resolve read-only bundled resource root (_internal/ in PyInstaller 6 onedir)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent.parent


def data_dir(base: Path | None = None) -> Path:
    root = (base or project_root()) / "data"
    root.mkdir(parents=True, exist_ok=True)
    return root


def db_path(base: Path | None = None) -> Path:
    path = data_dir(base) / "db" / "app.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def cas_dir(base: Path | None = None) -> Path:
    path = data_dir(base) / "cas"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir(base: Path | None = None) -> Path:
    path = data_dir(base) / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def theater_assets_dir(base: Path | None = None) -> Path:
    path = data_dir(base) / "theater_assets"
    path.mkdir(parents=True, exist_ok=True)
    return path


def custom_ui_dir(base: Path | None = None) -> Path:
    path = data_dir(base) / "custom_ui"
    path.mkdir(parents=True, exist_ok=True)
    return path


def exports_dir(base: Path | None = None) -> Path:
    path = data_dir(base) / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def frontend_dist_dir(base: Path | None = None) -> Path:
    if base is not None:
        return base / "frontend" / "dist"
    bundled = bundle_root() / "frontend" / "dist"
    if bundled.is_dir():
        return bundled
    return project_root() / "frontend" / "dist"


def assets_dir() -> Path:
    bundled = bundle_root() / "assets"
    if bundled.is_dir():
        return bundled
    return project_root() / "assets"


def sidecar_script_path() -> Path:
    bundled = bundle_root() / "sidecar" / "qwen_tts_server.py"
    if bundled.is_file():
        return bundled
    return project_root() / "sidecar" / "qwen_tts_server.py"


def generate_session_token() -> str:
    env_token = os.environ.get("ARK_SESSION_TOKEN", "").strip()
    if env_token:
        return env_token
    return secrets.token_urlsafe(24)


DEFAULT_SETTINGS: dict[str, object] = {
    "doctor_nickname": "博士",
    "theme": "dark",
    "default_engine_id": "edge-tts",
    "default_gpu_backend": "auto",
    "vram_idle_unload_minutes": 10,
    "prompt_disk_cache_enabled": True,
    "prompt_disk_cache_max_mb": 200,
    "qwen_batch_enabled": True,
    "qwen_batch_size": 4,
    "playback_rate": 1.0,
    "playback_volume": 1.0,
    "theater_bgm_volume": 0.80,
    "theater_sfx_volume": 0.75,
    "theater_auto_play": False,
    "theater_auto_delay_ms": 600,
    "theater_auto_no_voice_base_ms": 2200,
    "theater_bgm_ducking": True,
    "theater_fast_forward_rate": 2.0,
    "theater_typewriter": True,
    "custom_sidebar_image": "",
    "sidebar_image_fit": "contain",
    "sidebar_image_height": 260,
    "sidebar_image_opacity": 1.0,
    "sidebar_image_caption": "",
}
