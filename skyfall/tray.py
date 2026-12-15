"""Windows system tray application with global hotkey and Tkinter quick-prompt popup."""

from __future__ import annotations

import asyncio
import os
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext
from typing import Any

import pystray
from PIL import Image, ImageDraw
from pynput import keyboard

from skyfall.actions import EmergencyStopWatcher
from skyfall.app import SkyfallRunResult, run_visual_turn
from skyfall.audio import HoldToTalkRecorder, transcribe_via_server
from skyfall.bridge import run_bridge_client
from skyfall.capture import capture_frame
from skyfall.config import ActionMode, RoutingMode, SkyfallConfig
from skyfall.privacy import PrivacyBlockedError
from skyfall.router import ProposedAction
from skyfall.win32_utils import IS_WINDOWS


def _make_tray_icon(badge_color: str = "#3B82F6") -> Image.Image:
    img = Image.new("RGBA", (64, 64), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((6, 6, 58, 58), radius=14, outline=badge_color, width=4)
    draw.ellipse((22, 20, 42, 40), fill=badge_color)
    draw.polygon([(20, 46), (44, 46), (32, 56)], fill="#E2E8F0")
    return img


class SkyfallTrayApp:
    """Runs the Skyfall system tray icon, global hotkey, and optional LAN bridge."""

    def __init__(self, config: SkyfallConfig) -> None:
        self.config = config
        self.routing_mode: RoutingMode = config.routing_mode
        self.action_mode: ActionMode = config.action_mode
        self.last_status: str = "Pronto"
        self.emergency_stop = EmergencyStopWatcher()
        self._hotkey_listener: keyboard.GlobalHotKeys | None = None
        self._icon: pystray.Icon | None = None
        self._bridge_thread: threading.Thread | None = None
        self._prompt_lock = threading.Lock()

    def _set_routing_mode(self, mode: RoutingMode) -> Any:
        def _handler(icon: pystray.Icon, item: pystray.MenuItem) -> None:
            del icon, item
            self.routing_mode = mode
            self.last_status = f"Roteamento: {mode}"
            if self._icon is not None:
                self._icon.title = f"Skyfall ({self.routing_mode} | ações: {self.action_mode})"

        return _handler

    def _set_action_mode(self, mode: ActionMode) -> Any:
        def _handler(icon: pystray.Icon, item: pystray.MenuItem) -> None:
            del icon, item
            self.action_mode = mode
            self.last_status = f"Ações: {mode}"
            if self._icon is not None:
                self._icon.title = f"Skyfall ({self.routing_mode} | ações: {self.action_mode})"

        return _handler

    def _open_notes_dir(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del icon, item
        self.config.notes_dir.mkdir(parents=True, exist_ok=True)
        if IS_WINDOWS:
            os.startfile(str(self.config.notes_dir.resolve()))  # type: ignore[attr-defined]

    def _trigger_capture_popup(self) -> None:
        if not self._prompt_lock.acquire(blocking=False):
            return
        try:
            self._open_prompt_window()
        finally:
            self._prompt_lock.release()

    def _open_prompt_window(self) -> None:
        # Capture immediately when hotkey fires so the user doesn't capture the Skyfall popup itself
        try:
            frame = capture_frame(self.config)
        except PrivacyBlockedError as exc:
            root = tk.Tk()
            root.withdraw()
            messagebox.showwarning("Skyfall — Privacidade", str(exc))
            root.destroy()
            return
        except Exception as exc:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Skyfall — Erro na captura", str(exc))
            root.destroy()
            return

        root = tk.Tk()
        root.title("Skyfall — Copiloto Visual & Secretária")
        root.geometry("560x420")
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

        recorder: HoldToTalkRecorder | None = None
        if self.config.stt_url:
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
            lines = [f"[{badge} · {res.decision.model}]", "", res.decision.answer]
            if res.saved_note is not None:
                lines.extend(["", f"Nota salva: {res.saved_note.note_path}"])
            if res.action_results:
                lines.append("")
                for act_res in res.action_results:
                    lines.append(f"Ação {act_res.action.type}: {act_res.status}")
            output_box.delete("1.0", "end")
            output_box.insert("1.0", "\n".join(lines))

        def _submit(_event: Any = None) -> None:
            text = prompt_var.get().strip() or "Resuma o que está na tela e destaque pontos importantes."
            output_box.delete("1.0", "end")
            output_box.insert("1.0", "Analisando screenshot...")

            def _worker() -> None:
                try:
                    res = run_visual_turn(
                        text,
                        self.config,
                        force_save_note=save_note_var.get(),
                        mode_override=self.routing_mode,
                        action_mode_override=self.action_mode,
                        confirm_cb=_confirm_action,
                        emergency_stop=self.emergency_stop,
                        frame=frame,
                    )
                    root.after(0, lambda: _show_result(res))
                except Exception as exc:
                    root.after(0, lambda: output_box.insert("end", f"\nErro: {exc}"))

            threading.Thread(target=_worker, daemon=True).start()

        btn_send = tk.Button(controls, text="Enviar (Enter)", command=_submit)
        btn_send.pack(side="right")

        if recorder is not None:
            recording_state = {"active": False}

            def _toggle_mic() -> None:
                if not recording_state["active"]:
                    recording_state["active"] = True
                    btn_mic.config(text="Parar & Transcrever")
                    recorder.start()
                else:
                    recording_state["active"] = False
                    btn_mic.config(text="Gravar Voz")
                    wav = recorder.stop()
                    try:
                        text = transcribe_via_server(wav, self.config.stt_url)
                        prompt_var.set(text)
                    except Exception as exc:
                        messagebox.showerror("Skyfall — STT", str(exc), parent=root)

            btn_mic = tk.Button(controls, text="Gravar Voz", command=_toggle_mic)
            btn_mic.pack(side="right", padx=6)

        entry.bind("<Return>", _submit)
        root.mainloop()

    def _start_bridge_thread(self) -> None:
        if not self.config.server_ws_url:
            return

        def _runner() -> None:
            asyncio.run(run_bridge_client(self.config))

        self._bridge_thread = threading.Thread(target=_runner, daemon=True)
        self._bridge_thread.start()

    def _quit(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del item
        self.emergency_stop.stop()
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
        icon.stop()

    def run(self) -> None:
        """Start emergency Esc watcher, global hotkey, LAN bridge, and tray icon."""
        self.emergency_stop.start()
        self._start_bridge_thread()

        self._hotkey_listener = keyboard.GlobalHotKeys(
            {self.config.hotkey: lambda: threading.Thread(target=self._trigger_capture_popup, daemon=True).start()}
        )
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()

        menu = pystray.Menu(
            pystray.MenuItem(
                f"Capturar Agora ({self.config.hotkey})",
                lambda icon, item: threading.Thread(target=self._trigger_capture_popup, daemon=True).start(),
                default=True,
            ),
            pystray.MenuItem("Abrir Pasta de Notas", self._open_notes_dir),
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

        self._icon = pystray.Icon(
            "skyfall",
            _make_tray_icon(),
            f"Skyfall ({self.routing_mode} | ações: {self.action_mode})",
            menu,
        )
        self._icon.run()
