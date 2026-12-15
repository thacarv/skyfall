"""Tests for action safety gates, coordinate mapping, and WebSocket bridge."""

import io
import json
from pathlib import Path

from PIL import Image

from skyfall import actions, bridge
from skyfall.capture import CapturedFrame
from skyfall.config import SkyfallConfig
from skyfall.privacy import PrivacyBlockedError
from skyfall.router import ProposedAction


def _frame(origin=(100, 50), width=1920, height=1080) -> CapturedFrame:
    img = Image.new("RGB", (64, 36), color=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return CapturedFrame(
        png_bytes=buf.getvalue(),
        original_width=width,
        original_height=height,
        active_window="Editor",
        process_name="Code.exe",
        capture_origin=origin,
    )


def test_normalized_coords_map_to_physical_monitor_offset() -> None:
    frame = _frame(origin=(1920, 0), width=1920, height=1080)
    x, y = actions.normalized_to_screen_coords(500, 500, frame)
    assert x == 1920 + 960
    assert y == 540


def test_ui_actions_blocked_when_allow_ui_actions_false() -> None:
    cfg = SkyfallConfig(action_mode="live", allow_ui_actions=False)
    proposed = [ProposedAction(type="click", params={"x": 500, "y": 500}, reason="test")]
    res = actions.execute_actions(proposed, _frame(), cfg)
    assert len(res) == 1
    assert res[0].executed is False
    assert res[0].status == "blocked:ui_actions_disabled"


def test_confirm_mode_respects_user_decline(monkeypatch) -> None:
    cfg = SkyfallConfig(action_mode="confirm", allow_ui_actions=True)
    proposed = [ProposedAction(type="open_url", params={"url": "https://example.com"})]
    res = actions.execute_actions(proposed, _frame(), cfg, confirm_cb=lambda _a: False)
    assert res[0].executed is False
    assert res[0].status == "declined_by_user"


def test_open_url_rejects_non_http_schemes() -> None:
    cfg = SkyfallConfig(action_mode="live")
    proposed = [ProposedAction(type="open_url", params={"url": "file:///C:/Windows/System32/cmd.exe"})]
    res = actions.execute_actions(proposed, _frame(), cfg)
    assert res[0].executed is False
    assert res[0].status.startswith("error:")


def test_open_path_blocks_paths_outside_allowed_roots(tmp_path: Path) -> None:
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("nope", encoding="utf-8")

    cfg = SkyfallConfig(action_mode="live", allowed_open_paths=[notes_dir])
    proposed = [ProposedAction(type="open_path", params={"path": str(secret)})]
    res = actions.execute_actions(proposed, _frame(), cfg)
    assert res[0].executed is False
    assert res[0].status.startswith("error:")


def test_emergency_stop_halts_actions() -> None:
    cfg = SkyfallConfig(action_mode="live", allow_ui_actions=True)
    stop = actions.EmergencyStopWatcher()
    stop.trigger()
    proposed = [ProposedAction(type="copy_to_clipboard", params={"text": "hi"})]
    res = actions.execute_actions(proposed, _frame(), cfg, emergency_stop=stop)
    assert res[0].executed is False
    assert res[0].status == "halted:emergency_stop"


def test_bridge_handles_ping_and_privacy_block(monkeypatch) -> None:
    cfg = SkyfallConfig()
    pong = bridge.handle_bridge_request(json.dumps({"type": "ping", "request_id": "1"}), cfg)
    assert pong == {"type": "pong", "request_id": "1"}

    def blocked_capture(config, target=None):
        raise PrivacyBlockedError("Janela bloqueada")

    monkeypatch.setattr(bridge, "capture_frame", blocked_capture)
    res = bridge.handle_bridge_request(
        json.dumps({"type": "request_screenshot", "request_id": "2"}), cfg
    )
    assert res["type"] == "privacy_blocked"
    assert res["request_id"] == "2"
