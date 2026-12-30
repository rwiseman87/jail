"""Project brief, notes, and the context bundle generated for every run."""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

from jail.config import ConfigError
from jail.fsutil import atomic_write_text
from jail.paths import Paths

BRIEF_TEMPLATE = """# Project brief: {project}

Describe the project's goal, current status, conventions, and important constraints.
Both agents get this file through the generated context bundle.
"""

NOTE_LIMIT = 20


def context_bundle(paths: Paths, project: str, max_notes: int = NOTE_LIMIT) -> str:
    """Render the brief and recent notes into one markdown file."""
    sections: list[str] = [f"# Project context: {project}"]
    brief_text = (read_text_lenient(paths.brief_file(project)) or "").strip()
    sections.append("## Brief\n\n" + (brief_text or "_No project brief yet._"))
    notes = recent_notes(paths, project, limit=max_notes)
    if notes:
        body = "\n\n".join(f"### {stamp}\n\n{text.strip()}" for stamp, _, text in notes)
    else:
        body = "_No project notes yet._"
    sections.append("## Notes\n\n" + body)
    return "\n\n".join(sections) + "\n"


def read_text_lenient(path: Path) -> str | None:
    """A brief or note's text, or None if it can't be read. Bytes that aren't UTF-8
    become U+FFFD, so one badly encoded file never stops a launch.
    """
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def write_context(paths: Paths, project: str) -> Path:
    """Write the context bundle outside the project home, for its read-only mount."""
    target = paths.context_file(project)
    atomic_write_text(target, context_bundle(paths, project), within=paths.project_dir(project))
    return target


def _note_files(paths: Paths, project: str) -> list[Path]:
    root = paths.notes_dir(project)
    if not root.is_dir():
        return []
    return sorted(root.glob("*.md"), key=lambda path: path.name, reverse=True)


def recent_notes(
    paths: Paths, project: str, limit: int = NOTE_LIMIT
) -> list[tuple[str, Path, str]]:
    """Newest notes first: (timestamp-ish filename, path, text)."""
    notes: list[tuple[str, Path, str]] = []
    for path in _note_files(paths, project):
        text = read_text_lenient(path)
        if text is None:
            continue
        notes.append((path.stem, path, text))
        if len(notes) >= limit:
            break
    return notes


def _slug(text: str, limit: int = 32) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return slug[:limit].rstrip("-") or "note"


def add_note(paths: Paths, project: str, text: str) -> Path:
    """Store one timestamped note. The filename sorts chronologically."""
    content = text.strip()
    if not content:
        raise ConfigError("note text is empty")
    root = paths.notes_dir(project)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = root / f"{stamp}-{_slug(content)}-{secrets.token_hex(2)}.md"
    atomic_write_text(path, content + "\n")
    return path


def brief_template(project: str) -> str:
    return BRIEF_TEMPLATE.format(project=project)
