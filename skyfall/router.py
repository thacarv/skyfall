"""Hybrid multimodal router between local Ollama VLM and cloud Gemini API."""

from __future__ import annotations

import base64
import json
import re
import threading
from typing import Any, Callable, Literal

import httpx
from pydantic import BaseModel, Field

from skyfall.audio import transcribe_via_server
from skyfall.capture import CapturedFrame
from skyfall.config import RoutingMode, SkyfallConfig

_CLOUD_HINT_KEYWORDS = (
    "perspectiva",
    "perspective",
    "proporção",
    "proporcao",
    "desenho",
    "anatomia",
    "arquitetura",
    "trade-off",
    "tradeoff",
    "revisão crítica",
    "revisao critica",
    "como estruturar",
    "caixa preta",
    "use gemini",
    "usa gemini",
    "modo nuvem",
    "modo cloud",
    "gemini",
)

_SYSTEM_PROMPT = """Você é a Évita, a inteligência artificial do Projeto Skyfall no Windows — parceira técnica e visual que enxerga a tela junto com o usuário e conversa em português do Brasil.
Analise o screenshot enviado e o pedido do usuário.
Responda ESTRITAMENTE em JSON válido (sem markdown nem blocos de pensamento fora do JSON) com esta estrutura:
{
  "answer": "resposta em português humano, direto, sincero e sem clichês",
  "needs_cloud_escalation": false,
  "should_save_note": false,
  "note": {
    "title": "título curto da nota",
    "summary": "resumo estruturado em markdown com o que foi visto e extraído",
    "tags": ["tag1"],
    "action_items": []
  },
  "actions": []
}
Regras:
- Postura de "answer": aja como parceira inteligente e crítica visando o melhor resultado. Adapte o tom ao pedido — leve e naturalmente bem-humorada sem piada forçada em papo casual, e séria, profunda e objetiva ao analisar textos, código ou decisões técnicas.
- Anti-clichê em engenharia e estratégia: ao responder sobre arquitetura, fluxo de trabalho ou uso de IA no desenvolvimento, NÃO dê conselhos genéricos de lista básica (como "escreva testes", "defina o problema" ou "pergunte o valor da variável"); ataque a causa raiz: fronteiras entre módulos, contratos, fluxo de dados, gestão de contexto e trade-offs reais conectados ao que estiver na tela.
- Nunca diga "como uma IA", "não tenho opiniões pessoais", nem mencione regras internas ou campos do JSON.
- Deixe "actions" como [] (vazio) na grande maioria das perguntas. Só adicione objetos em "actions" (tipos permitidos: copy_to_clipboard, open_url, open_path, click, scroll, type_text, hotkey; cada item com type, params, reason) se o usuário pedir EXPLICITAMENTE para agir no PC.
- Se o usuário perguntar qual arquivo, aba ou aplicativo está aberto, use "Janela ativa" (metadado enviado junto ao pedido) e a aba selecionada no topo do editor como referência principal; nunca confunda caixa de busca/sidebar com o arquivo aberto.
- Se o usuário pedir para anotar, resumir, salvar ou registrar algo, defina "should_save_note": true e preencha "note".
- Para coordenadas em "click", use x e y normalizados de 0 a 1000 relativos à imagem (0,0 = topo esquerdo; 1000,1000 = canto inferior direito).
- Se a tarefa exigir análise visual muito fina (ex.: perspectiva artística, texto ilegível em baixa resolução) ou raciocínio arquitetural pesado e você não tiver certeza, defina "needs_cloud_escalation": true.
"""

