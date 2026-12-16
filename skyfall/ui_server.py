"""Local authenticated WebSocket server driving the Skyfall Desktop HUD."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Callable, Coroutine, Literal

from websockets.asyncio.server import ServerConnection, serve

from skyfall.actions import (
    EmergencyStopWatcher,
    _is_safe_http_url,
    execute_actions,
)
from skyfall.app import SkyfallRunResult, run_visual_turn
from skyfall.audio import HoldToTalkRecorder
from skyfall.capture import CapturedFrame, capture_frame
from skyfall.config import ActionMode, CaptureTarget, RoutingMode, SkyfallConfig
from skyfall.notes import (
    SavedNoteResult,
    build_note_view,
    prune_old_history,
    save_history_turn,
    save_secretary_note,
)
from skyfall.privacy import PrivacyBlockedError
from skyfall.router import ProposedAction
from skyfall.win32_utils import IS_WINDOWS, copy_to_clipboard, is_foreground_transient

HudState = Literal[
    "idle",
    "listening",
    "text_input",
    "analyzing",
    "ready",
    "privacy_blocked",
    "error",
]


def _encode_preview_b64(frame: CapturedFrame, max_side: int = 720) -> str:
    img_bytes, _, _, _ = frame.prepare_for_vlm(max_side=max_side, quality=80)
    return base64.b64encode(img_bytes).decode("ascii")


class SkyfallUiController:
    """State machine and local WebSocket hub connecting the Python core to Flutter HUD."""

    def __init__(
        self,
        config: SkyfallConfig,
        *,
        emergency_stop: EmergencyStopWatcher | None = None,
        token: str | None = None,
        watch_env: bool = False,
        env_file: Path | None = None,
        on_state_change: Callable[[HudState], None] | None = None,
        on_before_focus_hud: Callable[[], None] | None = None,
        on_mode_sync: Callable[[RoutingMode, ActionMode, CaptureTarget], None] | None = None,
        on_quit_request: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.routing_mode: RoutingMode = config.routing_mode
        self.action_mode: ActionMode = config.action_mode
        self.capture_target: CaptureTarget = config.capture_target
        self.ollama_temperature: float = config.ollama_temperature
        self.emergency_stop = emergency_stop
        self.token = token or secrets.token_urlsafe(24)
        self.watch_env = watch_env
        self._env_file = env_file
        self._dotenv_mtime: float | None = self._read_dotenv_mtime() if watch_env else None
        self.on_state_change = on_state_change
        self.on_before_focus_hud = on_before_focus_hud
        self.on_mode_sync = on_mode_sync
        self.on_quit_request = on_quit_request

        self.state: HudState = "idle"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[ServerConnection] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._hidden_ack_event: asyncio.Event | None = None
        self._last_state_payload: dict[str, Any] | None = None
        self._turn_seq = 0
        self._cancel_event: threading.Event | None = None
        self._recording = False
        self._current_frame: CapturedFrame | None = None
        self._last_prompt: str = ""
        self._last_result: SkyfallRunResult | None = None
        self._current_history_note: SavedNoteResult | None = None
        self._last_prune_ts: float | None = None
        self._last_prune_sig: tuple[Path, int] | None = None
        self._conversation_history: list[dict[str, str]] = []
        self._pending_actions: dict[str, ProposedAction] = {}
        self._op_lock = asyncio.Lock()
        self._recorder = HoldToTalkRecorder(on_level=self._emit_audio_level_threadsafe)

    @property
    def is_active(self) -> bool:
        return self.state != "idle"

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._schedule_history_prune()

    def _schedule_history_prune(self) -> None:
        if not self.config.auto_save_history or self.config.history_retention_days <= 0:
            return
        history_dir = self.config.resolved_history_dir
        assets_dir = self.config.assets_dir
        days = self.config.history_retention_days
        sig = (history_dir, days)
        now = time.monotonic()
        if (
            self._last_prune_ts is not None
            and self._last_prune_sig == sig
            and (now - self._last_prune_ts) < 86400
        ):
            return
        self._last_prune_ts = now
        self._last_prune_sig = sig

        def _prune() -> None:
            try:
                prune_old_history(history_dir, assets_dir=assets_dir, retention_days=days)
            except Exception as exc:
                print(f"[Skyfall History] Erro ao limpar histórico antigo: {exc}")

        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self._spawn_task(asyncio.to_thread(_prune)))

    def _read_dotenv_mtime(self) -> float | None:
        path = SkyfallConfig.resolve_dotenv_path(self._env_file)
        try:
            return path.stat().st_mtime if path.is_file() else None
        except OSError:
            return None

    def _sync_dotenv_mtime(self) -> None:
        self._dotenv_mtime = self._read_dotenv_mtime()

    def notify_dotenv_synced(self) -> None:
        """Thread-safe mtime refresh after an external component (e.g. tray) updates `.env`."""
        if not self.watch_env:
            return
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._sync_dotenv_mtime)
        else:
            self._sync_dotenv_mtime()

    def _persist_env_setting(self, key: str, value: str) -> None:
        if not self.watch_env:
            return
        try:
            SkyfallConfig.update_dotenv_keys({key: value}, env_file=self._env_file)
            self._sync_dotenv_mtime()
        except OSError:
            pass

    def _reload_config_if_changed(self) -> None:
        if not self.watch_env:
            return
        current_mtime = self._read_dotenv_mtime()
        if current_mtime is None or current_mtime == self._dotenv_mtime:
            return
        try:
            fresh = SkyfallConfig.load(self._env_file)
        except Exception:
            return
        old = self.config
        self.config = fresh
        self._dotenv_mtime = current_mtime
        if fresh.routing_mode != old.routing_mode:
            self.routing_mode = fresh.routing_mode
        if fresh.action_mode != old.action_mode:
            self.action_mode = fresh.action_mode
        if fresh.capture_target != old.capture_target:
            self.capture_target = fresh.capture_target
        if fresh.ollama_temperature != old.ollama_temperature:
            self.ollama_temperature = fresh.ollama_temperature
        if self.on_mode_sync is not None:
            self.on_mode_sync(self.routing_mode, self.action_mode, self.capture_target)

    def _spawn_task(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _set_state(self, new_state: HudState) -> None:
        self.state = new_state
        if new_state == "idle":
            self._last_state_payload = None
        if self.on_state_change is not None:
            try:
                self.on_state_change(new_state)
            except Exception:
                pass

    def _emit_audio_level_threadsafe(self, level: float) -> None:
        if self._loop is None or not self._recording:
            return

        async def _send_level(lvl: float = level) -> None:
            if not self._recording:
                return
            await self._broadcast({"type": "audio_level", "level": round(lvl, 3)})

        self._loop.call_soon_threadsafe(lambda: self._spawn_task(_send_level()))

    async def _broadcast_state(self, payload: dict[str, Any]) -> None:
        if payload.get("state") == "idle":
            self._last_state_payload = None
        else:
            self._last_state_payload = payload
        await self._broadcast(payload)

    async def _broadcast(self, payload: dict[str, Any]) -> None:
        if not self._clients:
            return
        raw = json.dumps(payload, ensure_ascii=False)
        stale: list[ServerConnection] = []
        for ws in list(self._clients):
            try:
                await ws.send(raw)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._clients.discard(ws)

    def schedule_voice_toggle(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self._spawn_task(self.trigger_voice_toggle()))

    def schedule_text_prompt(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self._spawn_task(self.trigger_text_prompt()))

    def schedule_cancel(self) -> None:
        if self._loop is not None and self.is_active:
            self._loop.call_soon_threadsafe(lambda: self._spawn_task(self.cancel()))

    def schedule_show_last_result(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self._spawn_task(self.bring_to_front()))

    async def bring_to_front(self) -> None:
        async with self._op_lock:
            if self.state == "idle" or self._last_state_payload is None:
                return
            if self.on_before_focus_hud is not None:
                self.on_before_focus_hud()
            await self._broadcast({"type": "bring_to_front"})

    async def _capture_silently(self) -> CapturedFrame | None:
        """Hide HUD before capturing so Skyfall never appears in its own screenshot."""
        if self.state != "idle":
            self._hidden_ack_event = asyncio.Event()
            self._set_state("idle")
            await self._broadcast_state({"type": "state", "state": "idle"})
            if self._clients:
                try:
                    await asyncio.wait_for(self._hidden_ack_event.wait(), timeout=0.25)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(0.05)

        # Guard against DWM/shell still showing the HUD or tray overflow popup for a moment
        for _ in range(12):
            if not await asyncio.to_thread(is_foreground_transient):
                break
            await asyncio.sleep(0.025)

        try:
            if self.capture_target != self.config.capture_target:
                return await asyncio.to_thread(capture_frame, self.config, target=self.capture_target)
            return await asyncio.to_thread(capture_frame, self.config)
        except PrivacyBlockedError as exc:
            self._set_state("privacy_blocked")
            await self._broadcast_state(
                {
                    "type": "state",
                    "state": "privacy_blocked",
                    "message": str(exc),
                }
            )
            return None
        except Exception as exc:
            self._set_state("error")
            await self._broadcast_state({"type": "state", "state": "error", "message": str(exc)})
            return None

    async def _cancel_locked(self) -> None:
        self._turn_seq += 1
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._cancel_event = None
        if self._recording:
            try:
                self._recorder.stop()
            except Exception:
                pass
            self._recording = False
        self._current_frame = None
        self._last_result = None
        self._current_history_note = None
        self._conversation_history.clear()
        self._pending_actions.clear()
        self._set_state("idle")
        await self._broadcast_state({"type": "state", "state": "idle"})

    async def cancel(self) -> None:
        """Immediately abort active recording or in-flight analysis and collapse to idle."""
        async with self._op_lock:
            await self._cancel_locked()

    async def trigger_voice_toggle(self) -> None:
        """1st press captures screen & starts mic; 2nd press stops mic & runs VLM."""
        async with self._op_lock:
            self._reload_config_if_changed()
            if self._recording:
                wav_bytes = self._recorder.stop()
                self._recording = False
                frame = self._current_frame
                if frame is None:
                    await self._cancel_locked()
                    return
                await self._start_turn_analysis(prompt="", audio_wav=wav_bytes, frame=frame)
                return

            self._turn_seq += 1
            self._current_frame = None
            self._last_result = None
            self._current_history_note = None
            self._conversation_history.clear()
            self._pending_actions.clear()
            frame = await self._capture_silently()
            if frame is None:
                return

            try:
                self._recorder.start()
            except Exception as exc:
                self._set_state("error")
                await self._broadcast_state(
                    {"type": "state", "state": "error", "message": f"Erro no microfone: {exc}"}
                )
                return

            self._current_frame = frame
            self._recording = True
            self._set_state("listening")
            await self._broadcast_state(
                {
                    "type": "state",
                    "state": "listening",
                    "active_window": frame.active_window or "Desktop",
                    "process_name": frame.process_name or "-",
                    "routing_mode": self.routing_mode,
                    "action_mode": self.action_mode,
                }
            )

    async def trigger_text_prompt(self) -> None:
        """Capture screen silently and open the compact text-input bubble."""
        async with self._op_lock:
            self._reload_config_if_changed()
            if self._recording:
                try:
                    self._recorder.stop()
                except Exception:
                    pass
                self._recording = False
            self._turn_seq += 1
            self._current_frame = None
            self._last_result = None
            self._current_history_note = None
            self._conversation_history.clear()
            self._pending_actions.clear()
            frame = await self._capture_silently()
            if frame is None:
                return

            self._current_frame = frame
            if self.on_before_focus_hud is not None:
                self.on_before_focus_hud()
            self._set_state("text_input")
            await self._broadcast_state(
                {
                    "type": "state",
                    "state": "text_input",
                    "active_window": frame.active_window or "Desktop",
                    "process_name": frame.process_name or "-",
                    "routing_mode": self.routing_mode,
                    "action_mode": self.action_mode,
                }
            )

    async def _start_turn_analysis(
        self,
        *,
        prompt: str,
        audio_wav: bytes | None,
        frame: CapturedFrame,
        force_save_note: bool = False,
        history: list[dict[str, str]] | None = None,
    ) -> None:
        turn_id = self._turn_seq
        cfg = self.config.model_copy(update={"ollama_temperature": self.ollama_temperature})
        existing_history = self._current_history_note
        routing_mode = self.routing_mode
        action_mode = self.action_mode
        if self._cancel_event is not None:
            self._cancel_event.set()
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        self._last_prompt = prompt
        self._set_state("analyzing")
        await self._broadcast_state(
            {
                "type": "state",
                "state": "analyzing",
                "active_window": frame.active_window or "Desktop",
                "process_name": frame.process_name or "-",
                "prompt": prompt,
                "provider": "gemini" if routing_mode == "cloud" else "ollama",
                "model": cfg.gemini_model if routing_mode == "cloud" else cfg.ollama_model,
            }
        )

        event_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _drain_events() -> None:
            while True:
                item = await event_queue.get()
                if item is None:
                    return
                if turn_id != self._turn_seq or self.state != "analyzing":
                    continue
                if item.get("type") == "state":
                    await self._broadcast_state(item)
                else:
                    await self._broadcast(item)

        drain_task = self._spawn_task(_drain_events())

        def _enqueue_from_worker(payload: dict[str, Any]) -> None:
            if self._loop is None or turn_id != self._turn_seq or cancel_event.is_set():
                return
            self._loop.call_soon_threadsafe(event_queue.put_nowait, payload)

        def _on_transcribed(text: str) -> None:
            _enqueue_from_worker({"type": "transcribed", "text": text})

        def _on_thinking(active: bool) -> None:
            _enqueue_from_worker({"type": "thinking", "active": active})

        def _on_thinking_chunk(delta: str) -> None:
            _enqueue_from_worker({"type": "thinking_chunk", "delta": delta})

        def _on_chunk(delta: str) -> None:
            _enqueue_from_worker({"type": "stream_chunk", "delta": delta})

        def _on_escalate(cloud_model: str) -> None:
            _enqueue_from_worker(
                {
                    "type": "state",
                    "state": "analyzing",
                    "active_window": frame.active_window or "Desktop",
                    "process_name": frame.process_name or "-",
                    "prompt": prompt,
                    "provider": "gemini",
                    "model": cloud_model,
                }
            )

        async def _worker() -> None:
            try:
                res = await asyncio.to_thread(
                    run_visual_turn,
                    prompt,
                    cfg,
                    audio_wav=audio_wav,
                    force_save_note=force_save_note,
                    mode_override=routing_mode,
                    action_mode_override=action_mode,
                    emergency_stop=self.emergency_stop,
                    frame=frame,
                    defer_confirm_actions=True,
                    conversation_history=history if history else None,
                    on_transcribed=_on_transcribed,
                    on_thinking=_on_thinking,
                    on_thinking_chunk=_on_thinking_chunk,
                    on_chunk=_on_chunk,
                    on_escalate=_on_escalate,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                await event_queue.put(None)
                await drain_task
                async with self._op_lock:
                    if turn_id != self._turn_seq or cancel_event.is_set():
                        return
                    self._set_state("error")
                    await self._broadcast_state(
                        {"type": "state", "state": "error", "message": str(exc)}
                    )
                return

            await event_queue.put(None)
            await drain_task
            if turn_id != self._turn_seq or cancel_event.is_set():
                return

            preview_b64 = await asyncio.to_thread(_encode_preview_b64, res.frame)
            if turn_id != self._turn_seq or cancel_event.is_set():
                return

            saved_history = existing_history
            resolved_prompt = (
                res.decision.transcribed_prompt or prompt.strip() or "Comando por voz"
            )
            answer_clean = res.decision.answer.strip()
            has_valid_answer = bool(answer_clean and answer_clean != "(sem resposta)")
            if (
                turn_id == self._turn_seq
                and not cancel_event.is_set()
                and cfg.auto_save_history
                and has_valid_answer
                and (res.saved_note is None or existing_history is not None)
            ):
                try:
                    saved_history = await asyncio.to_thread(
                        save_history_turn,
                        cfg.resolved_history_dir,
                        res.frame,
                        resolved_prompt,
                        res.decision,
                        assets_dir=cfg.assets_dir,
                        existing_note=existing_history,
                    )
                except Exception as hist_exc:
                    print(f"[Skyfall History] Falha ao salvar histórico: {hist_exc}")

            async with self._op_lock:
                if turn_id != self._turn_seq or cancel_event.is_set():
                    return

                self._last_result = res
                self._current_history_note = saved_history
                self._last_prompt = resolved_prompt
                self._schedule_history_prune()
                if has_valid_answer:
                    self._conversation_history.append({"role": "user", "content": self._last_prompt})
                    self._conversation_history.append(
                        {"role": "assistant", "content": res.decision.answer}
                    )
                self._pending_actions = {
                    uuid.uuid4().hex[:8]: act for act in res.pending_actions
                }

                note_payload = (
                    build_note_view(
                        res.saved_note,
                        res.frame,
                        self._last_prompt,
                        res.decision,
                        home_hub_url=cfg.home_hub_url,
                    )
                    if res.saved_note is not None
                    else None
                )

                if self.on_before_focus_hud is not None:
                    self.on_before_focus_hud()
                self._set_state("ready")
                await self._broadcast_state(
                    {
                        "type": "state",
                        "state": "ready",
                        "provider": res.decision.provider,
                        "model": res.decision.model,
                        "escalated_from_local": res.decision.escalated_from_local,
                        "transcribed_prompt": res.decision.transcribed_prompt,
                        "answer": res.decision.answer,
                        "thinking_text": res.decision.thinking_text,
                        "active_window": res.frame.active_window or "Desktop",
                        "process_name": res.frame.process_name or "-",
                        "routing_mode": self.routing_mode,
                        "action_mode": self.action_mode,
                        "screenshot_base64": preview_b64,
                        "note": note_payload,
                        "can_save_note": res.saved_note is None and has_valid_answer,
                        "pending_actions": [
                            {
                                "id": action_id,
                                "type": act.type,
                                "params": act.params,
                                "reason": act.reason,
                            }
                            for action_id, act in self._pending_actions.items()
                        ],
                        "action_results": [
                            {"type": r.action.type, "executed": r.executed, "status": r.status}
                            for r in res.action_results
                        ],
                    }
                )

        self._spawn_task(_worker())

    async def handle_client_message(self, payload: dict[str, Any]) -> None:
        msg_type = str(payload.get("type", ""))

        if msg_type == "hidden_ack":
            if self._hidden_ack_event is not None:
                self._hidden_ack_event.set()
            return

        if msg_type == "cancel":
            await self.cancel()
            return

        if msg_type == "submit_text":
            async with self._op_lock:
                self._reload_config_if_changed()
                prompt = str(payload.get("prompt", "")).strip()
                save_note = bool(payload.get("save_note", False))
                if not prompt:
                    prompt = "Resuma o que está na tela e destaque pontos importantes."
                reusing_text_frame = self.state == "text_input" and self._current_frame is not None
                if not reusing_text_frame:
                    self._conversation_history.clear()
                    self._last_result = None
                    self._current_history_note = None
                    self._pending_actions.clear()
                frame = self._current_frame if reusing_text_frame else await self._capture_silently()
                if frame is None:
                    return
                self._current_frame = frame
                self._turn_seq += 1
                await self._start_turn_analysis(
                    prompt=prompt,
                    audio_wav=None,
                    frame=frame,
                    force_save_note=save_note,
                )
            return

        if msg_type == "followup_text":
            async with self._op_lock:
                self._reload_config_if_changed()
                prompt = str(payload.get("prompt", "")).strip()
                if not prompt or self._current_frame is None:
                    return
                save_note = bool(payload.get("save_note", False))
                self._pending_actions.clear()
                self._turn_seq += 1
                await self._start_turn_analysis(
                    prompt=prompt,
                    audio_wav=None,
                    frame=self._current_frame,
                    force_save_note=save_note,
                    history=list(self._conversation_history),
                )
            return

        if msg_type == "start_voice":
            async with self._op_lock:
                self._reload_config_if_changed()
                if self._recording:
                    return
                self._turn_seq += 1
                if self._cancel_event is not None:
                    self._cancel_event.set()
                reusing_text_frame = self.state == "text_input" and self._current_frame is not None
                self._conversation_history.clear()
                self._last_result = None
                self._current_history_note = None
                self._pending_actions.clear()
                frame = self._current_frame if reusing_text_frame else await self._capture_silently()
                if frame is None:
                    return
                try:
                    self._recorder.start()
                except Exception as exc:
                    self._set_state("error")
                    await self._broadcast_state(
                        {"type": "state", "state": "error", "message": str(exc)}
                    )
                    return
                self._current_frame = frame
                self._recording = True
                self._set_state("listening")
                await self._broadcast_state(
                    {
                        "type": "state",
                        "state": "listening",
                        "active_window": frame.active_window or "Desktop",
                        "process_name": frame.process_name or "-",
                    }
                )
            return

        if msg_type == "stop_voice":
            async with self._op_lock:
                if not self._recording:
                    return
                wav_bytes = self._recorder.stop()
                self._recording = False
                frame = self._current_frame
                if frame is None:
                    await self._cancel_locked()
                    return
                prompt_hint = str(payload.get("prompt", "")).strip()
                await self._start_turn_analysis(prompt=prompt_hint, audio_wav=wav_bytes, frame=frame)
            return

        if msg_type in {"approve_action", "reject_action"}:
            async with self._op_lock:
                action_id = str(payload.get("action_id", ""))
                action = self._pending_actions.pop(action_id, None)
                frame = self._current_frame
                if action is None or frame is None:
                    return
                if msg_type == "reject_action":
                    await self._broadcast(
                        {
                            "type": "action_update",
                            "action_id": action_id,
                            "executed": False,
                            "status": "declined_by_user",
                        }
                    )
                    return

                results = await asyncio.to_thread(
                    execute_actions,
                    [action],
                    frame,
                    self.config,
                    action_mode_override="live",
                    emergency_stop=self.emergency_stop,
                )
                res = results[0]
                await self._broadcast(
                    {
                        "type": "action_update",
                        "action_id": action_id,
                        "executed": res.executed,
                        "status": res.status,
                    }
                )
            return

        if msg_type == "save_note":
            async with self._op_lock:
                if self._last_result is None or self._last_result.saved_note is not None:
                    return
                res = self._last_result
                ans = res.decision.answer.strip()
                if not ans or ans == "(sem resposta)":
                    return
                saved = await asyncio.to_thread(
                    save_secretary_note,
                    self.config.notes_dir,
                    res.frame,
                    self._last_prompt,
                    res.decision,
                    assets_dir=self.config.assets_dir,
                )
                self._last_result = SkyfallRunResult(
                    frame=res.frame,
                    decision=res.decision,
                    saved_note=saved,
                    action_results=res.action_results,
                    pending_actions=res.pending_actions,
                )
                note_payload = build_note_view(
                    saved,
                    res.frame,
                    self._last_prompt,
                    res.decision,
                    home_hub_url=self.config.home_hub_url,
                )
                if self._last_state_payload is not None and self._last_state_payload.get("state") == "ready":
                    self._last_state_payload["note"] = note_payload
                    self._last_state_payload["can_save_note"] = False
                await self._broadcast({"type": "note_saved", "note": note_payload})
            return

        if msg_type == "copy_text":
            text = str(payload.get("text", ""))
            if text and IS_WINDOWS:
                await asyncio.to_thread(copy_to_clipboard, text)
            return

        if msg_type == "open_home_hub":
            base_hub = self.config.home_hub_url.rstrip("/")
            if not base_hub or not _is_safe_http_url(base_hub):
                return
            requested = str(payload.get("url", "")).strip()
            target = (
                requested
                if requested and requested.startswith(base_hub) and _is_safe_http_url(requested)
                else base_hub
            )
            await asyncio.to_thread(webbrowser.open, target)
            return

        if msg_type == "open_notes_dir":
            self.config.notes_dir.mkdir(parents=True, exist_ok=True)
            if IS_WINDOWS:
                os.startfile(str(self.config.notes_dir.resolve()))  # type: ignore[attr-defined]
            return

        if msg_type == "set_routing_mode":
            mode = str(payload.get("mode", ""))
            if mode in {"auto", "local", "cloud"}:
                self.routing_mode = mode  # type: ignore[assignment]
                self._persist_env_setting("SKYFALL_ROUTING_MODE", mode)
                if self.on_mode_sync is not None:
                    self.on_mode_sync(self.routing_mode, self.action_mode, self.capture_target)
            return

        if msg_type == "set_action_mode":
            mode = str(payload.get("mode", ""))
            if mode in {"off", "confirm", "live"}:
                self.action_mode = mode  # type: ignore[assignment]
                self._persist_env_setting("SKYFALL_ACTION_MODE", mode)
                if self.on_mode_sync is not None:
                    self.on_mode_sync(self.routing_mode, self.action_mode, self.capture_target)
            return

        if msg_type == "set_capture_target":
            target = str(payload.get("target", ""))
            if target in {"screen", "window"}:
                self.capture_target = target  # type: ignore[assignment]
                self._persist_env_setting("SKYFALL_CAPTURE_TARGET", target)
                if self.on_mode_sync is not None:
                    self.on_mode_sync(self.routing_mode, self.action_mode, self.capture_target)
            return

        if msg_type == "set_temperature":
            try:
                temp = float(payload.get("temperature"))
            except (TypeError, ValueError):
                return
            if 0.0 <= temp <= 2.0:
                self.ollama_temperature = temp
                self._persist_env_setting("SKYFALL_OLLAMA_TEMPERATURE", f"{temp:g}")
                if self.on_mode_sync is not None:
                    self.on_mode_sync(self.routing_mode, self.action_mode, self.capture_target)
            return

        if msg_type == "quit" and self.on_quit_request is not None:
            self.on_quit_request()

    async def ws_handler(self, websocket: ServerConnection) -> None:
        """Authenticate and handle one Flutter HUD WebSocket connection."""
        req = getattr(websocket, "request", None)
        origin = req.headers.get("Origin") if req is not None else None
        if origin:
            await websocket.close(code=4001, reason="origin_not_allowed")
            return

        try:
            raw_auth = await asyncio.wait_for(websocket.recv(), timeout=5.0)
            auth_payload = json.loads(raw_auth) if isinstance(raw_auth, str) else None
        except Exception:
            await websocket.close(code=4001, reason="auth_timeout")
            return

        if not isinstance(auth_payload, dict):
            await websocket.close(code=4001, reason="unauthorized")
            return

        token_val = auth_payload.get("token")
        if (
            auth_payload.get("type") != "auth"
            or not isinstance(token_val, str)
            or not secrets.compare_digest(token_val, self.token)
        ):
            await websocket.close(code=4001, reason="unauthorized")
            return

        self._clients.add(websocket)
        try:
            await websocket.send(
                json.dumps(
                    {
                        "type": "hello",
                        "state": self.state,
                        "routing_mode": self.routing_mode,
                        "action_mode": self.action_mode,
                        "capture_target": self.capture_target,
                        "hotkey": self.config.hotkey,
                        "voice_hotkey": self.config.voice_hotkey,
                        "home_hub_configured": bool(self.config.home_hub_url),
                    }
                )
            )
            if self.state != "idle" and self._last_state_payload is not None:
                await websocket.send(json.dumps(self._last_state_payload, ensure_ascii=False))
            async for message in websocket:
                if not isinstance(message, str):
                    continue
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict):
                    await self.handle_client_message(data)
        finally:
            self._clients.discard(websocket)

    async def shutdown(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        await self._broadcast({"type": "shutdown"})
        for task in list(self._bg_tasks):
            if not task.done():
                task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
        for ws in list(self._clients):
            try:
                await ws.close()
            except Exception:
                pass
        self._clients.clear()


async def run_ui_server(
    controller: SkyfallUiController,
    *,
    host: str = "127.0.0.1",
    port: int | None = None,
    ready_event: Any | None = None,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Run the local WebSocket server until stop_event is set or cancelled."""
    target_port = controller.config.ui_ws_port if port is None else port
    controller.attach_loop(asyncio.get_running_loop())

    async with serve(controller.ws_handler, host, target_port, max_size=8 * 1024 * 1024):
        if ready_event is not None:
            ready_event.set()
        if stop_event is not None:
            await stop_event.wait()
        else:
            await asyncio.Future()
