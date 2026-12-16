"""Windows system tray application coordinating the Flutter HUD, hotkeys, and LAN bridge."""

from __future__ import annotations

import asyncio
import math
import os
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, scrolledtext
from typing import Any

import pystray
from PIL import Image, ImageDraw
from pynput import keyboard

from skyfall.actions import EmergencyStopWatcher
from skyfall.app import SkyfallRunResult, run_visual_turn
from skyfall.audio import HoldToTalkRecorder
from skyfall.bridge import run_bridge_client
from skyfall.capture import CapturedFrame, capture_frame
from skyfall.config import ActionMode, CaptureTarget, RoutingMode, SkyfallConfig
from skyfall.privacy import PrivacyBlockedError
from skyfall.router import ProposedAction
from skyfall.ui_server import HudState, SkyfallUiController, run_ui_server
from skyfall.win32_utils import (
    IS_WINDOWS,
    acquire_single_instance_mutex,
    allow_set_foreground_window,
    assign_child_to_kill_job,
)

_STATE_BADGE_COLORS: dict[HudState, str] = {
    "idle": "#3B82F6",
    "listening": "#EF4444",
    "text_input": "#06B6D4",
    "analyzing": "#F59E0B",
    "ready": "#06B6D4",
    "privacy_blocked": "#F97316",
    "error": "#DC2626",
}


