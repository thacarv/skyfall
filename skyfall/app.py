"""High-level orchestration for Skyfall visual copilot, secretary, and safe actions."""

from __future__ import annotations

from dataclasses import dataclass, field

from skyfall.actions import (
    ActionExecutionResult,
    ConfirmCallback,
    EmergencyStopWatcher,
    execute_actions,
)
from skyfall.capture import CapturedFrame, capture_frame
from skyfall.config import ActionMode, CaptureTarget, RoutingMode, SkyfallConfig
from skyfall.notes import SavedNoteResult, save_secretary_note
from skyfall.router import SkyfallDecision, route_visual_query


@dataclass(frozen=True)
class SkyfallRunResult:
    """Complete outcome of one Skyfall capture-analyze-act cycle."""

    frame: CapturedFrame
    decision: SkyfallDecision
    saved_note: SavedNoteResult | None = None
    action_results: list[ActionExecutionResult] = field(default_factory=list)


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
) -> SkyfallRunResult:
    """Execute one on-demand Skyfall turn: capture -> route VLM -> save note -> safe actions."""
    captured = frame or capture_frame(config, target=target_override)
    decision = route_visual_query(
        captured,
        prompt,
        config,
        mode_override=mode_override,
        audio_wav=audio_wav,
    )

    note_prompt = decision.transcribed_prompt or prompt.strip() or "Comando por voz"
    saved_note: SavedNoteResult | None = None
    if force_save_note or decision.should_save_note:
        saved_note = save_secretary_note(
            config.notes_dir,
            captured,
            note_prompt,
            decision,
            assets_dir=config.assets_dir,
        )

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
    )
