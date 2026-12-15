"""Hybrid multimodal router between local Ollama VLM and cloud Gemini API."""

from __future__ import annotations

import base64
import json
import re
from typing import Any, Literal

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
    "use gemini",
    "usa gemini",
    "modo nuvem",
    "modo cloud",
    "gemini",
)

_SYSTEM_PROMPT = """Você é o Skyfall, um copiloto visual e secretária pessoal no Windows.
Analise o screenshot enviado e o pedido do usuário.
Responda ESTRITAMENTE em JSON válido (sem markdown em volta se possível) com esta estrutura:
{
  "answer": "resposta clara e direta em português",
  "needs_cloud_escalation": false,
  "should_save_note": false,
  "note": {
    "title": "título curto da nota",
    "summary": "resumo estruturado em markdown com o que foi visto e extraído",
    "tags": ["tag1", "tag2"],
    "action_items": ["tarefa 1"]
  },
  "actions": [
    {
      "type": "copy_to_clipboard | open_url | open_path | click | scroll | type_text | hotkey",
      "params": {},
      "reason": "motivo curto"
    }
  ]
}
Regras:
- Se o usuário pedir para anotar, resumir, salvar ou registrar algo, defina "should_save_note": true e preencha "note".
- Só sugira "actions" se o usuário pedir explicitamente para agir (copiar, abrir link/pasta, clicar, digitar, rolar).
- Para coordenadas em "click", use x e y normalizados de 0 a 1000 relativos à imagem (0,0 = topo esquerdo; 1000,1000 = canto inferior direito).
- Se a tarefa exigir análise visual muito fina (ex.: perspectiva artística, texto ilegível em baixa resolução) e você não tiver certeza, defina "needs_cloud_escalation": true.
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


def should_prefer_cloud(prompt: str, config: SkyfallConfig) -> bool:
    """Return True when the prompt explicitly hints at fine visual tasks suited for Gemini."""
    if config.routing_mode == "cloud":
        return True
    if config.routing_mode == "local" or not config.gemini_api_key:
        return False
    lowered = prompt.casefold()
    return any(keyword in lowered for keyword in _CLOUD_HINT_KEYWORDS)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON from model text, tolerating ```json code fences."""
    cleaned = raw_text.strip()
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


def _parse_decision(
    raw_text: str,
    provider: Literal["ollama", "gemini"],
    model: str,
    vlm_width: int,
    vlm_height: int,
) -> SkyfallDecision:
    try:
        payload = _extract_json_object(raw_text)
        decision = SkyfallDecision.model_validate(payload)
    except Exception:
        decision = SkyfallDecision(answer=raw_text.strip() or "(sem resposta)")
    decision.provider = provider
    decision.model = model
    decision.vlm_width = vlm_width
    decision.vlm_height = vlm_height
    return decision


def call_ollama_vlm(
    frame: CapturedFrame,
    prompt: str,
    config: SkyfallConfig,
    system_prompt: str = _SYSTEM_PROMPT,
) -> SkyfallDecision:
    """Send a resized screenshot + prompt to the local/LAN Ollama VLM."""
    img_bytes, _, vlm_w, vlm_h = frame.prepare_for_vlm(
        max_side=config.local_max_image_px,
        quality=config.image_quality,
    )
    img_b64 = base64.b64encode(img_bytes).decode("ascii")
    user_context = (
        f"Janela ativa: {frame.active_window or 'desconhecida'} "
        f"({frame.process_name or 'processo desconhecido'})\n"
        f"Pedido: {prompt}"
    )

    body = {
        "model": config.ollama_model,
        "stream": False,
        "keep_alive": config.ollama_keep_alive,
        "format": "json",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_context, "images": [img_b64]},
        ],
    }

    url = f"{config.ollama_url}/api/chat"
    with httpx.Client(timeout=config.ollama_timeout_s) as client:
        resp = client.post(url, json=body)
        resp.raise_for_status()
        data = resp.json()

    content = data.get("message", {}).get("content", "")
    return _parse_decision(
        content,
        provider="ollama",
        model=config.ollama_model,
        vlm_width=vlm_w,
        vlm_height=vlm_h,
    )


def call_gemini_vlm(
    frame: CapturedFrame,
    prompt: str,
    config: SkyfallConfig,
    system_prompt: str = _SYSTEM_PROMPT,
    audio_wav: bytes | None = None,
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
    user_context = (
        f"Janela ativa: {frame.active_window or 'desconhecida'} "
        f"({frame.process_name or 'processo desconhecido'})\n"
        f"Pedido: {effective_prompt}"
    )

    user_parts: list[dict[str, Any]] = [
        {"text": user_context},
        {"inline_data": {"mime_type": mime_type, "data": img_b64}},
    ]
    if audio_wav:
        audio_b64 = base64.b64encode(audio_wav).decode("ascii")
        user_parts.append({"inline_data": {"mime_type": "audio/wav", "data": audio_b64}})

    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{config.gemini_model}:generateContent"
    )
    body = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": user_parts}],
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
) -> SkyfallDecision:
    """Route a visual (+ optional voice audio) request across local Ollama and cloud Gemini."""
    effective_mode = mode_override or config.routing_mode
    resolved_prompt = prompt.strip()
    transcribed: str | None = None

    if audio_wav:
        if config.stt_url:
            transcribed = transcribe_via_server(audio_wav, config.stt_url)
            resolved_prompt = (
                f"{resolved_prompt}\n{transcribed}".strip() if resolved_prompt else transcribed
            )
        elif effective_mode != "local" and config.gemini_api_key:
            # Multimodal audio + screenshot directly in Gemini without requiring an external STT server
            return call_gemini_vlm(frame, resolved_prompt, config, audio_wav=audio_wav)
        else:
            raise RuntimeError(
                "Para gravar áudio e rodar no Ollama local, configure SKYFALL_STT_URL "
                "(Faster-Whisper do servidor) ou informe SKYFALL_GEMINI_API_KEY para áudio multimodal."
            )

    if not resolved_prompt:
        resolved_prompt = "Resuma o que está na tela e destaque pontos importantes."

    if effective_mode == "cloud":
        decision = call_gemini_vlm(frame, resolved_prompt, config)
        decision.transcribed_prompt = transcribed
        return decision

    if effective_mode == "local":
        decision = call_ollama_vlm(frame, resolved_prompt, config)
        decision.transcribed_prompt = transcribed
        return decision

    # Auto hybrid routing
    if should_prefer_cloud(resolved_prompt, config):
        decision = call_gemini_vlm(frame, resolved_prompt, config)
        decision.transcribed_prompt = transcribed
        return decision

    try:
        local_decision = call_ollama_vlm(frame, resolved_prompt, config)
        local_decision.transcribed_prompt = transcribed
    except Exception as local_err:
        if config.gemini_api_key:
            cloud_decision = call_gemini_vlm(frame, resolved_prompt, config)
            cloud_decision.escalated_from_local = True
            cloud_decision.transcribed_prompt = transcribed
            return cloud_decision
        raise RuntimeError(
            f"Falha ao consultar Ollama ({config.ollama_url}): {local_err}"
        ) from local_err

    if local_decision.needs_cloud_escalation and config.gemini_api_key:
        cloud_decision = call_gemini_vlm(frame, resolved_prompt, config)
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