def find_hud_executable(config: SkyfallConfig) -> Path | None:
    """Locate the compiled Skyfall Desktop Flutter executable if available."""
    if config.ui_executable:
        candidate = Path(config.ui_executable)
        if candidate.is_file():
            return candidate

    repo_root = Path(__file__).resolve().parent.parent
    candidates = [
        repo_root / "desktop" / "build" / "windows" / "x64" / "runner" / "Release" / "skyfall_desktop.exe",
        repo_root / "desktop" / "build" / "windows" / "runner" / "Release" / "skyfall_desktop.exe",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _make_tray_icon(badge_color: str = "#22D3EE", size: int = 64) -> Image.Image:
    """Render the Skyfall orb face icon with supersampling for crisp edges."""
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(s * 0.06)
    ring_w = max(2, int(s * 0.08))
    # Outer dark orb body + colored ring
    draw.ellipse((pad, pad, s - pad, s - pad), fill=(15, 23, 42, 255), outline=badge_color, width=ring_w)

    # Subtle inner core glow
    inner_pad = int(s * 0.16)
    draw.ellipse((inner_pad, inner_pad, s - inner_pad, s - inner_pad), fill=(11, 22, 42, 255))

    # Two vertical rounded pill eyes matching SkyfallOrb
    eye_w = int(s * 0.12)
    eye_h = int(s * 0.24)
    eye_y = int(s * 0.38)
    left_x = int(s * 0.33)
    right_x = int(s * 0.55)
    radius = max(2, eye_w // 2)
    draw.rounded_rectangle((left_x, eye_y, left_x + eye_w, eye_y + eye_h), radius=radius, fill=badge_color)
    draw.rounded_rectangle((right_x, eye_y, right_x + eye_w, eye_y + eye_h), radius=radius, fill=badge_color)

    return img.resize((size, size), Image.Resampling.LANCZOS)


class SkyfallTrayApp:
    """Runs the Skyfall system tray icon, global hotkeys, visual HUD, and optional LAN bridge."""

    def __init__(
        self,
        config: SkyfallConfig,
        *,
        use_hud: bool = True,
        env_file: Path | None = None,
    ) -> None:
        self.config = config
        self.use_hud = use_hud
        self._env_file = env_file
        self.routing_mode: RoutingMode = config.routing_mode
        self.action_mode: ActionMode = config.action_mode
        self.capture_target: CaptureTarget = config.capture_target
        self.ollama_temperature: float = config.ollama_temperature
        self.last_status: str = "Pronto"
        self._hotkey_listener: keyboard.GlobalHotKeys | None = None
        self._icon: pystray.Icon | None = None
        self._bridge_thread: threading.Thread | None = None
        self._ui_thread: threading.Thread | None = None
        self._ui_stop_event: asyncio.Event | None = None
        self._ui_loop: asyncio.AbstractEventLoop | None = None
        self._hud_process: subprocess.Popen[bytes] | None = None
        self._hud_lock = threading.Lock()
        self._shutting_down = False
        self._hud_exe = find_hud_executable(config) if use_hud else None

        self.ui_controller: SkyfallUiController | None = None
        self.emergency_stop = EmergencyStopWatcher(on_double_esc=self._on_double_esc)
        if self._hud_exe is not None:
            self.ui_controller = SkyfallUiController(
                config,
                emergency_stop=self.emergency_stop,
                watch_env=True,
                env_file=env_file,
                on_state_change=self._on_hud_state_change,
                on_before_focus_hud=self._allow_hud_focus,
                on_mode_sync=self._sync_modes_from_hud,
                on_quit_request=self._request_quit_from_hud,
            )

        self._prompt_lock = threading.Lock()
        self._voice_lock = threading.Lock()
        self._voice_recorder = HoldToTalkRecorder()
        self._voice_recording = False
        self._voice_frame: CapturedFrame | None = None

    def _on_double_esc(self) -> None:
        if self.ui_controller is not None:
            self.ui_controller.schedule_cancel()

    def _allow_hud_focus(self) -> None:
        proc = self._hud_process
        if proc is not None and proc.poll() is None:
            allow_set_foreground_window(proc.pid)

    def _sync_modes_from_hud(
        self,
        routing_mode: RoutingMode,
        action_mode: ActionMode,
        capture_target: CaptureTarget,
    ) -> None:
        self.routing_mode = routing_mode
        self.action_mode = action_mode
        self.capture_target = capture_target
        if self.ui_controller is not None:
            self.ollama_temperature = self.ui_controller.ollama_temperature
        if not self._shutting_down and self._icon is not None:
            self._icon.title = f"Skyfall ({self.routing_mode} | ações: {self.action_mode})"

    def _on_hud_state_change(self, state: HudState) -> None:
        icon = self._icon
        if self._shutting_down or icon is None:
            return
        color = _STATE_BADGE_COLORS.get(state, "#3B82F6")
        icon.icon = _make_tray_icon(color)
        if state == "listening":
            icon.title = (
                f"Skyfall — OUVINDO (aperte {self.config.voice_hotkey} para enviar)"
            )
        elif state == "analyzing":
            icon.title = "Skyfall — Analisando..."
        else:
            icon.title = f"Skyfall ({self.routing_mode} | ações: {self.action_mode})"

    def _request_quit_from_hud(self) -> None:
        if self._icon is not None:
            self._quit(self._icon, None)

    def _persist_setting(self, key: str, value: str) -> None:
        try:
            SkyfallConfig.update_dotenv_keys({key: value}, env_file=self._env_file)
            if self.ui_controller is not None:
                self.ui_controller._dotenv_mtime = self.ui_controller._read_dotenv_mtime()
        except OSError:
            pass

    def _set_routing_mode(self, mode: RoutingMode) -> Any:
        def _handler(icon: pystray.Icon, item: pystray.MenuItem) -> None:
            del icon, item
            self.routing_mode = mode
            if self.ui_controller is not None:
                self.ui_controller.routing_mode = mode
            self._persist_setting("SKYFALL_ROUTING_MODE", mode)
            self.last_status = f"Roteamento: {mode}"
            if self._icon is not None:
                self._icon.title = f"Skyfall ({self.routing_mode} | ações: {self.action_mode})"

        return _handler

    def _set_action_mode(self, mode: ActionMode) -> Any:
        def _handler(icon: pystray.Icon, item: pystray.MenuItem) -> None:
            del icon, item
            self.action_mode = mode
            if self.ui_controller is not None:
                self.ui_controller.action_mode = mode
            self._persist_setting("SKYFALL_ACTION_MODE", mode)
            self.last_status = f"Ações: {mode}"
            if self._icon is not None:
                self._icon.title = f"Skyfall ({self.routing_mode} | ações: {self.action_mode})"

        return _handler

    def _set_capture_target(self, target: CaptureTarget) -> Any:
        def _handler(icon: pystray.Icon, item: pystray.MenuItem) -> None:
            del icon, item
            self.capture_target = target
            if self.ui_controller is not None:
                self.ui_controller.capture_target = target
            self._persist_setting("SKYFALL_CAPTURE_TARGET", target)

        return _handler

    def _set_temperature(self, temp: float) -> Any:
        def _handler(icon: pystray.Icon, item: pystray.MenuItem) -> None:
            del icon, item
            self.ollama_temperature = temp
            if self.ui_controller is not None:
                self.ui_controller.ollama_temperature = temp
            self._persist_setting("SKYFALL_OLLAMA_TEMPERATURE", f"{temp:g}")

        return _handler

    def _show_last_result(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del icon, item
        if self.ui_controller is not None:
            self.ui_controller.schedule_show_last_result()

    def _open_notes_dir(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del icon, item
        self.config.notes_dir.mkdir(parents=True, exist_ok=True)
        if IS_WINDOWS:
            os.startfile(str(self.config.notes_dir.resolve()))  # type: ignore[attr-defined]

    def _trigger_capture_popup(self) -> None:
        if self.ui_controller is not None:
            self._ensure_hud_running()
            self.ui_controller.schedule_text_prompt()
            return
        if not self._prompt_lock.acquire(blocking=False):
            return
        try:
            self._open_prompt_window()
        finally:
            self._prompt_lock.release()

    def _toggle_voice_capture(self) -> None:
        """Toggle voice+screenshot recording: 1st press starts, 2nd press sends."""
        if self.ui_controller is not None:
            self._ensure_hud_running()
            self.ui_controller.schedule_voice_toggle()
            return
        with self._voice_lock:
            if not self._voice_recording:
                try:
                    self._voice_frame = capture_frame(self.config, target=self.capture_target)
                    self._voice_recorder.start()
                except PrivacyBlockedError as exc:
                    self._show_tk_message("Skyfall — Privacidade", str(exc), is_error=False)
                    return
                except Exception as exc:
                    self._show_tk_message("Skyfall — Erro na captura/áudio", str(exc), is_error=True)
                    return

                self._voice_recording = True
                if self._icon is not None:
                    self._icon.icon = _make_tray_icon("#EF4444")
                    self._icon.title = (
                        f"Skyfall — GRAVANDO VOZ (aperte {self.config.voice_hotkey} para enviar)"
                    )
                return

            wav_bytes = self._voice_recorder.stop()
            captured_frame = self._voice_frame
            self._voice_frame = None
            self._voice_recording = False
            if self._icon is not None:
                self._icon.icon = _make_tray_icon("#3B82F6")
                self._icon.title = f"Skyfall ({self.routing_mode} | ações: {self.action_mode})"

        if captured_frame is not None and self._prompt_lock.acquire(blocking=False):
            try:
                self._open_prompt_window(
                    pre_captured_frame=captured_frame,
                    pre_recorded_wav=wav_bytes,
                )
            finally:
                self._prompt_lock.release()

    def _show_tk_message(self, title: str, body: str, is_error: bool) -> None:
        root = tk.Tk()
        root.withdraw()
        if is_error:
            messagebox.showerror(title, body)
        else:
            messagebox.showwarning(title, body)
        root.destroy()

    def _open_prompt_window(
        self,
        pre_captured_frame: CapturedFrame | None = None,
        pre_recorded_wav: bytes | None = None,
    ) -> None:
        # Capture immediately when hotkey fires so the user doesn't capture the Skyfall popup itself
        try:
            frame = pre_captured_frame or capture_frame(self.config, target=self.capture_target)
        except PrivacyBlockedError as exc:
            self._show_tk_message("Skyfall — Privacidade", str(exc), is_error=False)
            return
        except Exception as exc:
            self._show_tk_message("Skyfall — Erro na captura", str(exc), is_error=True)
            return

        effective_config = self.config.model_copy(
            update={"ollama_temperature": self.ollama_temperature}
        )

        root = tk.Tk()
        root.title("Skyfall — Copiloto Visual & Secretária")
        root.geometry("580x440")
        root.attributes("-topmost", True)

        info_text = (
            f"Janela: {frame.active_window or 'Desktop'} ({frame.process_name or '-'})\n"
            f"Modo: {self.routing_mode} | Ações: {self.action_mode} "
            f"(UI: {'ON' if self.config.allow_ui_actions else 'OFF'})"
        )
        tk.Label(root, text=info_text, justify="left", anchor="w", fg="#334155").pack(
            fill="x", padx=12, pady=(10, 4)
        )

        prompt_var = tk.StringVar()
        entry = tk.Entry(root, textvariable=prompt_var, font=("Segoe UI", 11))
        entry.pack(fill="x", padx=12, pady=6)
        entry.focus_set()

        save_note_var = tk.BooleanVar(value=False)
        controls = tk.Frame(root)
        controls.pack(fill="x", padx=12, pady=4)
        tk.Checkbutton(controls, text="Salvar nota (.md + print)", variable=save_note_var).pack(
            side="left"
        )

        output_box = scrolledtext.ScrolledText(root, wrap="word", height=12, font=("Consolas", 10))
        output_box.pack(fill="both", expand=True, padx=12, pady=8)

        recorder = HoldToTalkRecorder()

        def _confirm_action(action: ProposedAction) -> bool:
            return messagebox.askyesno(
                "Skyfall — Confirmar Ação",
                f"Executar '{action.type}'?\nParâmetros: {action.params}\nMotivo: {action.reason}",
                parent=root,
            )

        def _show_result(res: SkyfallRunResult) -> None:
            badge = "CLOUD (Gemini)" if res.decision.provider == "gemini" else "LOCAL (Ollama)"
            if res.decision.escalated_from_local:
                badge += " [escalado]"
            self.last_status = f"Último: {badge}"
            lines = [f"[{badge} · {res.decision.model}]"]
            if res.decision.transcribed_prompt:
                prompt_var.set(res.decision.transcribed_prompt)
                lines.append(f"Voz transcrita: {res.decision.transcribed_prompt}")
            lines.extend(["", res.decision.answer])
            if res.saved_note is not None:
                lines.extend(["", f"Nota salva: {res.saved_note.note_path}"])
            if res.action_results:
                lines.append("")
                for act_res in res.action_results:
                    lines.append(f"Ação {act_res.action.type}: {act_res.status}")
            output_box.delete("1.0", "end")
            output_box.insert("1.0", "\n".join(lines))

        def _run_turn(text: str, audio_wav: bytes | None = None) -> None:
            output_box.delete("1.0", "end")
            output_box.insert(
                "1.0",
                "Processando áudio + screenshot..." if audio_wav else "Analisando screenshot...",
            )

            def _worker() -> None:
                try:
                    res = run_visual_turn(
                        text,
                        effective_config,
                        audio_wav=audio_wav,
                        force_save_note=save_note_var.get(),
                        mode_override=self.routing_mode,
                        action_mode_override=self.action_mode,
                        confirm_cb=_confirm_action,
                        emergency_stop=self.emergency_stop,
                        frame=frame,
                    )
                    root.after(0, lambda: _show_result(res))
                except Exception as exc:
                    root.after(0, lambda err=exc: output_box.insert("end", f"\nErro: {err}"))

            threading.Thread(target=_worker, daemon=True).start()

        def _submit(_event: Any = None) -> None:
            text = prompt_var.get().strip() or "Resuma o que está na tela e destaque pontos importantes."
            _run_turn(text)

        btn_send = tk.Button(controls, text="Enviar (Enter)", command=_submit)
        btn_send.pack(side="right")

        recording_state = {"active": False}

        def _toggle_mic() -> None:
            if not recording_state["active"]:
                try:
                    recorder.start()
                except Exception as exc:
                    messagebox.showerror("Skyfall — Microfone", str(exc), parent=root)
                    return
                recording_state["active"] = True
                btn_mic.config(text="Parar & Enviar Voz", bg="#FEE2E2")
                output_box.delete("1.0", "end")
                output_box.insert("1.0", "Gravando microfone... clique em 'Parar & Enviar Voz' ao terminar.")
            else:
                recording_state["active"] = False
                btn_mic.config(text="Gravar Voz", bg="SystemButtonFace")
                wav = recorder.stop()
                _run_turn(prompt_var.get().strip(), audio_wav=wav)

        btn_mic = tk.Button(controls, text="Gravar Voz", command=_toggle_mic)
        btn_mic.pack(side="right", padx=6)

        entry.bind("<Return>", _submit)
        if pre_recorded_wav is not None:
            root.after(50, lambda: _run_turn("", audio_wav=pre_recorded_wav))
        root.mainloop()

    def _start_bridge_thread(self) -> None:
        if not self.config.server_ws_url:
            return

        def _runner() -> None:
            asyncio.run(run_bridge_client(self.config))

        self._bridge_thread = threading.Thread(target=_runner, daemon=True)
        self._bridge_thread.start()

    def _start_ui_server_and_hud(self) -> None:
        if self.ui_controller is None or self._hud_exe is None:
            return

        ready_event = threading.Event()
        controller = self.ui_controller

        def _server_runner() -> None:
            async def _main() -> None:
                self._ui_loop = asyncio.get_running_loop()
                self._ui_stop_event = asyncio.Event()
                await run_ui_server(
                    controller,
                    ready_event=ready_event,
                    stop_event=self._ui_stop_event,
                )

            asyncio.run(_main())

        self._ui_thread = threading.Thread(target=_server_runner, daemon=True)
        self._ui_thread.start()
        ready_event.wait(timeout=5.0)
        self._ensure_hud_running()

    def _ensure_hud_running(self) -> None:
        with self._hud_lock:
            if self._shutting_down or self.ui_controller is None or self._hud_exe is None:
                return
            if self._hud_process is not None and self._hud_process.poll() is None:
                return
            ws_url = f"ws://127.0.0.1:{self.config.ui_ws_port}"
            env = os.environ.copy()
            env["SKYFALL_UI_WS_URL"] = ws_url
            env["SKYFALL_UI_TOKEN"] = self.ui_controller.token
            self._hud_process = subprocess.Popen(
                [str(self._hud_exe), f"--ws-url={ws_url}"],
                env=env,
            )
            assign_child_to_kill_job(self._hud_process.pid)

    def _quit(self, icon: pystray.Icon, item: pystray.MenuItem | None) -> None:
        del item
        self._shutting_down = True
        self.emergency_stop.stop()
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
        if self.ui_controller is not None and self._ui_loop is not None:
            controller = self.ui_controller
            stop_ev = self._ui_stop_event

            async def _shutdown_sequence() -> None:
                await controller.shutdown()
                if stop_ev is not None:
                    stop_ev.set()

            self._ui_loop.call_soon_threadsafe(lambda: asyncio.create_task(_shutdown_sequence()))
        elif self._ui_stop_event is not None and self._ui_loop is not None:
            self._ui_loop.call_soon_threadsafe(self._ui_stop_event.set)

        proc = self._hud_process
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self._icon = None
        icon.stop()

    def run(self) -> None:
        """Start emergency Esc watcher, HUD WebSocket + Flutter overlay, global hotkeys, and tray."""
        if not acquire_single_instance_mutex():
            self._show_tk_message(
                "Skyfall já está em execução",
                "O Skyfall já está ativo na bandeja do Windows (perto do relógio).",
                is_error=False,
            )
            return
        self.emergency_stop.start()
        self._start_bridge_thread()
        self._start_ui_server_and_hud()

        self._hotkey_listener = keyboard.GlobalHotKeys(
            {
                self.config.hotkey: lambda: threading.Thread(
                    target=self._trigger_capture_popup, daemon=True
                ).start(),
                self.config.voice_hotkey: lambda: threading.Thread(
                    target=self._toggle_voice_capture, daemon=True
                ).start(),
            }
        )
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()

        menu = pystray.Menu(
            pystray.MenuItem(
                f"Capturar Agora ({self.config.hotkey})",
                lambda icon, item: threading.Thread(target=self._trigger_capture_popup, daemon=True).start(),
                default=True,
            ),
            pystray.MenuItem(
                f"Gravar Voz + Tela ({self.config.voice_hotkey})",
                lambda icon, item: threading.Thread(target=self._toggle_voice_capture, daemon=True).start(),
            ),
            pystray.MenuItem("Mostrar Última Resposta", self._show_last_result),
            pystray.MenuItem("Abrir Pasta de Notas", self._open_notes_dir),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Captura: Janela Ativa (mais rápido)",
                self._set_capture_target("window"),
                checked=lambda item: self.capture_target == "window",
            ),
            pystray.MenuItem(
                "Captura: Tela Inteira",
                self._set_capture_target("screen"),
                checked=lambda item: self.capture_target == "screen",
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Temperatura: Preciso (0.65)",
                self._set_temperature(0.65),
                checked=lambda item: math.isclose(self.ollama_temperature, 0.65, abs_tol=0.02),
            ),
            pystray.MenuItem(
                "Temperatura: Equilibrado (0.7)",
                self._set_temperature(0.7),
                checked=lambda item: math.isclose(self.ollama_temperature, 0.7, abs_tol=0.02),
            ),
            pystray.MenuItem(
                "Temperatura: Livre (1.0)",
                self._set_temperature(1.0),
                checked=lambda item: math.isclose(self.ollama_temperature, 1.0, abs_tol=0.02),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Roteamento: Auto Híbrido",
                self._set_routing_mode("auto"),
                checked=lambda item: self.routing_mode == "auto",
            ),
            pystray.MenuItem(
                "Roteamento: Local (Ollama)",
                self._set_routing_mode("local"),
                checked=lambda item: self.routing_mode == "local",
            ),
            pystray.MenuItem(
                "Roteamento: Cloud (Gemini)",
                self._set_routing_mode("cloud"),
                checked=lambda item: self.routing_mode == "cloud",
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Ações: Desligado (off)",
                self._set_action_mode("off"),
                checked=lambda item: self.action_mode == "off",
            ),
            pystray.MenuItem(
                "Ações: Pedir Confirmação (confirm)",
                self._set_action_mode("confirm"),
                checked=lambda item: self.action_mode == "confirm",
            ),
            pystray.MenuItem(
                "Ações: Automático (live)",
                self._set_action_mode("live"),
                checked=lambda item: self.action_mode == "live",
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair", self._quit),
        )

        def _setup(tray_icon: pystray.Icon) -> None:
            tray_icon.visible = True
            try:
                tray_icon.notify(
                    f"Atalhos: {self.config.voice_hotkey} (voz) | {self.config.hotkey} (texto)",
                    "Skyfall ativo na bandeja",
                )
            except Exception:
                pass

        self._icon = pystray.Icon(
            "skyfall",
            _make_tray_icon(),
            f"Skyfall ({self.routing_mode} | ações: {self.action_mode})",
            menu,
        )
        self._icon.run(setup=_setup)
