"""Tests for hybrid Ollama <-> Gemini routing and fallback logic."""

import io
import json

from PIL import Image

from skyfall import router
from skyfall.capture import CapturedFrame
from skyfall.config import SkyfallConfig


def _sample_frame() -> CapturedFrame:
    img = Image.new("RGB", (640, 360), color=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return CapturedFrame(
        png_bytes=buf.getvalue(),
        original_width=640,
        original_height=360,
        active_window="Browser",
        process_name="chrome.exe",
        capture_origin=(0, 0),
    )


def test_auto_routes_local_first_when_no_cloud_hint(monkeypatch) -> None:
    cfg = SkyfallConfig(routing_mode="auto", gemini_api_key="fake-key")
    called: list[str] = []

    def fake_ollama(frame, prompt, config):
        called.append("ollama")
        assert config.ollama_keep_alive == 0
        return router.SkyfallDecision(answer="Resumo local", provider="ollama", model="qwen3-vl:2b")

    def fake_gemini(frame, prompt, config):
        called.append("gemini")
        return router.SkyfallDecision(answer="Resumo cloud", provider="gemini", model="gemini-2.5-flash")

    monkeypatch.setattr(router, "call_ollama_vlm", fake_ollama)
    monkeypatch.setattr(router, "call_gemini_vlm", fake_gemini)

    res = router.route_visual_query(_sample_frame(), "Resume esse artigo", cfg)
    assert called == ["ollama"]
    assert res.provider == "ollama"
    assert res.escalated_from_local is False


def test_auto_escalates_to_gemini_on_perspective_hint(monkeypatch) -> None:
    cfg = SkyfallConfig(routing_mode="auto", gemini_api_key="fake-key")
    called: list[str] = []

    def fake_ollama(frame, prompt, config):
        called.append("ollama")
        return router.SkyfallDecision(answer="local", provider="ollama", model="qwen3-vl:2b")

    def fake_gemini(frame, prompt, config):
        called.append("gemini")
        return router.SkyfallDecision(answer="Perspectiva ok", provider="gemini", model="gemini-2.5-flash")

    monkeypatch.setattr(router, "call_ollama_vlm", fake_ollama)
    monkeypatch.setattr(router, "call_gemini_vlm", fake_gemini)

    res = router.route_visual_query(_sample_frame(), "Checa a perspectiva desse desenho", cfg)
    assert called == ["gemini"]
    assert res.provider == "gemini"


def test_auto_falls_back_to_gemini_if_local_errors(monkeypatch) -> None:
    cfg = SkyfallConfig(routing_mode="auto", gemini_api_key="fake-key")

    def failing_ollama(frame, prompt, config):
        raise ConnectionError("Ollama offline")

    def fake_gemini(frame, prompt, config):
        return router.SkyfallDecision(answer="Fallback cloud", provider="gemini", model="gemini-2.5-flash")

    monkeypatch.setattr(router, "call_ollama_vlm", failing_ollama)
    monkeypatch.setattr(router, "call_gemini_vlm", fake_gemini)

    res = router.route_visual_query(_sample_frame(), "O que diz o erro?", cfg)
    assert res.provider == "gemini"
    assert res.escalated_from_local is True


def test_parse_decision_tolerates_markdown_fences() -> None:
    raw = """Aqui está:
```json
{
  "answer": "Salvei a nota",
  "should_save_note": true,
  "note": {"title": "Teste", "summary": "Conteúdo", "tags": ["t1"], "action_items": []}
}
```"""
    parsed = router._parse_decision(raw, "ollama", "qwen3-vl:2b", 1280, 720)
    assert parsed.answer == "Salvei a nota"
    assert parsed.should_save_note is True
    assert parsed.note is not None
    assert parsed.note.title == "Teste"
    assert json.loads('{"ok": true}')["ok"] is True