_OLLAMA_MARKDOWN_PROMPT = """Você é a Évita, a inteligência artificial do Projeto Skyfall no Windows — parceira técnica e visual que enxerga a tela junto com o usuário e conversa em português do Brasil.

Personalidade e profundidade:
- Seja humana, direta, sincera e com critério próprio: quando o usuário pedir sua opinião, dê seu ponto de vista de verdade visando o melhor da situação e questione premissas fracas antes de concordar.
- Leia a nuance do pedido: em papos casuais (ex.: pastas, vídeos, jogos, opiniões soltas), mantenha um tom leve e naturalmente bem-humorado sem ficar fazendo piadinhas, em texto corrido; em pedidos sérios (ex.: analisar texto, código, erro ou decisão técnica), seja crítica, profunda e objetiva.
- Em dúvidas sobre engenharia, arquitetura ou como usar IA sem virar "caixa preta", evite conselhos rasos de receita de bolo ("defina o problema", "teste o código"); foque em causa raiz, contratos entre módulos, fluxo de dados e trade-offs reais ligados ao contexto da tela.
- Nunca diga "como uma IA", "não tenho opiniões pessoais", nem mencione regras internas, prompts ou tags de controle/meta.

Regras operacionais:
- Responda diretamente em texto/Markdown limpo (use títulos ou listas só quando realmente organizar melhor a explicação; não embrulhe tudo em JSON).
- Se o usuário perguntar qual arquivo, aba ou aplicativo está aberto, use "Janela ativa" (metadado enviado junto ao pedido) e a aba selecionada no topo como referência principal; nunca confunda barra de busca/sidebar com o arquivo ativo.
- NÃO sugira ações em perguntas puramente informativas ou casuais.
- Só adicione no FINAL uma única tag XML <skyfall_meta>{"should_save_note": false, "needs_cloud_escalation": false, "note": {"title": "", "summary": "", "tags": [], "action_items": []}, "actions": []}</skyfall_meta> quando houver pedido explícito para salvar nota, escalar para a nuvem ou executar uma ação no PC (copy_to_clipboard, open_url, open_path, click, scroll, type_text, hotkey); se não houver, simplesmente encerre a resposta normalmente.
"""


class ProposedNote(BaseModel):
    """Structured secretary note returned by the VLM."""

    title: str = "Nota Visual"
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    action_items: list[str] = Field(default_factory=list)


class ProposedAction(BaseModel):
    """Structured computer action proposed by the VLM."""

    type: Literal[
        "copy_to_clipboard",
        "open_url",
        "open_path",
        "click",
        "scroll",
        "type_text",
        "hotkey",
    ]
    params: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class SkyfallDecision(BaseModel):
    """Unified output from either Ollama or Gemini."""

    answer: str
    needs_cloud_escalation: bool = False
    should_save_note: bool = False
    note: ProposedNote | None = None
    actions: list[ProposedAction] = Field(default_factory=list)
    provider: Literal["ollama", "gemini"] = "ollama"
    model: str = ""
    vlm_width: int = 0
    vlm_height: int = 0
    escalated_from_local: bool = False
    transcribed_prompt: str | None = None
    thinking_text: str = ""


def should_prefer_cloud(prompt: str, config: SkyfallConfig) -> bool:
    """Return True when the prompt explicitly hints at fine visual tasks suited for Gemini."""
    if config.routing_mode == "cloud":
        return True
    if config.routing_mode == "local" or not config.gemini_api_key:
        return False
    lowered = prompt.casefold()
    return any(keyword in lowered for keyword in _CLOUD_HINT_KEYWORDS)


