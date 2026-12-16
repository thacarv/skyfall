"""Tests for Skyfall HUD WebSocket controller, audio RMS, deferred actions, and note views."""

import asyncio
import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import websockets
from PIL import Image
from websockets.asyncio.server import serve

from skyfall import actions, audio, ui_server
from skyfall.capture import CapturedFrame
from skyfall.config import SkyfallConfig
from skyfall.notes import build_note_view, save_secretary_note
from skyfall.privacy import PrivacyBlockedError
from skyfall.router import ProposedAction, ProposedNote, SkyfallDecision


def _sample_frame(window: str = "Editor", proc: str = "Code.exe") -> CapturedFrame:
    img = Image.new("RGB", (120, 80), color=(20, 40, 80))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return CapturedFrame(
        png_bytes=buf.getvalue(),
        original_width=1920,
        original_height=1080,
        active_window=window,
        process_name=proc,
        capture_origin=(0, 0),
    )


def test_compute_normalized_rms_bounds() -> None:
    silence = np.zeros((256, 1), dtype="int16")
    loud = np.full((256, 1), 20000, dtype="int16")
    assert audio.compute_normalized_rms(silence) == 0.0
    assert audio.compute_normalized_rms(loud) == 1.0


def test_evaluate_actions_splits_blocked_and_pending() -> None:
    cfg = SkyfallConfig(action_mode="confirm", allow_ui_actions=False)
    proposed = [
        ProposedAction(type="copy_to_clipboard", params={"text": "abc"}, reason="copy"),
        ProposedAction(type="click", params={"x": 10, "y": 20}, reason="click"),
    ]
    pending, blocked = actions.evaluate_actions(proposed, cfg)
    assert [a.type for a in pending] == ["copy_to_clipboard"]
    assert len(blocked) == 1
    assert blocked[0].status == "blocked:ui_actions_disabled"


def test_emergency_stop_only_fires_callback_on_double_esc() -> None:
    from pynput import keyboard

    fired: list[str] = []
    watcher = actions.EmergencyStopWatcher(
        window_seconds=1.0,
        on_double_esc=lambda: fired.append("double"),
    )
    watcher._on_press(keyboard.Key.esc)
    assert watcher.triggered is False
    assert fired == []

    watcher._on_press(keyboard.Key.esc)
    assert watcher.triggered is True
    assert fired == ["double"]


def test_build_note_view_hides_frontmatter_and_preserves_multiline_quote(tmp_path: Path) -> None:
    frame = _sample_frame()
    decision = SkyfallDecision(
        answer="Resumo gerado.",
        should_save_note=True,
        provider="ollama",
        model="qwen3-vl:2b",
        note=ProposedNote(
            title="Nota Teste",
            summary="Conteúdo limpo.",
            tags=["dev"],
            action_items=["Testar"],
        ),
    )
    saved = save_secretary_note(tmp_path, frame, "linha 1\nlinha 2", decision)
    view = build_note_view(
        saved,
        frame,
        "linha 1\nlinha 2",
        decision,
        home_hub_url="http://192.168.0.62:3000",
    )
    assert not view["markdown_body"].startswith("---")
    assert "> **Pedido:** linha 1\n> linha 2" in view["markdown_body"]
    assert view["meta"]["provider"] == "ollama"
    assert view["home_hub_url"].endswith(saved.note_path.name)


