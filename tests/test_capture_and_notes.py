"""Tests for image resizing and Markdown secretary note persistence."""

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from PIL import Image

from skyfall.capture import CapturedFrame, resize_image_bytes
from skyfall.notes import prune_old_history, save_history_turn, save_secretary_note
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


def test_save_history_turn_appends_followups_without_duplicating_image(tmp_path: Path) -> None:
    history_dir = tmp_path / "screen-history"
    assets_dir = tmp_path / "assets"
    frame = CapturedFrame(
        png_bytes=_make_sample_png(1920, 1080),
        original_width=1920,
        original_height=1080,
        active_window="main.py - VS Code",
        process_name="Code.exe",
        capture_origin=(0, 0),
    )
    d1 = SkyfallDecision(answer="Primeiro resumo.", provider="ollama", model="qwen3-vl:4b")
    d2 = SkyfallDecision(answer="Detalhe do item 2.", provider="ollama", model="qwen3-vl:4b")
    ts1 = datetime(2026, 12, 15, 19, 0, 0, tzinfo=timezone.utc)
    ts2 = datetime(2026, 12, 15, 19, 0, 15, tzinfo=timezone.utc)

    first = save_history_turn(history_dir, frame, "O que há na tela?", d1, now=ts1, assets_dir=assets_dir)
    second = save_history_turn(
        history_dir,
        frame,
        "Explica o item 2",
        d2,
        now=ts2,
        assets_dir=assets_dir,
        existing_note=first,
    )

    assert second.note_path == first.note_path
    assert first.screenshot_path.name.startswith("hist_")
    assert len(list(assets_dir.glob("hist_*.jpg"))) == 1
    content = first.note_path.read_text(encoding="utf-8")
    assert "kind: history" in content
    assert "Primeiro resumo." in content
    assert "Detalhe do item 2." in content


def test_prune_old_history_keeps_curated_assets_and_removes_expired(tmp_path: Path) -> None:
    import os

    history_dir = tmp_path / "screen-history"
    assets_dir = tmp_path / "assets"
    history_dir.mkdir()
    assets_dir.mkdir()

    curated_img = assets_dir / "2026-01-01_nota-curada.jpg"
    curated_img.write_bytes(b"curated")
    curated_md = history_dir / "2026-01-01_nota-curada.md"
    curated_md.write_text("---\nsource: skyfall\n---\n# Nota curada", encoding="utf-8")

    old_hist_img = assets_dir / "hist_2026-01-01_antiga.jpg"
    old_hist_img.write_bytes(b"old_hist")
    old_md = history_dir / "2026-01-01_antiga.md"
    old_md.write_text("---\nkind: history\n---\nold", encoding="utf-8")

    kept_old_hist_img = assets_dir / "hist_2026-01-02_referenciada.jpg"
    kept_old_hist_img.write_bytes(b"kept_ref")
    fresh_hist_img = assets_dir / "hist_2026-12-15_nova.jpg"
    fresh_hist_img.write_bytes(b"fresh")
    fresh_md = history_dir / "2026-12-15_nova.md"
    fresh_md.write_text(
        "---\nkind: history\n---\n![x](../assets/hist_2026-12-15_nova.jpg)\n"
        "![y](../assets/hist_2026-01-02_referenciada.jpg)",
        encoding="utf-8",
    )

    now = datetime(2026, 12, 15, 19, 0, 0, tzinfo=timezone.utc)
    old_ts = (now - timedelta(days=45)).timestamp()
    for p in (curated_img, curated_md, old_hist_img, old_md, kept_old_hist_img):
        os.utime(p, (old_ts, old_ts))

    assert prune_old_history(history_dir, assets_dir=assets_dir, retention_days=0, now=now) == 0

    removed = prune_old_history(history_dir, assets_dir=assets_dir, retention_days=30, now=now)
    assert removed == 2
    assert not old_md.exists()
    assert not old_hist_img.exists()
    assert curated_img.exists()
    assert curated_md.exists()
    assert kept_old_hist_img.exists()
    assert fresh_md.exists()
    assert fresh_hist_img.exists()


def test_save_history_turn_ignores_placeholder_note_and_creates_new_if_deleted(tmp_path: Path) -> None:
    history_dir = tmp_path / "screen-history"
    frame = CapturedFrame(
        png_bytes=_make_sample_png(640, 360),
        original_width=640,
        original_height=360,
        active_window="Editor",
        process_name="Code.exe",
        capture_origin=(0, 0),
    )
    decision = SkyfallDecision(
        answer="Resposta direta.",
        should_save_note=False,
        provider="ollama",
        model="qwen3-vl:4b",
        note=ProposedNote(title="título curto da nota", tags=["tag1"]),
    )
    first = save_history_turn(history_dir, frame, "Linha 1\nLinha 2", decision)
    raw = first.note_path.read_text(encoding="utf-8")
    assert "# Linha 1 Linha 2" in raw
    assert "título curto da nota" not in raw

    # If file was pruned/deleted before follow-up, a fresh history file is created
    first.note_path.unlink()
    recreated = save_history_turn(
        history_dir,
        frame,
        "Nova pergunta",
        decision,
        existing_note=first,
    )
    assert recreated.note_path.is_file()