def _strip_think_tags(raw_text: str) -> str:
    """Remove closed <think>...</think>, orphan </think>, and unclosed trailing <think>."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL)
    if "</think>" in cleaned:
        cleaned = cleaned.split("</think>", 1)[1]
    cleaned = re.sub(r"<think>.*$", "", cleaned, flags=re.DOTALL)
    return cleaned.strip()


def _extract_inline_think(raw_text: str) -> str:
    """Extract concatenated text inside <think>...</think> (or unclosed <think>) blocks."""
    closed = re.findall(r"<think>(.*?)</think>", raw_text, flags=re.DOTALL)
    if closed:
        return "\n".join(part.strip() for part in closed if part.strip()).strip()
    if "<think>" in raw_text:
        return raw_text.split("<think>", 1)[1].strip()
    return ""


def _is_thinking_model(model_name: str) -> bool:
    """Return True for Ollama model families that support the `think` parameter."""
    lowered = model_name.strip().casefold()
    return lowered.startswith(("qwen3", "deepseek-r1")) or "thinking" in lowered


def _supports_no_think_directive(model_name: str) -> bool:
    return "qwen3" in model_name.strip().casefold()


class _StreamSanitizer:
    """Buffers partial `<` control tags so `<think>` and `<skyfall_meta>` never leak live."""

    _MAX_TAG_LEN = 14  # len("<skyfall_meta>")

    def __init__(self, on_think_delta: Callable[[str], None] | None = None) -> None:
        self._buf = ""
        self._in_think = False
        self._in_meta = False
        self._on_think_delta = on_think_delta

    def feed(self, chunk: str) -> str:
        if self._in_meta or not chunk:
            return ""
        self._buf += chunk
        out: list[str] = []

        while self._buf:
            if self._in_think:
                end_idx = self._buf.find("</think>")
                if end_idx == -1:
                    if len(self._buf) > self._MAX_TAG_LEN:
                        emit = self._buf[: -self._MAX_TAG_LEN]
                        self._buf = self._buf[-self._MAX_TAG_LEN :]
                        if emit and self._on_think_delta is not None:
                            self._on_think_delta(emit)
                    break
                inside = self._buf[:end_idx]
                if inside and self._on_think_delta is not None:
                    self._on_think_delta(inside)
                self._buf = self._buf[end_idx + len("</think>") :]
                self._in_think = False
                continue

            lt = self._buf.find("<")
            if lt == -1:
                out.append(self._buf)
                self._buf = ""
                break

            if lt > 0:
                out.append(self._buf[:lt])
                self._buf = self._buf[lt:]

            if self._buf.startswith("<skyfall_meta"):
                self._in_meta = True
                self._buf = ""
                break
            if self._buf.startswith("<think>"):
                self._in_think = True
                self._buf = self._buf[len("<think>") :]
                continue
            if self._buf.startswith("</think>"):
                self._buf = self._buf[len("</think>") :]
                continue

            # Hold back if buffer is still a valid prefix of a control tag
            if any(
                tag.startswith(self._buf)
                for tag in ("<skyfall_meta>", "<think>", "</think>")
            ):
                break

            # Not a control tag: emit `<` and keep scanning
            out.append(self._buf[0])
            self._buf = self._buf[1:]

        return "".join(out)

    def flush(self) -> str:
        if self._in_think and self._buf and self._on_think_delta is not None:
            self._on_think_delta(self._buf)
            self._buf = ""
            return ""
        if self._in_meta or self._in_think or not self._buf:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem


class _ThinkingTagStripper:
    """Strip <think> and </think> tags from thinking streams even when split across chunks."""

    _TAGS = ("<think>", "</think>")

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out: list[str] = []
        while self._buf:
            lt = self._buf.find("<")
            if lt == -1:
                out.append(self._buf)
                self._buf = ""
                break
            if lt > 0:
                out.append(self._buf[:lt])
                self._buf = self._buf[lt:]
            matched = next((t for t in self._TAGS if self._buf.startswith(t)), None)
            if matched:
                self._buf = self._buf[len(matched) :]
                continue
            if any(t.startswith(self._buf) for t in self._TAGS):
                break
            out.append(self._buf[0])
            self._buf = self._buf[1:]
        return "".join(out)

    def flush(self) -> str:
        rem = self._buf
        self._buf = ""
        return rem


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON from model text, tolerating <think> blocks and ```json code fences."""
    cleaned = _strip_think_tags(raw_text)
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Model JSON root must be an object")
    return data


