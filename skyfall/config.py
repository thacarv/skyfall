"""Configuration loader for Skyfall."""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

_DOTENV_LOCK = threading.Lock()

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
    ollama_think: bool = False
    ollama_temperature: float = Field(default=0.65, ge=0.0, le=2.0)
    ollama_num_ctx: int = Field(default=6144, ge=0)

    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    gemini_timeout_s: float = 45.0

    notes_dir: Path = Path("./notes")
    assets_dir: Path | None = None
    auto_save_history: bool = False
    history_dir: Path | None = None
    history_retention_days: int = Field(default=30, ge=0)

    @property
    def resolved_history_dir(self) -> Path:
        return self.history_dir or (self.notes_dir.parent / "screen-history")

    server_ws_url: str = ""
    server_token: str = ""
    stt_url: str = ""
    ui_ws_port: int = Field(default=8766, ge=1, le=65535)
    ui_executable: str = ""
    home_hub_url: str = ""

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

    @staticmethod
    def resolve_dotenv_path(env_file: Path | None = None) -> Path:
        if env_file is not None:
            return env_file
        cwd_env = Path(".env")
        repo_env = Path(__file__).resolve().parent.parent / ".env"
        return cwd_env if cwd_env.is_file() else repo_env

    @classmethod
    def update_dotenv_keys(
        cls,
        updates: dict[str, str],
        env_file: Path | None = None,
    ) -> Path:
        """Atomically update or append KEY=VALUE pairs in the resolved `.env`."""
        for key, value in updates.items():
            if any(ch in key for ch in ("\r", "\n", "=")) or not key.strip():
                raise ValueError(f"Invalid .env key: {key!r}")
            if any(ch in value for ch in ("\r", "\n")):
                raise ValueError(f"Invalid newline in .env value for {key!r}")

        dotenv_path = cls.resolve_dotenv_path(env_file)
        with _DOTENV_LOCK:
            existing_lines = (
                dotenv_path.read_text(encoding="utf-8").splitlines()
                if dotenv_path.is_file()
                else []
            )
            seen: set[str] = set()
            out_lines: list[str] = []
            for raw_line in existing_lines:
                stripped = raw_line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    key = stripped.split("=", 1)[0].strip()
                    if key in updates:
                        if key not in seen:
                            out_lines.append(f"{key}={updates[key]}")
                            seen.add(key)
                        continue
                out_lines.append(raw_line)
            for key, value in updates.items():
                if key not in seen:
                    out_lines.append(f"{key}={value}")
            dotenv_path.parent.mkdir(parents=True, exist_ok=True)
            payload = "\n".join(out_lines) + "\n"
            fd, tmp_name = tempfile.mkstemp(
                prefix=".skyfall_env_", suffix=".tmp", dir=str(dotenv_path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
                os.replace(tmp_name, dotenv_path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        return dotenv_path

    @classmethod
    def load(cls, env_file: Path | None = None) -> "SkyfallConfig":
        """Load configuration from `.env` (if present) overridden by process env vars."""
        dotenv_path = cls.resolve_dotenv_path(env_file)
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
        history_dir_raw = get("SKYFALL_HISTORY_DIR", "") or ""
        history_dir = Path(history_dir_raw) if history_dir_raw else None
        allowed_paths_raw = _parse_csv(get("SKYFALL_ALLOWED_OPEN_PATHS"), [str(notes_dir)])

        return cls(
            routing_mode=(get("SKYFALL_ROUTING_MODE", "auto") or "auto"),  # type: ignore[arg-type]
            ollama_url=(get("SKYFALL_OLLAMA_URL", "http://192.168.0.62:11434") or "").rstrip("/"),
            ollama_model=get("SKYFALL_OLLAMA_MODEL", "qwen3-vl:2b") or "qwen3-vl:2b",
            ollama_keep_alive=keep_alive,
            ollama_timeout_s=float(get("SKYFALL_OLLAMA_TIMEOUT_S", "45") or "45"),
            ollama_think=_parse_bool(get("SKYFALL_OLLAMA_THINK"), False),
            ollama_temperature=float(get("SKYFALL_OLLAMA_TEMPERATURE", "0.65") or "0.65"),
            ollama_num_ctx=int(get("SKYFALL_OLLAMA_NUM_CTX", "6144") or "6144"),
            gemini_api_key=get("SKYFALL_GEMINI_API_KEY", "") or "",
            gemini_model=get("SKYFALL_GEMINI_MODEL", "gemini-4-hydrogen") or "gemini-4-hydrogen",
            gemini_timeout_s=float(get("SKYFALL_GEMINI_TIMEOUT_S", "45") or "45"),
            notes_dir=notes_dir,
            assets_dir=assets_dir,
            auto_save_history=_parse_bool(get("SKYFALL_AUTO_SAVE_HISTORY"), False),
            history_dir=history_dir,
            history_retention_days=int(get("SKYFALL_HISTORY_RETENTION_DAYS", "30") or "30"),
            server_ws_url=get("SKYFALL_SERVER_WS_URL", "") or "",
            server_token=get("SKYFALL_SERVER_TOKEN", "") or "",
            stt_url=get("SKYFALL_STT_URL", "") or "",
            ui_ws_port=int(get("SKYFALL_UI_WS_PORT", "8766") or "8766"),
            ui_executable=get("SKYFALL_UI_EXECUTABLE", "") or "",
            home_hub_url=(get("SKYFALL_HOME_HUB_URL", "") or "").rstrip("/"),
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
