"""Secretary note and automatic screen-history writer with retention pruning."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

import yaml

from skyfall.capture import CapturedFrame
from skyfall.router import ProposedNote, SkyfallDecision


@dataclass(frozen=True)
class SavedNoteResult:
    """Paths created when persisting a visual secretary note or history entry."""

    note_path: Path
    screenshot_path: Path


def _format_blockquote(label: str, text: str) -> list[str]:
    lines = text.splitlines() or [""]
    return [f"> **{label}:** {line}" if idx == 0 else f"> {line}" for idx, line in enumerate(lines)]


def _compute_rel_link(screenshot_path: Path, base_dir: Path) -> str:
    try:
        return PurePosixPath(
            Path(os.path.relpath(screenshot_path, base_dir)).as_posix()
        ).as_posix()
    except ValueError:
        return screenshot_path.as_posix()


def _fallback_title(prompt: str) -> str:
    return " ".join(prompt.split())[:60] or "Nota Visual"


def _resolve_note_fields(
    prompt: str,
    decision: SkyfallDecision,
    kind: str,
) -> ProposedNote:
    if kind == "history" and not decision.should_save_note:
        return ProposedNote(
            title=_fallback_title(prompt),
            summary=decision.answer,
            tags=["skyfall", "history"],
        )
    if decision.note is not None:
        return decision.note
    return ProposedNote(
        title=_fallback_title(prompt),
        summary=decision.answer,
        tags=["skyfall", "history"] if kind == "history" else ["skyfall"],
    )


def _is_history_markdown(md_path: Path) -> bool:
    try:
        raw = md_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    if not raw.startswith("---"):
        return False
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return False
    try:
        meta = yaml.safe_load(parts[1])
    except Exception:
        return False
    return isinstance(meta, dict) and meta.get("kind") == "history"


def _slugify(text: str, max_len: int = 48) -> str:
    ascii_ish = re.sub(r"[^a-zA-Z0-9_-]+", "-", text.strip().lower()).strip("-")
    return (ascii_ish[:max_len] or "nota").strip("-")


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    candidate = directory / f"{stem}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


def _write_markdown_note(
    target_dir: Path,
    frame: CapturedFrame,
    prompt: str,
    decision: SkyfallDecision,
    *,
    now: datetime | None,
    assets_dir: Path | None,
    kind: str,
    image_prefix: str,
    max_side: int,
    quality: int,
) -> SavedNoteResult:
    ts = now or datetime.now(timezone.utc).astimezone()
    stamp = ts.strftime("%Y-%m-%d_%H-%M-%S")

    note = _resolve_note_fields(prompt, decision, kind)
    slug = _slugify(note.title or prompt)

    target_dir.mkdir(parents=True, exist_ok=True)
    target_assets_dir = assets_dir or (target_dir / "assets")
    target_assets_dir.mkdir(parents=True, exist_ok=True)

    screenshot_path = _unique_path(target_assets_dir, f"{image_prefix}{stamp}_{slug}", ".jpg")
    img_bytes, _, _, _ = frame.prepare_for_vlm(max_side=max_side, quality=quality)
    screenshot_path.write_bytes(img_bytes)

    rel_link = _compute_rel_link(screenshot_path, target_dir)

    frontmatter: dict[str, Any] = {
        "created_at": ts.isoformat(timespec="seconds"),
        "source": "skyfall",
        "kind": kind,
        "provider": decision.provider,
        "model": decision.model,
        "active_window": frame.active_window or "unknown",
        "process_name": frame.process_name or "unknown",
        "tags": note.tags or (["skyfall", "history"] if kind == "history" else ["skyfall"]),
        "screenshot": rel_link,
    }
    if kind == "note":
        frontmatter.pop("kind", None)
    yaml_header = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()

    body_text = decision.answer.strip() if kind == "history" else (note.summary.strip() or decision.answer.strip())
    lines: list[str] = [
        "---",
        yaml_header,
        "---",
        "",
        f"# {note.title}",
        "",
        *_format_blockquote("Pedido", prompt),
        "",
        body_text,
        "",
    ]

    if note.action_items:
        lines.append("## Próximas ações")
        for item in note.action_items:
            lines.append(f"- [ ] {item}")
        lines.append("")

    lines.extend(
        [
            "## Screenshot capturado",
            f"![{note.title}]({rel_link})",
            "",
        ]
    )

    note_path = _unique_path(target_dir, f"{stamp}_{slug}", ".md")
    note_path.write_text("\n".join(lines), encoding="utf-8")
    return SavedNoteResult(note_path=note_path, screenshot_path=screenshot_path)


def build_note_view(
    saved: SavedNoteResult,
    frame: CapturedFrame,
    prompt: str,
    decision: SkyfallDecision,
    *,
    created_at: str = "",
    home_hub_url: str = "",
) -> dict[str, Any]:
    """Build structured metadata + clean Markdown body for the embedded note reader."""
    note: ProposedNote = decision.note or ProposedNote(
        title=_fallback_title(prompt),
        summary=decision.answer,
    )
    body_lines: list[str] = [
        f"# {note.title}",
        "",
        *_format_blockquote("Pedido", prompt),
        "",
        note.summary.strip() or decision.answer.strip(),
    ]
    if note.action_items:
        body_lines.extend(["", "## Próximas ações"])
        body_lines.extend(f"- [ ] {item}" for item in note.action_items)

    hub_link = ""
    if home_hub_url:
        hub_link = f"{home_hub_url.rstrip('/')}/notes?file={quote(saved.note_path.name)}"

    return {
        "title": note.title,
        "markdown_body": "\n".join(body_lines),
        "note_path": str(saved.note_path),
        "screenshot_path": str(saved.screenshot_path),
        "home_hub_url": hub_link,
        "meta": {
            "provider": decision.provider,
            "model": decision.model,
            "active_window": frame.active_window or "Desktop",
            "process_name": frame.process_name or "-",
            "created_at": created_at
            or datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "tags": note.tags or ["skyfall"],
        },
    }


def save_secretary_note(
    notes_dir: Path,
    frame: CapturedFrame,
    prompt: str,
    decision: SkyfallDecision,
    now: datetime | None = None,
    assets_dir: Path | None = None,
) -> SavedNoteResult:
    """Persist screenshot in `assets_dir` (default `notes_dir/assets`) and Markdown note in `notes_dir`."""
    return _write_markdown_note(
        notes_dir,
        frame,
        prompt,
        decision,
        now=now,
        assets_dir=assets_dir,
        kind="note",
        image_prefix="",
        max_side=0,
        quality=90,
    )


def save_history_turn(
    history_dir: Path,
    frame: CapturedFrame,
    prompt: str,
    decision: SkyfallDecision,
    *,
    now: datetime | None = None,
    assets_dir: Path | None = None,
    existing_note: SavedNoteResult | None = None,
) -> SavedNoteResult:
    """Persist or append a screen-history turn without polluting curated secretary notes."""
    ts = now or datetime.now(timezone.utc).astimezone()
    if existing_note is not None and existing_note.note_path.is_file():
        addition_lines = [
            "",
            "---",
            "",
            f"### Continuação ({ts:%H:%M:%S} · {decision.provider}:{decision.model})",
            "",
            *_format_blockquote("Pedido", prompt),
            "",
            decision.answer.strip() or "(sem resposta)",
            "",
        ]
        with existing_note.note_path.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(addition_lines))
        return existing_note

    return _write_markdown_note(
        history_dir,
        frame,
        prompt,
        decision,
        now=ts,
        assets_dir=assets_dir,
        kind="history",
        image_prefix="hist_",
        max_side=1280,
        quality=80,
    )


def prune_old_history(
    history_dir: Path,
    *,
    assets_dir: Path | None = None,
    retention_days: int = 30,
    now: datetime | None = None,
) -> int:
    """Remove expired history `.md` files and unreferenced `hist_*.jpg` screenshots."""
    if retention_days <= 0 or not history_dir.is_dir():
        return 0

    ref_ts = (now or datetime.now(timezone.utc)).timestamp()
    cutoff = ref_ts - (retention_days * 86400)
    removed = 0

    for md_file in list(history_dir.glob("*.md")):
        try:
            if md_file.stat().st_mtime < cutoff and _is_history_markdown(md_file):
                md_file.unlink()
                removed += 1
        except OSError:
            continue

    target_assets_dir = assets_dir or (history_dir / "assets")
    if not target_assets_dir.is_dir():
        return removed

    referenced_hist: set[str] = set()
    for md_file in history_dir.glob("*.md"):
        try:
            text = md_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in re.findall(r"hist_[^\s)\"']+\.jpg", text):
            referenced_hist.add(Path(match).name)

    for img_file in list(target_assets_dir.glob("hist_*.jpg")):
        if img_file.name in referenced_hist:
            continue
        try:
            if img_file.stat().st_mtime < cutoff:
                img_file.unlink()
                removed += 1
        except OSError:
            continue

    return removed