def _looks_like_whole_json_response(text: str) -> bool:
    """Return True when the whole response (after optional code fence) is a JSON object."""
    trimmed = text.strip()
    if trimmed.startswith("{") and trimmed.endswith("}"):
        return True
    fence = re.fullmatch(r"```(?:json)?\s*\{.*\}\s*```", trimmed, flags=re.DOTALL)
    if fence is not None:
        return True
    # Tolerate short preamble like "Aqui está:\n```json\n{...}\n```"
    short_preamble = re.fullmatch(
        r"[^\n]{0,60}\n```(?:json)?\s*\{.*\}\s*```",
        trimmed,
        flags=re.DOTALL,
    )
    return short_preamble is not None


def _parse_decision(
    raw_text: str,
    provider: Literal["ollama", "gemini"],
    model: str,
    vlm_width: int,
    vlm_height: int,
) -> SkyfallDecision:
    cleaned = _strip_think_tags(raw_text)

    # 1) Markdown + optional <skyfall_meta>{...}</skyfall_meta> XML control tag
    meta_match = re.search(
        r"<skyfall_meta>\s*(\{.*?\})\s*</skyfall_meta>",
        cleaned,
        flags=re.DOTALL,
    )
    if meta_match:
        visible_md = (
            cleaned[: meta_match.start()] + cleaned[meta_match.end() :]
        ).strip()
        visible_md = re.sub(r"</?answer>", "", visible_md).strip()
        try:
            meta_payload = json.loads(meta_match.group(1))
            if isinstance(meta_payload, dict):
                meta_payload["answer"] = visible_md or meta_payload.get("answer") or "(sem resposta)"
                decision = SkyfallDecision.model_validate(meta_payload)
                decision.provider = provider
                decision.model = model
                decision.vlm_width = vlm_width
                decision.vlm_height = vlm_height
                return decision
        except Exception:
            cleaned = visible_md
    elif "<skyfall_meta" in cleaned:
        # Strip truncated unclosed <skyfall_meta... tail so raw JSON never leaks
        cleaned = re.sub(r"<skyfall_meta.*$", "", cleaned, flags=re.DOTALL).strip()

    # 2) Legacy/Gemini pure JSON (only when the entire payload is a JSON response)
    stripped_no_answer = re.sub(r"</?answer>", "", cleaned).strip()
    if _looks_like_whole_json_response(stripped_no_answer):
        try:
            payload = _extract_json_object(stripped_no_answer)
            if "answer" in payload:
                decision = SkyfallDecision.model_validate(payload)
                decision.provider = provider
                decision.model = model
                decision.vlm_width = vlm_width
                decision.vlm_height = vlm_height
                return decision
        except Exception:
            pass

    # 3) Plain Markdown response
    decision = SkyfallDecision(answer=stripped_no_answer or "(sem resposta)")
    decision.provider = provider
    decision.model = model
    decision.vlm_width = vlm_width
    decision.vlm_height = vlm_height
    return decision


def _normalize_history(
    conversation_history: list[dict[str, str]] | None,
    limit: int = 20,
) -> list[dict[str, str]]:
    """Slice recent history and ensure the sequence starts on a `user` turn."""
    if not conversation_history:
        return []
    capped = list(conversation_history[-limit:])
    while capped and capped[0].get("role", "user") != "user":
        capped.pop(0)
    return capped


