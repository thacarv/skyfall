"""Command-line interface for Skyfall."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx

from skyfall.app import SkyfallRunResult, run_visual_turn
from skyfall.audio import HoldToTalkRecorder, record_fixed_seconds
from skyfall.bridge import run_bridge_client
from skyfall.capture import capture_frame
from skyfall.config import SkyfallConfig
from skyfall.privacy import PrivacyBlockedError
from skyfall.win32_utils import get_foreground_window_info


def _cmd_doctor(config: SkyfallConfig) -> int:
    print("=== Skyfall Doctor ===")
    print(f"Roteamento padrão: {config.routing_mode}")
    print(f"Ollama URL: {config.ollama_url} (modelo: {config.ollama_model}, keep_alive: {config.ollama_keep_alive})")
    print(f"Gemini API Key: {'configurada' if config.gemini_api_key else 'não configurada'} (modelo: {config.gemini_model})")
    print(f"Pasta de notas: {config.notes_dir}")
    print(f"Pasta de screenshots: {config.assets_dir or (config.notes_dir / 'assets')}")
    print(f"Ações: mode={config.action_mode}, allow_ui_actions={config.allow_ui_actions}")

    fg = get_foreground_window_info()
    print(f"Janela em foco atual: '{fg.title}' ({fg.process_name})")

    try:
        config.notes_dir.mkdir(parents=True, exist_ok=True)
        probe = config.notes_dir / ".skyfall_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        print("Pasta de notas: gravação OK")
    except Exception as exc:
        print(f"Pasta de notas: ERRO ({exc})")

    try:
        with httpx.Client(timeout=5.0) as client:
            resp = client.get(f"{config.ollama_url}/api/tags")
            resp.raise_for_status()
            models = [m.get("name", "") for m in resp.json().get("models", [])]
        print(f"Ollama acessível! Modelos encontrados: {', '.join(models) or '(nenhum)'}")
        if config.ollama_model not in models:
            print(f"Aviso: modelo configurado '{config.ollama_model}' não apareceu em /api/tags.")
    except Exception as exc:
        print(f"Ollama indisponível em {config.ollama_url}: {exc}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="skyfall", description="Skyfall Visual Copilot & Secretary")
    parser.add_argument("--env", type=Path, default=None, help="Caminho para arquivo .env")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("ask", "note"):
        p = sub.add_parser(
            name,
            help="Captura 1 screenshot e analisa" if name == "ask" else "Captura e salva nota Markdown",
        )
        p.add_argument("prompt", help="Pergunta ou instrução para o Skyfall")
        p.add_argument("--mode", choices=["auto", "local", "cloud"], default=None)
        p.add_argument("--target", choices=["screen", "window"], default=None)
        p.add_argument("--actions", choices=["off", "confirm", "live"], default=None)
        p.add_argument("--save-note", action="store_true", default=(name == "note"))
        p.add_argument("--json", action="store_true", help="Imprime saída estruturada em JSON")

    voice_p = sub.add_parser("voice", help="Captura 1 screenshot + grava áudio do microfone e executa")
    voice_p.add_argument("--seconds", type=float, default=None, help="Duração fixa em segundos (ou Enter para parar)")
    voice_p.add_argument("--prompt", default="", help="Contexto adicional em texto (opcional)")
    voice_p.add_argument("--mode", choices=["auto", "local", "cloud"], default=None)
    voice_p.add_argument("--target", choices=["screen", "window"], default=None)
    voice_p.add_argument("--actions", choices=["off", "confirm", "live"], default=None)
    voice_p.add_argument("--save-note", action="store_true", default=False)
    voice_p.add_argument("--json", action="store_true", help="Imprime saída estruturada em JSON")

    tray_p = sub.add_parser("tray", help="Inicia o ícone na bandeja do Windows + HUD flutuante + atalhos")
    tray_p.add_argument(
        "--classic-tk",
        action="store_true",
        default=False,
        help="Usa o popup Tkinter clássico em vez do HUD visual em Flutter",
    )
    desktop_p = sub.add_parser("desktop", help="Inicia o Skyfall Desktop (bandeja + HUD visual Flutter)")
    desktop_p.add_argument(
        "--classic-tk",
        action="store_true",
        default=False,
        help="Usa o popup Tkinter clássico em vez do HUD visual em Flutter",
    )
    sub.add_parser("bridge-listen", help="Conecta no macbot_server via WebSocket")
    sub.add_parser("doctor", help="Verifica ambiente, Ollama, Gemini e pasta de notas")
    return parser


def _render_cli_result(res: SkyfallRunResult, as_json: bool) -> int:
    if as_json:
        payload = {
            "provider": res.decision.provider,
            "model": res.decision.model,
            "escalated_from_local": res.decision.escalated_from_local,
            "transcribed_prompt": res.decision.transcribed_prompt,
            "answer": res.decision.answer,
            "note_path": str(res.saved_note.note_path) if res.saved_note else None,
            "screenshot_path": str(res.saved_note.screenshot_path) if res.saved_note else None,
            "actions": [
                {"type": a.action.type, "executed": a.executed, "status": a.status}
                for a in res.action_results
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    badge = f"{res.decision.provider}:{res.decision.model}"
    if res.decision.escalated_from_local:
        badge += " (escalado do local)"
    print(f"[{badge}]")
    if res.decision.transcribed_prompt:
        print(f"Voz: {res.decision.transcribed_prompt}")
    print(res.decision.answer)
    if res.saved_note:
        print(f"\nNota salva em: {res.saved_note.note_path}")
    for act in res.action_results:
        print(f"Ação {act.action.type}: {act.status}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    config = SkyfallConfig.load(args.env)

    if args.command == "doctor":
        return _cmd_doctor(config)

    if args.command in {"tray", "desktop"}:
        from skyfall.tray import SkyfallTrayApp

        SkyfallTrayApp(config, use_hud=not args.classic_tk, env_file=args.env).run()
        return 0

    if args.command == "bridge-listen":
        asyncio.run(run_bridge_client(config))
        return 0

    if args.command == "voice":
        try:
            frame = capture_frame(config, target=args.target)
            if args.seconds is not None:
                print(f"Gravando microfone por {args.seconds:.1f}s...")
                wav_bytes = record_fixed_seconds(args.seconds)
            else:
                recorder = HoldToTalkRecorder()
                recorder.start()
                input("Gravando áudio + tela capturada... Pressione ENTER para enviar: ")
                wav_bytes = recorder.stop()

            res = run_visual_turn(
                args.prompt,
                config,
                audio_wav=wav_bytes,
                force_save_note=args.save_note,
                mode_override=args.mode,
                target_override=args.target,
                action_mode_override=args.actions,
                frame=frame,
            )
        except PrivacyBlockedError as exc:
            print(f"[Privacidade] {exc}", file=sys.stderr)
            return 2
        return _render_cli_result(res, args.json)

    if args.command in {"ask", "note"}:
        try:
            res = run_visual_turn(
                args.prompt,
                config,
                force_save_note=args.save_note,
                mode_override=args.mode,
                target_override=args.target,
                action_mode_override=args.actions,
            )
        except PrivacyBlockedError as exc:
            print(f"[Privacidade] {exc}", file=sys.stderr)
            return 2
        return _render_cli_result(res, args.json)

    return 1


def desktop_main() -> int:
    """GUI entrypoint for `skyfall-desktop.exe` (runs without a console window)."""
    if sys.stdout is None or sys.stderr is None:
        log_path = Path(__file__).resolve().parent.parent / "skyfall-desktop.log"
        log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fh  # type: ignore[assignment]
        if sys.stderr is None:
            sys.stderr = log_fh  # type: ignore[assignment]
    return main(["desktop"])


if __name__ == "__main__":
    raise SystemExit(main())
