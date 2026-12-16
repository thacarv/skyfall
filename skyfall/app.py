"""High-level orchestration for Skyfall visual copilot, secretary, and safe actions."""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
from typing import Any, Callable

from skyfall.actions import (
    ActionExecutionResult,
    ConfirmCallback,
    EmergencyStopWatcher,
    evaluate_actions,
    execute_actions,
)
from skyfall.capture import CapturedFrame, capture_frame
from skyfall.config import ActionMode, CaptureTarget, RoutingMode, SkyfallConfig
from skyfall.notes import SavedNoteResult, save_secretary_note
from skyfall.router import ProposedAction, SkyfallDecision, route_visual_query


@dataclass(frozen=True)
class SkyfallRunResult:
    """Complete outcome of one Skyfall capture-analyze-act cycle."""

    frame: CapturedFrame
    decision: SkyfallDecision
    saved_note: SavedNoteResult | None = None
    action_results: list[ActionExecutionResult] = field(default_factory=list)
    pending_actions: list[ProposedAction] = field(default_factory=list)


def run_visual_turn(
    prompt: str,
    config: SkyfallConfig,
    *,
    audio_wav: bytes | None = None,
    force_save_note: bool = False,
    mode_override: RoutingMode | None = None,
    target_override: CaptureTarget | None = None,
    action_mode_override: ActionMode | None = None,
    confirm_cb: ConfirmCallback | None = None,
    emergency_stop: EmergencyStopWatcher | None = None,
    frame: CapturedFrame | None = None,
    defer_confirm_actions: bool = False,
    conversation_history: list[dict[str, str]] | None = None,
    on_transcribed: Callable[[str], None] | None = None,
    on_thinking: Callable[[bool], None] | None = None,
    on_thinking_chunk: Callable[[str], None] | None = None,
    on_chunk: Callable[[str], None] | None = None,
    on_escalate: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> SkyfallRunResult:
    """Execute one on-demand Skyfall turn: capture -> route VLM -> save note -> safe actions."""
    captured = frame or capture_frame(config, target=target_override)
    route_kwargs: dict[str, Any] = {
        "mode_override": mode_override,
        "audio_wav": audio_wav,
    }
    if conversation_history is not None:
        route_kwargs["conversation_history"] = conversation_history
    if on_transcribed is not None:
        route_kwargs["on_transcribed"] = on_transcribed
    if on_thinking is not None:
        route_kwargs["on_thinking"] = on_thinking
    if on_thinking_chunk is not None:
        route_kwargs["on_thinking_chunk"] = on_thinking_chunk
    if on_chunk is not None:
        route_kwargs["on_chunk"] = on_chunk
    if on_escalate is not None:
        route_kwargs["on_escalate"] = on_escalate
    if cancel_event is not None:
        route_kwargs["cancel_event"] = cancel_event

    decision = route_visual_query(captured, prompt, config, **route_kwargs)

    note_prompt = decision.transcribed_prompt or prompt.strip() or "Comando por voz"
    has_valid_answer = bool(decision.answer.strip() and decision.answer.strip() != "(sem resposta)")
    saved_note: SavedNoteResult | None = None
    if (force_save_note and (has_valid_answer or decision.note is not None)) or (
        decision.should_save_note and has_valid_answer
    ):
        saved_note = save_secretary_note(
            config.notes_dir,
            captured,
            note_prompt,
            decision,
            assets_dir=config.assets_dir,
        )

    effective_action_mode = action_mode_override or config.action_mode
    pending_actions: list[ProposedAction] = []
    if defer_confirm_actions and effective_action_mode == "confirm":
        pending_actions, action_results = evaluate_actions(
            decision.actions,
            config,
            action_mode_override=action_mode_override,
            emergency_stop=emergency_stop,
        )
    else:
        action_results = execute_actions(
            decision.actions,
            captured,
            config,
            action_mode_override=action_mode_override,
            confirm_cb=confirm_cb,
            emergency_stop=emergency_stop,
        )

    return SkyfallRunResult(
        frame=captured,
        decision=decision,
        saved_note=saved_note,
        action_results=action_results,
        pending_actions=pending_actions,
    )
