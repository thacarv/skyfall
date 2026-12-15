"""Secretary note writer producing YAML-frontmattered Markdown + saved screenshots."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import yaml

from skyfall.capture import CapturedFrame
from skyfall.router import ProposedNote, SkyfallDecision


@dataclass(frozen=True)
class SavedNoteResult:
    """Paths created when persisting a visual secretary note."""

    note_path: Path
    screenshot_path: Path


def _slugify(text: str, max_len: int = 48) -> str:
    ascii_ish = re.sub(r"[^a-zA-Z0-9_-]+", "-", text.strip().lower()).strip("-")
    return (ascii_ish[:max_len] or "nota").strip("-")


def save_secretary_note(
    notes_dir: Path,
    frame: CapturedFrame,
    prompt: str,
    decision: SkyfallDecision,
    now: datetime | None = None,
    assets_dir: Path | None = None,
) -> SavedNoteResult:
    """Persist screenshot in `assets_dir` (default `notes_dir/assets`) and Markdown note in `notes_dir`."""
    ts = now or datetime.now(timezone.utc).astimezone()
    stamp = ts.strftime("%Y-%m-%d_%H-%M-%S")

    note: ProposedNote = decision.note or ProposedNote(
        title=prompt[:60] or "Nota Visual",
        summary=decision.answer,
    )
    slug = _slugify(note.title or prompt)

    notes_dir.mkdir(parents=True, exist_ok=True)
    target_assets_dir = assets_dir or (notes_dir / "assets")
    target_assets_dir.mkdir(parents=True, exist_ok=True)

    screenshot_filename = f"{stamp}_{slug}.jpg"
    screenshot_path = target_assets_dir / screenshot_filename
    img_bytes, _, _, _ = frame.prepare_for_vlm(max_side=0, quality=90)
    screenshot_path.write_bytes(img_bytes)

    try:
        rel_link = PurePosixPath(
            Path(os.path.relpath(screenshot_path, notes_dir)).as_posix()
        ).as_posix()
    except ValueError:
        rel_link = screenshot_path.as_posix()

    frontmatter = {
        "created_at": ts.isoformat(timespec="seconds"),
        "source": "skyfall",
        "provider": decision.provider,
        "model": decision.model,
        "active_window": frame.active_window or "unknown",
        "process_name": frame.process_name or "unknown",
        "tags": note.tags or ["skyfall"],
        "screenshot": rel_link,
    }
    yaml_header = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()

    lines: list[str] = [
        "---",
        yaml_header,
        "---",
        "",
        f"# {note.title}",
        "",
        f"> **Pedido:** {prompt}",
        "",
        note.summary.strip() or decision.answer.strip(),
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

    note_path = notes_dir / f"{stamp}_{slug}.md"
    note_path.write_text("\n".join(lines), encoding="utf-8")
    return SavedNoteResult(note_path=note_path, screenshot_path=screenshot_path)
