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


def test_transient_window_detection_skips_tray_and_hud_but_keeps_file_explorer() -> None:
    from skyfall.win32_utils import ForegroundWindowInfo, _is_transient_window

    tray_overflow = ForegroundWindowInfo("", "explorer.exe", (1200, 800, 1450, 960))
    assert _is_transient_window(tray_overflow, "TopLevelWindowForOverflowXamlIsland") is True
    assert _is_transient_window(tray_overflow, "NotifyIconOverflowWindow") is True
    assert _is_transient_window(tray_overflow, "Shell_TrayWnd") is True
    assert _is_transient_window(tray_overflow, "#32768") is True
    assert _is_transient_window(tray_overflow, "Windows.UI.Core.CoreWindow") is True

    hud_orb = ForegroundWindowInfo("Skyfall", "skyfall_desktop.exe", (1500, 900, 1600, 1000))
    assert _is_transient_window(hud_orb, "FLUTTER_RUNNER_WIN32_WINDOW") is True

    real_folder = ForegroundWindowInfo("skyfall", "explorer.exe", (100, 100, 1100, 800))
    assert _is_transient_window(real_folder, "CabinetWClass") is False

    editor = ForegroundWindowInfo("router.py - skyfall", "Code.exe", (0, 0, 1920, 1040))
    assert _is_transient_window(editor, "Chrome_WidgetWin_1") is False


def test_get_active_user_window_info_walks_z_order_skipping_overlays_and_cloaked(monkeypatch) -> None:
    import types
    from skyfall import win32_utils
    from skyfall.win32_utils import ForegroundWindowInfo

    # Fake Z-order: 100(tray) -> 101(toolwindow) -> 102(cloaked) -> 103(hud) -> 104(VS Code) -> 105(Progman)
    z_next = {100: 101, 101: 102, 102: 103, 103: 104, 104: 105, 105: 0}
    meta = {
        100: (ForegroundWindowInfo("", "explorer.exe", (1200, 800, 1450, 960)), "TopLevelWindowForOverflowXamlIsland", 200),
        101: (ForegroundWindowInfo("Tooltip", "Code.exe", (0, 0, 300, 100)), "ToolClass", 300),
        102: (ForegroundWindowInfo("Hidden Desktop App", "chrome.exe", (0, 0, 1920, 1080)), "Chrome_WidgetWin_1", 400),
        103: (ForegroundWindowInfo("Skyfall", "skyfall_desktop.exe", (1500, 900, 1600, 1000)), "FLUTTER", 500),
        104: (ForegroundWindowInfo("main.py - skyfall", "Code.exe", (0, 0, 1920, 1040)), "Chrome_WidgetWin_1", 600),
        105: (ForegroundWindowInfo("Program Manager", "explorer.exe", (0, 0, 1920, 1080)), "Progman", 200),
    }
    fg_state = {"hwnd": 100}

    class FakeUser32:
        def GetForegroundWindow(self):
            return fg_state["hwnd"]

        def GetTopWindow(self, _):
            return 101

        def IsWindow(self, hwnd):
            return hwnd in meta

        def IsWindowVisible(self, hwnd):
            return hwnd in meta

        def IsIconic(self, _hwnd):
            return False

        def GetWindowLongW(self, hwnd, _idx):
            return 0x00000080 if hwnd == 101 else 0

        def GetWindow(self, hwnd, _cmd):
            return z_next.get(hwnd, 0)

    fake_ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(user32=FakeUser32()))
    monkeypatch.setattr(win32_utils, "IS_WINDOWS", True)
    monkeypatch.setattr(win32_utils, "_WIN32_TYPES_CONFIGURED", True)
    monkeypatch.setattr(win32_utils, "ctypes", fake_ctypes)
    monkeypatch.setattr(win32_utils, "set_dpi_aware", lambda: None)
    monkeypatch.setattr(win32_utils, "_read_window_metadata", lambda hwnd: meta[hwnd])
    monkeypatch.setattr(win32_utils, "_is_dwm_cloaked", lambda hwnd: hwnd == 102)

    found = win32_utils.get_active_user_window_info()
    assert found.process_name == "Code.exe"
    assert found.title == "main.py - skyfall"

    # Also verify dead foreground hwnd falls back to GetTopWindow(None)
    fg_state["hwnd"] = 999
    assert win32_utils.get_active_user_window_info().title == "main.py - skyfall"
