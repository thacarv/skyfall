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


def test_parse_decision_strips_think_tags() -> None:
    raw = '<think>analisando janela...</think>\n{"answer": "Aberto .env", "actions": []}'
    parsed = router._parse_decision(raw, "ollama", "qwen3-vl:4b", 1280, 720)
    assert parsed.answer == "Aberto .env"
    assert parsed.actions == []

    unclosed = "Resposta limpa\n<think>raciocinio truncado sem fechar"
    parsed2 = router._parse_decision(unclosed, "ollama", "qwen3-vl:4b", 1280, 720)
    assert parsed2.answer == "Resposta limpa"

    orphan_close = "raciocinio sem tag inicial</think>\nResposta final limpa"
    parsed3 = router._parse_decision(orphan_close, "ollama", "qwen3-vl:4b", 1280, 720)
    assert parsed3.answer == "Resposta final limpa"

    prose_with_json = 'Explicação em Markdown:\n```json\n{"answer": "interno"}\n```\nMais texto.'
    parsed4 = router._parse_decision(prose_with_json, "ollama", "qwen3-vl:4b", 1280, 720)
    assert "Explicação em Markdown:" in parsed4.answer

    truncated_meta = 'Resposta boa.\n<skyfall_meta>{"should_save_note": true'
    parsed5 = router._parse_decision(truncated_meta, "ollama", "qwen3-vl:4b", 1280, 720)
    assert parsed5.answer == "Resposta boa."


def test_stream_sanitizer_holds_partial_tags_and_resumes_after_think() -> None:
    san = router._StreamSanitizer()
    pieces = [
        "<thi",
        "nk>raciocinio",
        "</thi",
        "nk>Olá ",
        "<sky",
        "fall_meta>{\"actions\": []}</skyfall_meta>",
    ]
    out = "".join(san.feed(p) for p in pieces) + san.flush()
    assert out == "Olá "


def test_parse_decision_markdown_with_skyfall_meta_xml() -> None:
    raw = (
        "## Erro encontrado\n\nFaltou instalar `httpx`.\n\n"
        '<skyfall_meta>{"should_save_note": true, "note": {"title": "Erro httpx", '
        '"summary": "Instalar httpx", "tags": ["python"], "action_items": []}, '
        '"actions": [{"type": "copy_to_clipboard", "params": {"text": "pip install httpx"}, '
        '"reason": "copiar comando"}]}</skyfall_meta>'
    )
    parsed = router._parse_decision(raw, "ollama", "qwen3-vl:4b", 1280, 720)
    assert "## Erro encontrado" in parsed.answer
    assert "<skyfall_meta>" not in parsed.answer
    assert parsed.should_save_note is True
    assert parsed.note is not None and parsed.note.title == "Erro httpx"
    assert len(parsed.actions) == 1 and parsed.actions[0].type == "copy_to_clipboard"


def test_call_ollama_vlm_streaming_with_think_true(monkeypatch) -> None:
    sent_bodies: list[dict] = []
    chunks: list[str] = []
    thinking_flags: list[bool] = []

    class FakeStreamResp:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self) -> None:
            return None

        def iter_lines(self):
            yield json.dumps({"message": {"thinking": "Analisando..."}, "done": False})
            yield json.dumps({"message": {"content": "Olá "}, "done": False})
            yield json.dumps({"message": {"content": "**mundo**!"}, "done": True})

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            del timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method: str, url: str, json: dict):
            del method, url
            sent_bodies.append(dict(json))
            return FakeStreamResp()

    monkeypatch.setattr(router.httpx, "Client", FakeClient)
    cfg = SkyfallConfig(ollama_model="qwen3-vl:4b", ollama_think=True)
    res = router.call_ollama_vlm(
        _sample_frame(),
        "Teste",
        cfg,
        on_thinking=lambda active: thinking_flags.append(active),
        on_chunk=lambda delta: chunks.append(delta),
    )
    assert sent_bodies[0]["think"] is True
    assert "format" not in sent_bodies[0]
    assert thinking_flags == [True, False]
    assert "".join(chunks) == "Olá **mundo**!"
    assert res.answer == "Olá **mundo**!"


