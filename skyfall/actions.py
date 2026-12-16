"""Safe Windows action executor with 3-tier safety gates and double-Esc kill switch."""

from __future__ import annotations

import os
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from pynput import keyboard

from skyfall.capture import CapturedFrame
from skyfall.config import ActionMode, SkyfallConfig
from skyfall.router import ProposedAction
from skyfall.win32_utils import (
    IS_WINDOWS,
    copy_to_clipboard,
    send_click,
    send_hotkey,
    send_scroll,
    send_text,
)

SAFE_TOOL_ACTIONS = {"copy_to_clipboard", "open_url", "open_path"}
UI_ACTIONS = {"click", "scroll", "type_text", "hotkey"}

ConfirmCallback = Callable[[ProposedAction], bool]


@dataclass(frozen=True)
class ActionExecutionResult:
    """Outcome of attempting one proposed computer action."""

    action: ProposedAction
    executed: bool
    status: str


class EmergencyStopWatcher:
    """Listens for Esc pressed twice within 1 second to halt live UI actions."""

    def __init__(
        self,
        window_seconds: float = 1.0,
        on_double_esc: Callable[[], None] | None = None,
    ) -> None:
        self.window_seconds = window_seconds
        self.on_double_esc = on_double_esc
        self._triggered = threading.Event()
        self._last_esc = 0.0
        self._listener: keyboard.Listener | None = None

    @property
    def triggered(self) -> bool:
        return self._triggered.is_set()

    def trigger(self) -> None:
        self._triggered.set()

    def reset(self) -> None:
        self._triggered.clear()
        self._last_esc = 0.0

    def _on_press(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        if key == keyboard.Key.esc:
            now = time.monotonic()
            if now - self._last_esc <= self.window_seconds:
                self._triggered.set()
                if self.on_double_esc is not None:
                    try:
                        self.on_double_esc()
                    except Exception:
                        pass
            self._last_esc = now

    def start(self) -> None:
        if self._listener is not None:
            return
        self._listener = keyboard.Listener(on_press=self._on_press)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None


def _is_safe_http_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _is_allowed_path(target: Path, allowed_roots: list[Path]) -> bool:
    try:
        resolved = target.resolve()
    except OSError:
        return False
    for root in allowed_roots:
        try:
            root_resolved = root.resolve()
            if resolved == root_resolved or root_resolved in resolved.parents:
                return True
        except OSError:
            continue
    return False


def normalized_to_screen_coords(
    norm_x: float,
    norm_y: float,
    frame: CapturedFrame,
) -> tuple[int, int]:
    """Map normalized [0..1000] VLM coordinates to physical Windows screen coordinates."""
    clamped_x = max(0.0, min(1000.0, float(norm_x)))
    clamped_y = max(0.0, min(1000.0, float(norm_y)))
    origin_x, origin_y = frame.capture_origin
    px = origin_x + int(round((clamped_x / 1000.0) * max(1, frame.original_width - 1)))
    py = origin_y + int(round((clamped_y / 1000.0) * max(1, frame.original_height - 1)))
    return px, py


def _default_cli_confirm(action: ProposedAction) -> bool:
    answer = input(
        f"[Skyfall] Confirmar ação '{action.type}' {action.params} "
        f"({action.reason or 'sem motivo'})? [s/N]: "
    )
    return answer.strip().lower() in {"s", "sim", "y", "yes"}


def check_action_gate(
    action: ProposedAction,
    mode: ActionMode,
    config: SkyfallConfig,
    emergency_stop: EmergencyStopWatcher | None = None,
) -> ActionExecutionResult | None:
    """Return a blocked ActionExecutionResult if safety gates forbid execution, else None."""
    if mode == "off":
        return ActionExecutionResult(action=action, executed=False, status="blocked:action_mode_off")
    if emergency_stop is not None and emergency_stop.triggered:
        return ActionExecutionResult(action=action, executed=False, status="halted:emergency_stop")
    if action.type in UI_ACTIONS and not config.allow_ui_actions:
        return ActionExecutionResult(
            action=action,
            executed=False,
            status="blocked:ui_actions_disabled",
        )
    return None


def evaluate_actions(
    actions: list[ProposedAction],
    config: SkyfallConfig,
    action_mode_override: ActionMode | None = None,
    emergency_stop: EmergencyStopWatcher | None = None,
) -> tuple[list[ProposedAction], list[ActionExecutionResult]]:
    """Split proposed actions into eligible (pending/executable) vs. blocked results."""
    mode = action_mode_override or config.action_mode
    eligible: list[ProposedAction] = []
    blocked: list[ActionExecutionResult] = []
    for action in actions:
        gate_result = check_action_gate(action, mode, config, emergency_stop=emergency_stop)
        if gate_result is not None:
            blocked.append(gate_result)
        else:
            eligible.append(action)
    return eligible, blocked


def execute_actions(
    actions: list[ProposedAction],
    frame: CapturedFrame,
    config: SkyfallConfig,
    action_mode_override: ActionMode | None = None,
    confirm_cb: ConfirmCallback | None = None,
    emergency_stop: EmergencyStopWatcher | None = None,
) -> list[ActionExecutionResult]:
    """Execute or gate proposed actions according to safety configuration."""
    mode = action_mode_override or config.action_mode
    if not actions:
        return []

    if mode == "off":
        return [
            ActionExecutionResult(action=a, executed=False, status="blocked:action_mode_off")
            for a in actions
        ]

    confirmer = confirm_cb or _default_cli_confirm
    results: list[ActionExecutionResult] = []

    for action in actions:
        gate_result = check_action_gate(action, mode, config, emergency_stop=emergency_stop)
        if gate_result is not None:
            results.append(gate_result)
            continue

        if mode == "confirm" and not confirmer(action):
            results.append(
                ActionExecutionResult(action=action, executed=False, status="declined_by_user")
            )
            continue

        try:
            status = _run_single_action(action, frame, config)
            results.append(ActionExecutionResult(action=action, executed=True, status=status))
        except Exception as exc:
            results.append(
                ActionExecutionResult(action=action, executed=False, status=f"error:{exc}")
            )

    return results


def _run_single_action(
    action: ProposedAction,
    frame: CapturedFrame,
    config: SkyfallConfig,
) -> str:
    params = action.params

    if action.type == "copy_to_clipboard":
        text = str(params.get("text", ""))
        copy_to_clipboard(text)
        return "ok:copied_to_clipboard"

    if action.type == "open_url":
        url = str(params.get("url", ""))
        if not _is_safe_http_url(url):
            raise ValueError(f"URL bloqueada por segurança: {url!r}")
        webbrowser.open(url)
        return f"ok:opened_url:{url}"

    if action.type == "open_path":
        raw_path = str(params.get("path", ""))
        target = Path(raw_path)
        if not _is_allowed_path(target, config.allowed_open_paths):
            raise ValueError(f"Caminho fora de SKYFALL_ALLOWED_OPEN_PATHS: {raw_path!r}")
        if IS_WINDOWS:
            os.startfile(str(target.resolve()))  # type: ignore[attr-defined]
        return f"ok:opened_path:{target}"

    if action.type == "click":
        x, y = normalized_to_screen_coords(params.get("x", 0), params.get("y", 0), frame)
        button = str(params.get("button", "left"))
        clicks = int(params.get("clicks", 1))
        send_click(x, y, button=button, clicks=clicks)
        return f"ok:clicked:{x},{y}"

    if action.type == "scroll":
        clicks = int(params.get("clicks", -3))
        send_scroll(clicks)
        return f"ok:scrolled:{clicks}"

    if action.type == "type_text":
        text = str(params.get("text", ""))
        send_text(text)
        return "ok:typed_text"

    if action.type == "hotkey":
        keys = params.get("keys") or []
        if not isinstance(keys, list) or not keys:
            raise ValueError("hotkey exige lista não vazia em params.keys")
        send_hotkey([str(k) for k in keys])
        return f"ok:hotkey:{'+'.join(str(k) for k in keys)}"

    raise ValueError(f"Tipo de ação não suportado: {action.type!r}")