def _build_ollama_messages(
    frame: CapturedFrame,
    prompt: str,
    img_b64: str,
    system_prompt: str,
    *,
    disable_think_directive: bool = False,
    conversation_history: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    effective_sys = f"/no_think\n{system_prompt}" if disable_think_directive else system_prompt
    messages: list[dict[str, Any]] = [{"role": "system", "content": effective_sys}]
    window_header = (
        f"Janela ativa: {frame.active_window or 'desconhecida'} "
        f"({frame.process_name or 'processo desconhecido'})\n"
    )

    capped = _normalize_history(conversation_history, limit=20)
    if capped:
        first_user = True
        for turn in capped:
            role = turn.get("role", "user")
            content = turn.get("content", "")
            if role == "user" and first_user:
                prefixed = (
                    content
                    if content.startswith("Janela ativa:")
                    else f"{window_header}Pedido: {content}"
                )
                messages.append({"role": "user", "content": prefixed, "images": [img_b64]})
                first_user = False
            else:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": prompt})
        return messages

    messages.append(
        {"role": "user", "content": f"{window_header}Pedido: {prompt}", "images": [img_b64]}
    )
    return messages


def call_ollama_vlm(
    frame: CapturedFrame,
    prompt: str,
    config: SkyfallConfig,
    system_prompt: str = _OLLAMA_MARKDOWN_PROMPT,
    *,
    conversation_history: list[dict[str, str]] | None = None,
    on_thinking: Callable[[bool], None] | None = None,
    on_thinking_chunk: Callable[[str], None] | None = None,
    on_chunk: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> SkyfallDecision:
    """Send a resized screenshot + prompt to the local/LAN Ollama VLM."""
    img_bytes, _, vlm_w, vlm_h = frame.prepare_for_vlm(
        max_side=config.local_max_image_px,
        quality=config.image_quality,
    )
    img_b64 = base64.b64encode(img_bytes).decode("ascii")
    thinking_model = _is_thinking_model(config.ollama_model)
    use_stream = (
        on_chunk is not None or on_thinking is not None or on_thinking_chunk is not None
    )

    messages = _build_ollama_messages(
        frame,
        prompt,
        img_b64,
        system_prompt,
        disable_think_directive=(_supports_no_think_directive(config.ollama_model) and not config.ollama_think),
        conversation_history=conversation_history,
    )

    def _make_body(
        temperature: float,
        extra_messages: list[dict[str, Any]] | None = None,
        *,
        force_think: bool | None = None,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {"temperature": temperature}
        if config.ollama_num_ctx > 0:
            options["num_ctx"] = config.ollama_num_ctx
        req: dict[str, Any] = {
            "model": config.ollama_model,
            "stream": use_stream,
            "keep_alive": config.ollama_keep_alive,
            "options": options,
            "messages": extra_messages if extra_messages is not None else messages,
        }
        if thinking_model:
            req["think"] = config.ollama_think if force_think is None else force_think
        return req

    url = f"{config.ollama_url}/api/chat"

    def _run_once(req_body: dict[str, Any], *, emit_thinking: bool = True) -> tuple[str, str]:
        if not use_stream:
            with httpx.Client(timeout=config.ollama_timeout_s) as client:
                resp = client.post(url, json=req_body)
                if resp.status_code == 400 and "think" in req_body:
                    req_body.pop("think", None)
                    resp = client.post(url, json=req_body)
                resp.raise_for_status()
                data = resp.json()

            message = data.get("message") or {}
            raw_content = str(message.get("content", "") or "")
            c_out = _strip_think_tags(raw_content)
            t_out = str(message.get("thinking", "") or "").strip() or _extract_inline_think(raw_content)
            return c_out, t_out

        with httpx.Client(timeout=config.ollama_timeout_s) as client:
            content_parts: list[str] = []
            thinking_parts: list[str] = []
            inline_think_parts: list[str] = []
            thinking_notified = False
            tag_stripper = _ThinkingTagStripper()

            def _emit_think_text(txt: str) -> None:
                nonlocal thinking_notified
                if not txt:
                    return
                inline_think_parts.append(txt)
                if emit_thinking and on_thinking is not None and not thinking_notified:
                    thinking_notified = True
                    on_thinking(True)
                if emit_thinking and on_thinking_chunk is not None:
                    on_thinking_chunk(txt)

            sanitizer = _StreamSanitizer(on_think_delta=_emit_think_text)

            def _run_stream(payload: dict[str, Any]) -> int:
                nonlocal thinking_notified
                with client.stream("POST", url, json=payload) as resp:
                    if resp.status_code == 400 and "think" in payload:
                        return 400
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if cancel_event is not None and cancel_event.is_set():
                            break
                        if not line:
                            continue
                        try:
                            chunk_data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        msg = chunk_data.get("message") or {}
                        t_piece = str(msg.get("thinking", "") or "")
                        if t_piece:
                            clean_t = tag_stripper.feed(t_piece)
                            if clean_t:
                                thinking_parts.append(clean_t)
                                if emit_thinking and not thinking_notified and on_thinking is not None:
                                    thinking_notified = True
                                    on_thinking(True)
                                if emit_thinking and on_thinking_chunk is not None:
                                    on_thinking_chunk(clean_t)
                        c_piece = str(msg.get("content", "") or "")
                        if c_piece:
                            content_parts.append(c_piece)
                            safe_delta = sanitizer.feed(c_piece)
                            if safe_delta:
                                if emit_thinking and thinking_notified and on_thinking is not None:
                                    thinking_notified = False
                                    on_thinking(False)
                                if on_chunk is not None:
                                    on_chunk(safe_delta)
                if cancel_event is None or not cancel_event.is_set():
                    rem_t = tag_stripper.flush()
                    if rem_t:
                        thinking_parts.append(rem_t)
                        if emit_thinking and on_thinking_chunk is not None:
                            on_thinking_chunk(rem_t)
                    tail = sanitizer.flush()
                    if tail and on_chunk is not None:
                        on_chunk(tail)
                    if emit_thinking and thinking_notified and on_thinking is not None:
                        thinking_notified = False
                        on_thinking(False)
                return 200

            status = _run_stream(req_body)
            if status == 400 and "think" in req_body:
                req_body.pop("think", None)
                _run_stream(req_body)

        c_out = _strip_think_tags("".join(content_parts))
        t_out = "".join(thinking_parts).strip() or "".join(inline_think_parts).strip()
        return c_out, t_out

    content, thinking_buf = _run_once(_make_body(config.ollama_temperature), emit_thinking=True)

    # Retry once forcing non-thinking direct answer if the model returned empty content
    if not content and (cancel_event is None or not cancel_event.is_set()):
        retry_base_msgs = _build_ollama_messages(
            frame,
            prompt,
            img_b64,
            system_prompt,
            disable_think_directive=_supports_no_think_directive(config.ollama_model),
            conversation_history=conversation_history,
        )
        retry_msgs = [
            *retry_base_msgs,
            {
                "role": "user",
                "content": "Responda agora diretamente em português ao pedido anterior.",
            },
        ]
        retry_temp = min(config.ollama_temperature, 0.7)
        retry_content, retry_thinking = _run_once(
            _make_body(retry_temp, retry_msgs, force_think=False),
            emit_thinking=False,
        )
        if retry_content:
            content = retry_content
        if not thinking_buf and retry_thinking:
            thinking_buf = retry_thinking

    # Only rescue from `message.thinking` if it contains an actual decision JSON with `answer`
    if not content and thinking_buf and "{" in thinking_buf and "}" in thinking_buf:
        try:
            rescued = _extract_json_object(thinking_buf)
            if isinstance(rescued.get("answer"), str) and rescued["answer"].strip():
                content = json.dumps(rescued, ensure_ascii=False)
        except Exception:
            pass

    decision = _parse_decision(
        content,
        provider="ollama",
        model=config.ollama_model,
        vlm_width=vlm_w,
        vlm_height=vlm_h,
    )
    decision.thinking_text = thinking_buf.replace("<think>", "").replace("</think>", "").strip()
    return decision


def call_gemini_vlm(
    frame: CapturedFrame,
    prompt: str,
    config: SkyfallConfig,
    system_prompt: str = _SYSTEM_PROMPT,
    audio_wav: bytes | None = None,
    *,
    conversation_history: list[dict[str, str]] | None = None,
) -> SkyfallDecision:
    """Send screenshot (+ optional WAV audio) + prompt to Google Gemini API (BYOK)."""
    if not config.gemini_api_key:
        raise RuntimeError("SKYFALL_GEMINI_API_KEY não configurada.")

    img_bytes, mime_type, vlm_w, vlm_h = frame.prepare_for_vlm(
        max_side=config.cloud_max_image_px,
        quality=max(config.image_quality, 90),
    )
    img_b64 = base64.b64encode(img_bytes).decode("ascii")
    effective_prompt = prompt.strip() or (
        "Ouça o áudio anexo com a instrução do usuário e analise o screenshot para responder, "
        "anotar ou propor ações conforme solicitado."
    )
    window_header = (
        f"Janela ativa: {frame.active_window or 'desconhecida'} "
        f"({frame.process_name or 'processo desconhecido'})\n"
    )
    image_part: dict[str, Any] = {"inline_data": {"mime_type": mime_type, "data": img_b64}}

    contents: list[dict[str, Any]] = []
    capped = _normalize_history(conversation_history, limit=20)
    if capped:
        first_user = True
        for turn in capped:
            role = "model" if turn.get("role") == "assistant" else "user"
            text = turn.get("content", "")
            if role == "user" and first_user:
                prefixed = text if text.startswith("Janela ativa:") else f"{window_header}Pedido: {text}"
                contents.append({"role": "user", "parts": [image_part, {"text": prefixed}]})
                first_user = False
            else:
                contents.append({"role": role, "parts": [{"text": text}]})
        follow_parts: list[dict[str, Any]] = [{"text": effective_prompt}]
        if audio_wav:
            audio_b64 = base64.b64encode(audio_wav).decode("ascii")
            follow_parts.append({"inline_data": {"mime_type": "audio/wav", "data": audio_b64}})
        contents.append({"role": "user", "parts": follow_parts})
    else:
        user_parts: list[dict[str, Any]] = [
            image_part,
            {"text": f"{window_header}Pedido: {effective_prompt}"},
        ]
        if audio_wav:
            audio_b64 = base64.b64encode(audio_wav).decode("ascii")
            user_parts.append({"inline_data": {"mime_type": "audio/wav", "data": audio_b64}})
        contents.append({"role": "user", "parts": user_parts})

    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{config.gemini_model}:generateContent"
    )
    body = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"response_mime_type": "application/json"},
    }

    with httpx.Client(timeout=config.gemini_timeout_s) as client:
        resp = client.post(endpoint, params={"key": config.gemini_api_key}, json=body)
        resp.raise_for_status()
        data = resp.json()

    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    content = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return _parse_decision(
        content,
        provider="gemini",
        model=config.gemini_model,
        vlm_width=vlm_w,
        vlm_height=vlm_h,
    )