def test_call_ollama_vlm_handles_think_and_message_thinking_fallback(monkeypatch) -> None:
    sent_bodies: list[dict] = []

    class FakeResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self) -> dict:
            return self._payload

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            del timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url: str, json: dict):
            del url
            sent_bodies.append(dict(json))
            return FakeResp(
                200,
                {
                    "message": {
                        "content": "",
                        "thinking": '{"answer": "Vejo o VS Code", "actions": []}',
                    }
                },
            )

    monkeypatch.setattr(router.httpx, "Client", FakeClient)
    cfg = SkyfallConfig(ollama_model="qwen3-vl:4b")
    res = router.call_ollama_vlm(_sample_frame(), "O que está na tela?", cfg)
    assert sent_bodies[0]["think"] is False
    assert res.answer == "Vejo o VS Code"


def test_call_ollama_vlm_retries_without_think_on_400(monkeypatch) -> None:
    sent_bodies: list[dict] = []

    class FakeResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self) -> dict:
            return self._payload

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            del timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url: str, json: dict):
            del url
            sent_bodies.append(dict(json))
            if "think" in json:
                return FakeResp(400, {"error": "does not support thinking"})
            return FakeResp(200, {"message": {"content": '{"answer": "Ok", "actions": []}'}})

    monkeypatch.setattr(router.httpx, "Client", FakeClient)
    cfg = SkyfallConfig(ollama_model="qwen3-custom-nothink")
    res = router.call_ollama_vlm(_sample_frame(), "Teste", cfg)
    assert "think" in sent_bodies[0]
    assert "think" not in sent_bodies[1]
    assert res.answer == "Ok"


def test_call_gemini_vlm_places_image_before_text_and_preserves_multiturn_prefix(monkeypatch) -> None:
    sent_bodies: list[dict] = []

    class FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "candidates": [
                    {"content": {"parts": [{"text": '{"answer": "Item 2 explicado"}'}]}}
                ]
            }

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            del timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url: str, params: dict, json: dict):
            del url, params
            sent_bodies.append(dict(json))
            return FakeResp()

    monkeypatch.setattr(router.httpx, "Client", FakeClient)
    cfg = SkyfallConfig(gemini_api_key="fake-key")
    res = router.call_gemini_vlm(
        _sample_frame(),
        "Explique o item 2",
        cfg,
        conversation_history=[
            {"role": "user", "content": "Resuma a tela"},
            {"role": "assistant", "content": "Item 1 e Item 2."},
        ],
    )
    assert res.answer == "Item 2 explicado"
    contents = sent_bodies[0]["contents"]
    assert len(contents) == 3
    assert "inline_data" in contents[0]["parts"][0]
    assert "text" in contents[0]["parts"][1]
    assert contents[1]["role"] == "model"
    assert contents[2]["parts"][0]["text"] == "Explique o item 2"


def test_normalize_history_drops_leading_assistant_and_handles_empty() -> None:
    odd_slice = [
        {"role": "assistant", "content": "resposta solta"},
        {"role": "user", "content": "pergunta 1"},
        {"role": "assistant", "content": "resposta 1"},
    ]
    normalized = router._normalize_history(odd_slice)
    assert normalized[0]["role"] == "user"
    assert len(normalized) == 2

    only_assistant = [{"role": "assistant", "content": "sem user"}]
    assert router._normalize_history(only_assistant) == []

    # Verify single-turn image fallback still attaches image even when history has no user turns
    msgs = router._build_ollama_messages(
        _sample_frame(),
        "Qual erro?",
        "BASE64IMG",
        "SYS",
        conversation_history=only_assistant,
    )
    assert msgs[1]["images"] == ["BASE64IMG"]
    assert "Janela ativa:" in msgs[1]["content"]


