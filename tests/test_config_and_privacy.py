"""Tests for configuration loading and privacy blocklist."""

from pathlib import Path

from skyfall.config import SkyfallConfig
from skyfall.privacy import check_window_privacy


def test_config_loads_dotenv_and_env_override(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "SKYFALL_ROUTING_MODE=local",
                "SKYFALL_OLLAMA_URL=http://192.168.0.62:11434/",
                "SKYFALL_OLLAMA_MODEL=qwen3-vl:2b",
                "SKYFALL_OLLAMA_KEEP_ALIVE=0",
                "SKYFALL_ALLOW_UI_ACTIONS=true",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SKYFALL_GEMINI_MODEL", "gemini-2.5-pro")

    cfg = SkyfallConfig.load(env_file)
    assert cfg.routing_mode == "local"
    assert cfg.ollama_url == "http://192.168.0.62:11434"
    assert cfg.ollama_model == "qwen3-vl:2b"
    assert cfg.ollama_keep_alive == 0
    assert cfg.allow_ui_actions is True
    assert cfg.gemini_model == "gemini-2.5-pro"


def test_config_falls_back_to_repo_dotenv_outside_cwd(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SKYFALL_OLLAMA_URL", raising=False)
    cfg = SkyfallConfig.load()
    # Should load cleanly without crashing even when CWD has no .env
    assert cfg.ui_ws_port >= 1


def test_privacy_blocks_matching_window_or_process() -> None:
    rules = ["1password", "bitwarden", "nubank"]

    blocked = check_window_privacy("Vault - Bitwarden", "chrome.exe", rules)
    assert blocked.allowed is False
    assert blocked.matched_rule == "bitwarden"

    blocked_proc = check_window_privacy("Login", "1Password.exe", rules)
    assert blocked_proc.allowed is False
    assert blocked_proc.matched_rule == "1password"

    allowed = check_window_privacy("README.md - Visual Studio Code", "Code.exe", rules)
    assert allowed.allowed is True
    assert allowed.matched_rule is None


def test_update_dotenv_keys_preserves_comments_and_persists_reload(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Comentário principal\n"
        "SKYFALL_ROUTING_MODE=local\n"
        "SKYFALL_OLLAMA_TEMPERATURE=0.65\n"
        "SKYFALL_ROUTING_MODE=cloud\n",
        encoding="utf-8",
    )

    SkyfallConfig.update_dotenv_keys(
        {
            "SKYFALL_ROUTING_MODE": "auto",
            "SKYFALL_CAPTURE_TARGET": "screen",
            "SKYFALL_OLLAMA_TEMPERATURE": "1",
        },
        env_file=env_file,
    )

    text = env_file.read_text(encoding="utf-8")
    assert "# Comentário principal" in text
    assert text.count("SKYFALL_ROUTING_MODE=") == 1

    reloaded = SkyfallConfig.load(env_file)
    assert reloaded.routing_mode == "auto"
    assert reloaded.capture_target == "screen"
    assert reloaded.ollama_temperature == 1.0


def test_update_dotenv_keys_rejects_newlines(tmp_path: Path) -> None:
    import pytest

    with pytest.raises(ValueError):
        SkyfallConfig.update_dotenv_keys(
            {"SKYFALL_ROUTING_MODE": "auto\nFAKE=1"},
            env_file=tmp_path / ".env",
        )
