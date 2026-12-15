"""Tests for image resizing and Markdown secretary note persistence."""

import io
from datetime import datetime, timezone
from pathlib import Path

import yaml
from PIL import Image

from skyfall.capture import CapturedFrame, resize_image_bytes
from skyfall.notes import save_secretary_note
from skyfall.router import ProposedNote, SkyfallDecision


def _make_sample_png(width: int = 2560, height: int = 1440) -> bytes:
    img = Image.new("RGB", (width, height), color=(30, 80, 140))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_resize_image_bytes_scales_down_preserving_aspect() -> None:
    png = _make_sample_png(2560, 1440)
    resized, mime, w, h = resize_image_bytes(png, max_side=1280, quality=80)
    assert mime == "image/jpeg"
    assert w == 1280
    assert h == 720
    assert len(resized) > 0


def test_save_secretary_note_writes_yaml_frontmatter_and_asset(tmp_path: Path) -> None:
    frame = CapturedFrame(
        png_bytes=_make_sample_png(800, 600),
        original_width=800,
        original_height=600,
        active_window="main.py - VS Code",
        process_name="Code.exe",
        capture_origin=(0, 0),
    )
    decision = SkyfallDecision(
        answer="Erro de importação no módulo router.",
        should_save_note=True,
        provider="ollama",
        model="qwen3-vl:2b",
        note=ProposedNote(
            title="Bug no Router",
            summary="Faltou instalar httpx no ambiente.",
            tags=["python", "bug"],
            action_items=["Rodar pip install httpx"],
        ),
    )
    ts = datetime(2026, 12, 15, 14, 20, 0, tzinfo=timezone.utc)
    saved = save_secretary_note(tmp_path, frame, "anota esse erro", decision, now=ts)

    assert saved.note_path.is_file()
    assert saved.screenshot_path.is_file()
    assert saved.screenshot_path.parent == tmp_path / "assets"

    raw = saved.note_path.read_text(encoding="utf-8")
    _, fm_block, body = raw.split("---", 2)
    meta = yaml.safe_load(fm_block)
    assert meta["source"] == "skyfall"
    assert meta["provider"] == "ollama"
    assert meta["model"] == "qwen3-vl:2b"
    assert meta["active_window"] == "main.py - VS Code"
    assert meta["screenshot"] == f"assets/{saved.screenshot_path.name}"
    assert "- [ ] Rodar pip install httpx" in body
    assert f"![Bug no Router](assets/{saved.screenshot_path.name})" in body


def test_save_secretary_note_with_separate_home_hub_assets_dir(tmp_path: Path) -> None:
    notes_dir = tmp_path / "home-hub" / "notes" / "screen-copilot"
    assets_dir = tmp_path / "home-hub" / "assets" / "screenshots"
    frame = CapturedFrame(
        png_bytes=_make_sample_png(640, 360),
        original_width=640,
        original_height=360,
        active_window="Terminal",
        process_name="WindowsTerminal.exe",
        capture_origin=(0, 0),
    )
    decision = SkyfallDecision(
        answer="Log do servidor verificado.",
        should_save_note=True,
        provider="ollama",
        model="qwen3-vl:2b",
    )
    ts = datetime(2026, 12, 15, 14, 32, 0, tzinfo=timezone.utc)
    saved = save_secretary_note(
        notes_dir,
        frame,
        "anota o log",
        decision,
        now=ts,
        assets_dir=assets_dir,
    )

    assert saved.note_path.parent == notes_dir
    assert saved.screenshot_path.parent == assets_dir
    expected_rel = f"../../assets/screenshots/{saved.screenshot_path.name}"
    raw = saved.note_path.read_text(encoding="utf-8")
    _, fm_block, body = raw.split("---", 2)
    meta = yaml.safe_load(fm_block)
    assert meta["screenshot"] == expected_rel
    assert f"({expected_rel})" in body