def test_call_ollama_vlm_streams_thinking_chunks_and_retries_empty_content(monkeypatch) -> None:
    sent_bodies: list[dict] = []
    t_chunks: list[str] = []
    call_count = {"n": 0}

    class FakeStreamResp:
        status_code = 200

        def __init__(self, idx: int) -> None:
            self.idx = idx

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self) -> None:
            return None

        def iter_lines(self):
            if self.idx == 1:
                yield json.dumps({"message": {"thinking": "Analisando..."}, "done": False})
                yield json.dumps({"message": {"content": ""}, "done": True})
            else:
                yield json.dumps({"message": {"content": "Resposta recuperada!"}, "done": True})

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            del timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method: str, url: str, json: dict):
            del method, url
            call_count["n"] += 1
            sent_bodies.append(dict(json))
            return FakeStreamResp(call_count["n"])

    monkeypatch.setattr(router.httpx, "Client", FakeClient)
    cfg = SkyfallConfig(ollama_model="qwen3-vl:4b", ollama_temperature=1.0)
    res = router.call_ollama_vlm(
        _sample_frame(),
        "O que vê?",
        cfg,
        on_thinking_chunk=t_chunks.append,
    )
    assert len(sent_bodies) == 2
    assert sent_bodies[0]["options"]["temperature"] == 1.0
    assert sent_bodies[0]["options"]["num_ctx"] == 6144
    assert sent_bodies[1]["options"]["temperature"] == 0.7
    assert sent_bodies[1]["think"] is False
    assert "".join(t_chunks) == "Analisando..."
    assert res.answer == "Resposta recuperada!"
    assert res.thinking_text == "Analisando..."


def test_call_ollama_vlm_extracts_inline_think_and_avoids_no_think_for_deepseek(monkeypatch) -> None:
    sent_bodies: list[dict] = []
    t_chunks: list[str] = []
    c_chunks: list[str] = []

    class FakeStreamResp:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self) -> None:
            return None

        def iter_lines(self):
            yield json.dumps({"message": {"content": "<thi"}, "done": False})
            yield json.dumps({"message": {"content": "nk>Raciocínio interno</thi"}, "done": False})
            yield json.dumps({"message": {"content": "nk>Resposta final"}, "done": True})

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            del timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method: str, url: str, json: dict):
            del method, url
            sent_bodies.append(dict(json))
            return FakeStreamResp()

    monkeypatch.setattr(router.httpx, "Client", FakeClient)
    cfg = SkyfallConfig(ollama_model="deepseek-r1:14b", ollama_think=False)
    res = router.call_ollama_vlm(
        _sample_frame(),
        "Teste",
        cfg,
        on_thinking_chunk=t_chunks.append,
        on_chunk=c_chunks.append,
    )
    assert not sent_bodies[0]["messages"][0]["content"].startswith("/no_think")
    assert "".join(t_chunks) == "Raciocínio interno"
    assert "".join(c_chunks) == "Resposta final"
    assert res.answer == "Resposta final"
    assert res.thinking_text == "Raciocínio interno"


def test_system_prompts_enforce_nuanced_persona_without_meta_leaks() -> None:
    for prompt_text in (router._OLLAMA_MARKDOWN_PROMPT, router._SYSTEM_PROMPT):
        assert "Évita" in prompt_text
        assert "Projeto Skyfall" in prompt_text
        assert "secretária pessoal" not in prompt_text
        assert "como uma IA" in prompt_text
        assert "trade-offs" in prompt_text
        assert "Janela ativa" in prompt_text
    assert "<skyfall_meta>" in router._OLLAMA_MARKDOWN_PROMPT
    assert "regras internas" in router._OLLAMA_MARKDOWN_PROMPT


def test_auto_escalates_architecture_and_tradeoff_queries_to_gemini(monkeypatch) -> None:
    cfg = SkyfallConfig(routing_mode="auto", gemini_api_key="fake-key")
    assert cfg.gemini_model == "gemini-4-hydrogen"
    called: list[str] = []

    def fake_ollama(frame, prompt, config):
        called.append("ollama")
        return router.SkyfallDecision(answer="local", provider="ollama", model="qwen3-vl:4b")

    def fake_gemini(frame, prompt, config):
        called.append("gemini")
        return router.SkyfallDecision(
            answer="Análise arquitetural", provider="gemini", model=config.gemini_model
        )

    monkeypatch.setattr(router, "call_ollama_vlm", fake_ollama)
    monkeypatch.setattr(router, "call_gemini_vlm", fake_gemini)

    res = router.route_visual_query(
        _sample_frame(),
        "Como estruturar a arquitetura sem virar caixa preta e quais os trade-offs?",
        cfg,
    )
    assert called == ["gemini"]
    assert res.provider == "gemini"
    assert res.model == "gemini-4-hydrogen"