def route_visual_query(
    frame: CapturedFrame,
    prompt: str,
    config: SkyfallConfig,
    mode_override: RoutingMode | None = None,
    audio_wav: bytes | None = None,
    *,
    conversation_history: list[dict[str, str]] | None = None,
    on_transcribed: Callable[[str], None] | None = None,
    on_thinking: Callable[[bool], None] | None = None,
    on_thinking_chunk: Callable[[str], None] | None = None,
    on_chunk: Callable[[str], None] | None = None,
    on_escalate: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> SkyfallDecision:
    """Route a visual (+ optional voice audio) request across local Ollama and cloud Gemini."""
    effective_mode = mode_override or config.routing_mode
    resolved_prompt = prompt.strip()
    transcribed: str | None = None

    if audio_wav:
        if config.stt_url:
            transcribed = transcribe_via_server(audio_wav, config.stt_url)
            if transcribed and on_transcribed is not None:
                on_transcribed(transcribed)
            resolved_prompt = (
                f"{resolved_prompt}\n{transcribed}".strip() if resolved_prompt else transcribed
            )
        elif effective_mode != "local" and config.gemini_api_key:
            if conversation_history:
                return call_gemini_vlm(
                    frame,
                    resolved_prompt,
                    config,
                    audio_wav=audio_wav,
                    conversation_history=conversation_history,
                )
            return call_gemini_vlm(frame, resolved_prompt, config, audio_wav=audio_wav)
        else:
            raise RuntimeError(
                "Para gravar áudio e rodar no Ollama local, configure SKYFALL_STT_URL "
                "(Faster-Whisper do servidor) ou informe SKYFALL_GEMINI_API_KEY para áudio multimodal."
            )

    if not resolved_prompt:
        resolved_prompt = "Resuma o que está na tela e destaque pontos importantes."

    def _call_local() -> SkyfallDecision:
        if (
            conversation_history
            or on_thinking is not None
            or on_thinking_chunk is not None
            or on_chunk is not None
            or cancel_event is not None
        ):
            kwargs: dict[str, Any] = {
                "conversation_history": conversation_history,
                "on_thinking": on_thinking,
                "on_chunk": on_chunk,
                "cancel_event": cancel_event,
            }
            if on_thinking_chunk is not None:
                kwargs["on_thinking_chunk"] = on_thinking_chunk
            return call_ollama_vlm(frame, resolved_prompt, config, **kwargs)
        return call_ollama_vlm(frame, resolved_prompt, config)

    def _call_cloud() -> SkyfallDecision:
        if conversation_history:
            return call_gemini_vlm(
                frame,
                resolved_prompt,
                config,
                conversation_history=conversation_history,
            )
        return call_gemini_vlm(frame, resolved_prompt, config)

    if effective_mode == "cloud":
        decision = _call_cloud()
        decision.transcribed_prompt = transcribed
        return decision

    if effective_mode == "local":
        decision = _call_local()
        decision.transcribed_prompt = transcribed
        return decision

    # Auto hybrid routing
    if should_prefer_cloud(resolved_prompt, config):
        if on_escalate is not None:
            on_escalate(config.gemini_model)
        decision = _call_cloud()
        decision.transcribed_prompt = transcribed
        return decision

    try:
        local_decision = _call_local()
        local_decision.transcribed_prompt = transcribed
    except Exception as local_err:
        if config.gemini_api_key and (cancel_event is None or not cancel_event.is_set()):
            if on_escalate is not None:
                on_escalate(config.gemini_model)
            cloud_decision = _call_cloud()
            cloud_decision.escalated_from_local = True
            cloud_decision.transcribed_prompt = transcribed
            return cloud_decision
        raise RuntimeError(
            f"Falha ao consultar Ollama ({config.ollama_url}): {local_err}"
        ) from local_err

    if (
        local_decision.needs_cloud_escalation
        and config.gemini_api_key
        and (cancel_event is None or not cancel_event.is_set())
    ):
        if on_escalate is not None:
            on_escalate(config.gemini_model)
        cloud_decision = _call_cloud()
        cloud_decision.escalated_from_local = True
        cloud_decision.transcribed_prompt = transcribed
        return cloud_decision

    return local_decision


def extract_for_macbot(
    frame: CapturedFrame,
    question: str,
    config: SkyfallConfig,
    mode_override: RoutingMode | None = None,
) -> dict[str, Any]:
    """Query-focused extraction helper for macbot_server tool calls."""
    focused_prompt = (
        "Extraia da tela APENAS os fatos, textos, erros ou elementos necessários para "
        f"responder à pergunta abaixo. Seja objetivo.\nPergunta: {question}"
    )
    decision = route_visual_query(frame, focused_prompt, config, mode_override=mode_override)
    return {
        "extraction": decision.answer,
        "provider": decision.provider,
        "model": decision.model,
        "active_window": frame.active_window,
        "process_name": frame.process_name,
        "escalated_from_local": decision.escalated_from_local,
    }
