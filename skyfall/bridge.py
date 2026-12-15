"""Bidirectional LAN WebSocket bridge between Windows PC and macbot_server."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import websockets

from skyfall.capture import capture_frame
from skyfall.config import SkyfallConfig
from skyfall.privacy import PrivacyBlockedError
from skyfall.router import extract_for_macbot


def handle_bridge_request(raw_message: str, config: SkyfallConfig) -> dict[str, Any]:
    """Process an incoming JSON command from macbot_server and return response payload."""
    try:
        payload = json.loads(raw_message)
    except json.JSONDecodeError as exc:
        return {"type": "error", "error": f"JSON inválido: {exc}"}

    req_id = payload.get("request_id")
    msg_type = payload.get("type")

    if msg_type == "ping":
        return {"type": "pong", "request_id": req_id}

    if msg_type != "request_screenshot":
        return {"type": "error", "request_id": req_id, "error": f"Comando desconhecido: {msg_type}"}

    target = payload.get("target")
    question = str(payload.get("question", "") or "").strip()
    extract_locally = bool(payload.get("extract", bool(question)))

    try:
        frame = capture_frame(config, target=target)
    except PrivacyBlockedError as exc:
        return {"type": "privacy_blocked", "request_id": req_id, "error": str(exc)}
    except Exception as exc:
        return {"type": "error", "request_id": req_id, "error": str(exc)}

    response: dict[str, Any] = {
        "type": "screenshot_result",
        "request_id": req_id,
        "active_window": frame.active_window,
        "process_name": frame.process_name,
        "width": frame.original_width,
        "height": frame.original_height,
    }

    if extract_locally and question:
        try:
            response["analysis"] = extract_for_macbot(frame, question, config)
            return response
        except Exception as exc:
            response["analysis_error"] = str(exc)

    img_bytes, mime_type, vlm_w, vlm_h = frame.prepare_for_vlm(
        max_side=config.local_max_image_px,
        quality=config.image_quality,
    )
    response["mime_type"] = mime_type
    response["image_width"] = vlm_w
    response["image_height"] = vlm_h
    response["image_base64"] = base64.b64encode(img_bytes).decode("ascii")
    return response


async def run_bridge_client(config: SkyfallConfig, reconnect_delay_s: float = 5.0) -> None:
    """Maintain a persistent WebSocket connection to macbot_server."""
    if not config.server_ws_url:
        raise RuntimeError("SKYFALL_SERVER_WS_URL não configurado.")

    headers: dict[str, str] = {}
    if config.server_token:
        headers["Authorization"] = f"Bearer {config.server_token}"

    while True:
        try:
            async with websockets.connect(
                config.server_ws_url,
                additional_headers=headers or None,
                max_size=16 * 1024 * 1024,
            ) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "hello",
                            "client": "skyfall-windows",
                            "token": config.server_token,
                        }
                    )
                )
                async for message in ws:
                    if not isinstance(message, str):
                        continue
                    reply = await asyncio.to_thread(handle_bridge_request, message, config)
                    await ws.send(json.dumps(reply))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[Skyfall Bridge] Reconectando em {reconnect_delay_s}s após erro: {exc}")
            await asyncio.sleep(reconnect_delay_s)