def test_ui_server_auth_text_turn_approve_reject_and_hub_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = SkyfallConfig(
        notes_dir=tmp_path / "notes",
        action_mode="confirm",
        home_hub_url="http://192.168.0.62:3000",
    )
    copied: list[str] = []
    opened_urls: list[str] = []
    monkeypatch.setattr(ui_server, "capture_frame", lambda _cfg: _sample_frame())
    monkeypatch.setattr(actions, "copy_to_clipboard", lambda txt: copied.append(txt))
    monkeypatch.setattr(ui_server.webbrowser, "open", lambda url: opened_urls.append(url))

    def fake_route(frame, prompt, config, mode_override=None, audio_wav=None, **kwargs):
        del frame, config, mode_override, audio_wav
        if kwargs.get("on_chunk"):
            kwargs["on_chunk"](f"Analisado: {prompt}")
        return SkyfallDecision(
            answer=f"Analisado: {prompt}",
            should_save_note=False,
            provider="ollama",
            model="qwen3-vl:2b",
            actions=[
                ProposedAction(
                    type="copy_to_clipboard",
                    params={"text": "hello-skyfall"},
                    reason="copiar texto",
                ),
                ProposedAction(
                    type="open_url",
                    params={"url": "https://example.com"},
                    reason="abrir link",
                ),
            ],
        )

    monkeypatch.setattr("skyfall.app.route_visual_query", fake_route)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(cfg, token="secret-tok")
        ctrl.attach_loop(asyncio.get_running_loop())

        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            uri = f"ws://127.0.0.1:{port}"

            # Non-dict JSON auth payload is rejected cleanly without crashing
            async with websockets.connect(uri) as non_dict_ws:
                await non_dict_ws.send("[]")
                with pytest.raises(websockets.ConnectionClosed):
                    await non_dict_ws.recv()

            # Unauthorized token is rejected
            async with websockets.connect(uri) as bad_ws:
                await bad_ws.send(json.dumps({"type": "auth", "token": "wrong"}))
                with pytest.raises(websockets.ConnectionClosed):
                    await bad_ws.recv()

            # Browser Origin header is rejected (CSWSH defense)
            async with websockets.connect(uri, origin="https://evil.example") as origin_ws:
                with pytest.raises(websockets.ConnectionClosed):
                    await origin_ws.recv()

            async with websockets.connect(uri) as ws:
                await ws.send(json.dumps({"type": "auth", "token": "secret-tok"}))
                hello = json.loads(await ws.recv())
                assert hello["type"] == "hello"
                assert hello["state"] == "idle"

                await ctrl.trigger_text_prompt()
                text_state = json.loads(await ws.recv())
                assert text_state["state"] == "text_input"

                await ws.send(json.dumps({"type": "submit_text", "prompt": "Explique"}))
                analyzing = json.loads(await ws.recv())
                assert analyzing["state"] == "analyzing"

                stream_msg = json.loads(await ws.recv())
                assert stream_msg["type"] == "stream_chunk"
                assert stream_msg["delta"] == "Analisado: Explique"

                ready = json.loads(await ws.recv())
                assert ready["state"] == "ready"
                assert ready["answer"] == "Analisado: Explique"
                assert ready["can_save_note"] is True
                assert len(ready["pending_actions"]) == 2
                approve_id = ready["pending_actions"][0]["id"]
                reject_id = ready["pending_actions"][1]["id"]

                await ws.send(json.dumps({"type": "approve_action", "action_id": approve_id}))
                action_update = json.loads(await ws.recv())
                assert action_update["executed"] is True
                assert copied == ["hello-skyfall"]

                await ws.send(json.dumps({"type": "reject_action", "action_id": reject_id}))
                reject_update = json.loads(await ws.recv())
                assert reject_update["executed"] is False
                assert reject_update["status"] == "declined_by_user"

                await ws.send(json.dumps({"type": "save_note"}))
                note_saved = json.loads(await ws.recv())
                assert note_saved["type"] == "note_saved"
                assert Path(note_saved["note"]["note_path"]).is_file()

                # Arbitrary URL outside home_hub_url falls back to configured base URL
                await ws.send(json.dumps({"type": "open_home_hub", "url": "https://evil.test/steal"}))
                await asyncio.sleep(0.05)
                assert opened_urls == ["http://192.168.0.62:3000"]

                # Reconnecting mid-state replays current state snapshot after hello
                async with websockets.connect(uri) as ws2:
                    await ws2.send(json.dumps({"type": "auth", "token": "secret-tok"}))
                    hello2 = json.loads(await ws2.recv())
                    assert hello2["state"] == "ready"
                    replayed = json.loads(await ws2.recv())
                    assert replayed["state"] == "ready"
                    assert replayed["note"] is not None

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_voice_toggle_and_inflight_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = SkyfallConfig()
    monkeypatch.setattr(ui_server, "capture_frame", lambda _cfg: _sample_frame())

    fake_recorder = MagicMock()
    fake_recorder.stop.return_value = b"RIFFfakewav"

    def slow_route(frame, prompt, config, mode_override=None, audio_wav=None, **kwargs):
        import time

        del frame, prompt, config, mode_override, audio_wav, kwargs
        time.sleep(0.12)
        return SkyfallDecision(answer="Tardio", provider="ollama", model="qwen3-vl:2b")

    monkeypatch.setattr("skyfall.app.route_visual_query", slow_route)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(cfg, token="tok")
        ctrl._recorder = fake_recorder
        ctrl.attach_loop(asyncio.get_running_loop())

        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())

                # 1st toggle: listening
                await ctrl.trigger_voice_toggle()
                msg1 = json.loads(await ws.recv())
                assert msg1["state"] == "listening"
                fake_recorder.start.assert_called_once()

                # 2nd toggle: analyzing
                await ctrl.trigger_voice_toggle()
                msg2 = json.loads(await ws.recv())
                assert msg2["state"] == "analyzing"

                # Cancel mid-flight discards stale worker result and clears frame
                await ctrl.cancel()
                msg3 = json.loads(await ws.recv())
                assert msg3["state"] == "idle"
                assert ctrl._current_frame is None
                assert ctrl._last_result is None

                await asyncio.sleep(0.18)
                assert ctrl.state == "idle"

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_privacy_block_transitions_to_privacy_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = SkyfallConfig()

    def blocked(_cfg):
        raise PrivacyBlockedError("1Password bloqueado")

    monkeypatch.setattr(ui_server, "capture_frame", blocked)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(cfg, token="tok")
        ctrl.attach_loop(asyncio.get_running_loop())
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ctrl.trigger_voice_toggle()
                state_msg = json.loads(await ws.recv())
                assert state_msg["state"] == "privacy_blocked"
                assert "1Password" in state_msg["message"]
                assert ctrl._current_frame is None

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_hot_reloads_env_when_modified(tmp_path: Path) -> None:
    import os
    import time

    env_path = tmp_path / ".env"
    env_path.write_text("SKYFALL_STT_URL=\nSKYFALL_OLLAMA_MODEL=qwen2.5vl:3b\n", encoding="utf-8")
    cfg = SkyfallConfig.load(env_path)
    ctrl = ui_server.SkyfallUiController(cfg, watch_env=True, env_file=env_path)
    assert ctrl.config.stt_url == ""

    time.sleep(0.02)
    env_path.write_text(
        "SKYFALL_STT_URL=http://192.168.0.62:8014/v1/audio/transcriptions\nSKYFALL_OLLAMA_MODEL=qwen3-vl:4b\n",
        encoding="utf-8",
    )
    future_ts = time.time() + 2.0
    os.utime(env_path, (future_ts, future_ts))

    ctrl._reload_config_if_changed()
    assert ctrl.config.stt_url == "http://192.168.0.62:8014/v1/audio/transcriptions"
    assert ctrl.config.ollama_model == "qwen3-vl:4b"


