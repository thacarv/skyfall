"""Configuration loader for Skyfall."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

RoutingMode = Literal["auto", "local", "cloud"]
ActionMode = Literal["off", "confirm", "live"]
CaptureTarget = Literal["screen", "window"]


def _parse_dotenv(dotenv_path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from a .env file without external deps."""
    if not dotenv_path.is_file():
        return {}
    parsed: dict[str, str] = {}
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            parsed[key] = value
    return parsed


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "sim"}


def _parse_csv(value: str | None, default: list[str]) -> list[str]:
    if value is None:
        return default
    return [item.strip() for item in value.split(",") if item.strip()]


class SkyfallConfig(BaseModel):
    """Runtime settings for the Skyfall client and hybrid router."""

    routing_mode: RoutingMode = "auto"
    ollama_url: str = "http://192.168.0.62:11434"
    ollama_model: str = "qwen3-vl:2b"
    ollama_keep_alive: str | int = 0
    ollama_timeout_s: float = 45.0

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_timeout_s: float = 45.0

    notes_dir: Path = Path("./notes")
    assets_dir: Path | None = None

    server_ws_url: str = ""
    server_token: str = ""
    stt_url: str = ""

    action_mode: ActionMode = "confirm"
    allow_ui_actions: bool = False
    allowed_open_paths: list[Path] = Field(default_factory=lambda: [Path("./notes")])

    capture_target: CaptureTarget = "screen"
    local_max_image_px: int = 1280
    cloud_max_image_px: int = 1920
    image_quality: int = 85

    hotkey: str = "<ctrl>+<alt>+s"
    voice_hotkey: str = "<ctrl>+<alt>+v"
    privacy_blocklist: list[str] = Field(
        default_factory=lambda: [
            "1password",
            "bitwarden",
            "keepass",
            "inprivate",
            "incognito",
            "nubank",
            "itau",
            "bradesco",
            "santander",
        ]
    )

    @classmethod
    def load(cls, env_file: Path | None = None) -> "SkyfallConfig":
        """Load configuration from `.env` (if present) overridden by process env vars."""
        dotenv_path = env_file or Path(".env")
        file_env = _parse_dotenv(dotenv_path)

        def get(name: str, default: str | None = None) -> str | None:
            return os.environ.get(name, file_env.get(name, default))

        keep_alive_raw = get("SKYFALL_OLLAMA_KEEP_ALIVE", "0") or "0"
        keep_alive: str | int = (
            int(keep_alive_raw) if keep_alive_raw.lstrip("-").isdigit() else keep_alive_raw
        )

        notes_dir = Path(get("SKYFALL_NOTES_DIR", "./notes") or "./notes")
        assets_dir_raw = get("SKYFALL_ASSETS_DIR", "") or ""
        assets_dir = Path(assets_dir_raw) if assets_dir_raw else None
        allowed_paths_raw = _parse_csv(get("SKYFALL_ALLOWED_OPEN_PATHS"), [str(notes_dir)])

        return cls(
            routing_mode=(get("SKYFALL_ROUTING_MODE", "auto") or "auto"),  # type: ignore[arg-type]
            ollama_url=(get("SKYFALL_OLLAMA_URL", "http://192.168.0.62:11434") or "").rstrip("/"),
            ollama_model=get("SKYFALL_OLLAMA_MODEL", "qwen3-vl:2b") or "qwen3-vl:2b",
            ollama_keep_alive=keep_alive,
            ollama_timeout_s=float(get("SKYFALL_OLLAMA_TIMEOUT_S", "45") or "45"),
            gemini_api_key=get("SKYFALL_GEMINI_API_KEY", "") or "",
            gemini_model=get("SKYFALL_GEMINI_MODEL", "gemini-2.5-flash") or "gemini-2.5-flash",
            gemini_timeout_s=float(get("SKYFALL_GEMINI_TIMEOUT_S", "45") or "45"),
            notes_dir=notes_dir,
            assets_dir=assets_dir,
            server_ws_url=get("SKYFALL_SERVER_WS_URL", "") or "",
            server_token=get("SKYFALL_SERVER_TOKEN", "") or "",
            stt_url=get("SKYFALL_STT_URL", "") or "",
            action_mode=(get("SKYFALL_ACTION_MODE", "confirm") or "confirm"),  # type: ignore[arg-type]
            allow_ui_actions=_parse_bool(get("SKYFALL_ALLOW_UI_ACTIONS"), False),
            allowed_open_paths=[Path(p) for p in allowed_paths_raw],
            capture_target=(get("SKYFALL_CAPTURE_TARGET", "screen") or "screen"),  # type: ignore[arg-type]
            local_max_image_px=int(get("SKYFALL_LOCAL_MAX_IMAGE_PX", "1280") or "1280"),
            cloud_max_image_px=int(get("SKYFALL_CLOUD_MAX_IMAGE_PX", "1920") or "1920"),
            image_quality=int(get("SKYFALL_IMAGE_QUALITY", "85") or "85"),
            hotkey=get("SKYFALL_HOTKEY", "<ctrl>+<alt>+s") or "<ctrl>+<alt>+s",
            voice_hotkey=get("SKYFALL_VOICE_HOTKEY", "<ctrl>+<alt>+v") or "<ctrl>+<alt>+v",
            privacy_blocklist=_parse_csv(
                get("SKYFALL_PRIVACY_BLOCKLIST"),
                [
                    "1password",
                    "bitwarden",
                    "keepass",
                    "inprivate",
                    "incognito",
                    "nubank",
                    "itau",
                    "bradesco",
                    "santander",
                ],
            ),
        )
