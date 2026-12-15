"""Tests for audio WAV encoding and multimodal voice + screenshot routing."""

import io
import wave

import numpy as np
import pytest
from PIL import Image

from skyfall import router
from skyfall.app import run_visual_turn
from skyfall.audio import pcm_to_wav_bytes
from skyfall.capture import CapturedFrame
from skyfall.config import SkyfallConfig


def _sample_frame() -> CapturedFrame:
    img = Image.new("RGB", (640, 360), color=(10, 40, 80))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return CapturedFrame(
        png_bytes=buf.getvalue(),
        original_width=640,
        original_height=360,
        active_window="Terminal",
        process_name="WindowsTerminal.exe",
        capture_origin=(0, 0),
    )


def test_pcm_to_wav_bytes_encodes_valid_16khz_mono_wav() -> None:
    samples = np.zeros((1600, 1), dtype="int16")
    wav_bytes = pcm_to_wav_bytes(samples, sample_rate=16000)
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000
        assert wf.getnframes() == 1600


def test_voice_with_stt_url_transcribes_and_routes_to_ollama(monkeypatch) -> None:
    cfg = SkyfallConfig(
        routing_mode="auto",
        stt_url="http://192.168.0.62:8000/transcribe",
        gemini_api_key="fake-key",
    )
    called: list[tuple[str, str]] = []

    monkeypatch.setattr(router, "transcribe_via_server", lambda wav, url: "Anota esse erro")

    def fake_ollama(frame, prompt, config):
        called.append(("ollama", prompt))
        return router.SkyfallDecision(
            answer="Anotado!",
            should_save_note=False,
            provider="ollama",
            model="qwen3-vl:2b",
        )

    monkeypatch.setattr(router, "call_ollama_vlm", fake_ollama)

    res = run_visual_turn("", cfg, audio_wav=b"RIFF....", frame=_sample_frame())
    assert called == [("ollama", "Anota esse erro")]
    assert res.decision.provider == "ollama"
    assert res.decision.transcribed_prompt == "Anota esse erro"


def test_voice_without_stt_url_uses_gemini_multimodal_directly(monkeypatch) -> None:
    cfg = SkyfallConfig(routing_mode="auto", stt_url="", gemini_api_key="fake-key")
    seen_audio: list[bytes | None] = []

    def fake_gemini(frame, prompt, config, audio_wav=None):
        seen_audio.append(audio_wav)
        return router.SkyfallDecision(
            answer="Entendi seu áudio e a tela.",
            provider="gemini",
            model="gemini-2.5-flash",
        )

    monkeypatch.setattr(router, "call_gemini_vlm", fake_gemini)

    res = run_visual_turn("", cfg, audio_wav=b"WAV_BYTES", frame=_sample_frame())
    assert seen_audio == [b"WAV_BYTES"]
    assert res.decision.provider == "gemini"


def test_voice_local_only_without_stt_raises_clear_error() -> None:
    cfg = SkyfallConfig(routing_mode="local", stt_url="", gemini_api_key="")
    with pytest.raises(RuntimeError, match="SKYFALL_STT_URL"):
        router.route_visual_query(_sample_frame(), "", cfg, audio_wav=b"WAV_BYTES")