def test_ui_server_auto_saves_history_and_appends_followup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    history_dir = tmp_path / "screen-history"
    notes_dir = tmp_path / "screen-copilot"
    assets_dir = tmp_path / "assets"
    cfg = SkyfallConfig(
        notes_dir=notes_dir,
        assets_dir=assets_dir,
        history_dir=history_dir,
        auto_save_history=True,
    )
    monkeypatch.setattr(ui_server, "capture_frame", lambda _cfg: _sample_frame())

    def fake_route(frame, prompt, config, mode_override=None, audio_wav=None, **kwargs):
        del frame, config, mode_override, audio_wav, kwargs
        return SkyfallDecision(
            answer=f"Resp: {prompt}",
            should_save_note=False,
            provider="ollama",
            model="qwen3-vl:4b",
        )

    monkeypatch.setattr("skyfall.app.route_visual_query", fake_route)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(cfg, token="tok")
        ctrl.attach_loop(asyncio.get_running_loop())
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())

                await ws.send(json.dumps({"type": "submit_text", "prompt": "Primeira"}))
                _ = json.loads(await ws.recv())  # analyzing
                ready1 = json.loads(await ws.recv())
                assert ready1["can_save_note"] is True

                await ws.send(json.dumps({"type": "followup_text", "prompt": "Segunda"}))
                _ = json.loads(await ws.recv())  # analyzing
                ready2 = json.loads(await ws.recv())
                assert ready2["answer"] == "Resp: Segunda"

                md_files = list(history_dir.glob("*.md"))
                assert len(md_files) == 1
                assert len(list(assets_dir.glob("hist_*.jpg"))) == 1
                assert not notes_dir.exists()
                content = md_files[0].read_text(encoding="utf-8")
                assert "Resp: Primeira" in content
                assert "Resp: Segunda" in content

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_cancel_prevents_history_disk_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    history_dir = tmp_path / "screen-history"
    cfg = SkyfallConfig(
        notes_dir=tmp_path / "notes",
        history_dir=history_dir,
        auto_save_history=True,
    )
    monkeypatch.setattr(ui_server, "capture_frame", lambda _cfg: _sample_frame())

    def slow_route(frame, prompt, config, mode_override=None, audio_wav=None, **kwargs):
        import time

        del frame, prompt, config, mode_override, audio_wav, kwargs
        time.sleep(0.12)
        return SkyfallDecision(answer="Tardio", provider="ollama", model="qwen3-vl:4b")

    monkeypatch.setattr("skyfall.app.route_visual_query", slow_route)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(cfg, token="tok")
        ctrl.attach_loop(asyncio.get_running_loop())
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())

                await ws.send(json.dumps({"type": "submit_text", "prompt": "Cancelar"}))
                analyzing = json.loads(await ws.recv())
                assert analyzing["state"] == "analyzing"

                await ctrl.cancel()
                idle = json.loads(await ws.recv())
                assert idle["state"] == "idle"
                await asyncio.sleep(0.18)

                assert not history_dir.exists()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_schedule_history_prune_respects_24h_and_sig_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Path, int]] = []

    def fake_prune(history_dir: Path, *, assets_dir=None, retention_days: int = 30, now=None) -> int:
        del assets_dir, now
        calls.append((history_dir, retention_days))
        return 0

    monkeypatch.setattr(ui_server, "prune_old_history", fake_prune)
    cfg = SkyfallConfig(
        notes_dir=tmp_path / "notes",
        history_dir=tmp_path / "h1",
        auto_save_history=True,
        history_retention_days=30,
    )

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(cfg, token="tok")
        ctrl.attach_loop(asyncio.get_running_loop())
        await asyncio.sleep(0.05)
        assert calls == [(tmp_path / "h1", 30)]

        # Calling again immediately does not re-prune within 24h
        ctrl._schedule_history_prune()
        await asyncio.sleep(0.05)
        assert len(calls) == 1

        # Changing config signature re-triggers prune immediately
        ctrl.config = SkyfallConfig(
            notes_dir=tmp_path / "notes",
            history_dir=tmp_path / "h2",
            auto_save_history=True,
            history_retention_days=15,
        )
        ctrl._schedule_history_prune()
        await asyncio.sleep(0.05)
        assert calls[-1] == (tmp_path / "h2", 15)
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_skips_empty_answer_from_history_and_sets_temperature(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    history_dir = tmp_path / "screen-history"
    cfg = SkyfallConfig(
        notes_dir=tmp_path / "notes",
        history_dir=history_dir,
        auto_save_history=True,
        ollama_temperature=0.65,
    )
    monkeypatch.setattr(ui_server, "capture_frame", lambda _cfg: _sample_frame())

    seen_temps: list[float] = []

    def fake_route(frame, prompt, config, mode_override=None, audio_wav=None, **kwargs):
        del frame, prompt, mode_override, audio_wav
        seen_temps.append(config.ollama_temperature)
        if kwargs.get("on_thinking_chunk"):
            kwargs["on_thinking_chunk"]("Thinking step...")
        return SkyfallDecision(
            answer="(sem resposta)",
            thinking_text="Thinking step...",
            provider="ollama",
            model="qwen3-vl:4b",
        )

    monkeypatch.setattr("skyfall.app.route_visual_query", fake_route)

    async def scenario() -> None:
        synced: list[tuple[str, str, str]] = []
        ctrl = ui_server.SkyfallUiController(
            cfg,
            token="tok",
            on_mode_sync=lambda r, a, c: synced.append((r, a, c)),
        )
        ctrl.attach_loop(asyncio.get_running_loop())
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())

                await ws.send(json.dumps({"type": "set_temperature", "temperature": 1.0}))
                await ws.send(json.dumps({"type": "submit_text", "prompt": "Teste"}))
                _ = json.loads(await ws.recv())  # analyzing
                t_msg = json.loads(await ws.recv())
                assert t_msg["type"] == "thinking_chunk"
                assert t_msg["delta"] == "Thinking step..."
                ready = json.loads(await ws.recv())
                assert ready["thinking_text"] == "Thinking step..."
                assert ready["can_save_note"] is False
                assert synced
                assert seen_temps == [1.0]
                assert ctrl._conversation_history == []
                assert not history_dir.exists()

                await ws.send(json.dumps({"type": "save_note"}))
                await asyncio.sleep(0.05)
                assert not (tmp_path / "notes").exists()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_capture_silently_waits_for_transient_tray_popup(monkeypatch) -> None:
    checks = iter([True, True, False])
    captured_targets: list[str] = []

    monkeypatch.setattr(ui_server, "is_foreground_transient", lambda: next(checks, False))

    def fake_capture(config, target=None):
        captured_targets.append(target or config.capture_target)
        return _sample_frame()

    monkeypatch.setattr(ui_server, "capture_frame", fake_capture)

    async def scenario() -> None:
        cfg = SkyfallConfig(capture_target="window")
        ctrl = ui_server.SkyfallUiController(cfg, token="tok")
        frame = await ctrl._capture_silently()
        assert frame is not None
        assert frame.process_name == "Code.exe"
        assert captured_targets == ["window"]
        await ctrl.shutdown()

    asyncio.run(scenario())


def test_ui_server_persists_set_commands_when_watching_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SKYFALL_ROUTING_MODE=local\nSKYFALL_OLLAMA_TEMPERATURE=0.65\n",
        encoding="utf-8",
    )
    cfg = SkyfallConfig.load(env_file)

    async def scenario() -> None:
        ctrl = ui_server.SkyfallUiController(
            cfg, token="tok", watch_env=True, env_file=env_file
        )
        async with serve(ctrl.ws_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "auth", "token": "tok"}))
                _ = json.loads(await ws.recv())
                await ws.send(json.dumps({"type": "set_routing_mode", "mode": "auto"}))
                await ws.send(json.dumps({"type": "set_temperature", "temperature": 0.7}))
                await asyncio.sleep(0.05)

        reloaded = SkyfallConfig.load(env_file)
        assert reloaded.routing_mode == "auto"
        assert reloaded.ollama_temperature == 0.7
        assert ctrl._dotenv_mtime == ctrl._read_dotenv_mtime()
        await ctrl.shutdown()

    asyncio.run(scenario())
