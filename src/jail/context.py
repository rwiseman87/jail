"""Briefs, notes, and the context bundle generated for every run.

Each project's bundle starts with the global brief and notes, which every
project shares, followed by the project's own.
"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

from jail.config import ConfigError
from jail.fsutil import atomic_write_text, ensure_private_dir
from jail.paths import Paths

BRIEF_TEMPLATE = """# Project brief: {project}

Describe the project's goal, current status, conventions, and important constraints.
Both agents get this file through the generated context bundle.
"""

GLOBAL_BRIEF_TEMPLATE = """# Global brief

Instructions for every project: how you work, conventions, and preferences.
Both agents get this file at the top of every project's context bundle.
"""

NOTE_LIMIT = 20


def read_text_lenient(path: Path) -> str | None:
    """A brief or note's text, or None if it can't be read. Bytes that aren't UTF-8
    become U+FFFD, so one badly encoded file never stops a launch.
    """
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _notes_section(title: str, notes: list[tuple[str, str]]) -> str:
    body = "\n\n".join(f"### {stamp}\n\n{text.strip()}" for stamp, text in notes)
    return f"## {title}\n\n{body}"


def context_bundle(paths: Paths, project: str, max_notes: int = NOTE_LIMIT) -> str:
    """Render the global and project briefs and recent notes into one markdown file.

    The global sections are left out while they are empty, and an unedited global
    brief template counts as empty; the project ones always appear, so an agent can
    tell there is no project brief yet.
    """
    sections: list[str] = [f"# Project context: {project}"]
    global_brief = (read_text_lenient(paths.global_brief_file) or "").strip()
    if global_brief and global_brief != GLOBAL_BRIEF_TEMPLATE.strip():
        sections.append("## Global brief\n\n" + global_brief)
    global_notes = recent_notes(paths.global_notes_dir, limit=max_notes)
    if global_notes:
        sections.append(_notes_section("Global notes", global_notes))
    brief = (read_text_lenient(paths.brief_file(project)) or "").strip()
    sections.append("## Project brief\n\n" + (brief or "_No project brief yet._"))
    project_notes = recent_notes(paths.notes_dir(project), limit=max_notes)
    if project_notes:
        sections.append(_notes_section("Project notes", project_notes))
    else:
        sections.append("## Project notes\n\n_No project notes yet._")
    return "\n\n".join(sections) + "\n"


def write_context(paths: Paths, project: str) -> Path:
    """Write the context bundle outside the project home, for its read-only mount."""
    target = paths.context_file(project)
    atomic_write_text(target, context_bundle(paths, project), within=paths.project_dir(project))
    return target


def recent_notes(root: Path, limit: int = NOTE_LIMIT) -> list[tuple[str, str]]:
    """The notes in root, newest first: (timestamp-ish filename, text)."""
    if not root.is_dir():
        return []
    notes: list[tuple[str, str]] = []
    for path in sorted(root.glob("*.md"), key=lambda path: path.name, reverse=True):
        text = read_text_lenient(path)
        if text is None:
            continue
        notes.append((path.stem, text))
        if len(notes) >= limit:
            break
    return notes


def _slug(text: str, limit: int = 32) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return slug[:limit].rstrip("-") or "note"


def add_note(root: Path, text: str) -> Path:
    """Store one timestamped note in root. The filename sorts chronologically."""
    content = text.strip()
    if not content:
        raise ConfigError("note text is empty")
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = root / f"{stamp}-{_slug(content)}-{secrets.token_hex(2)}.md"
    atomic_write_text(path, content + "\n")
    return path


def brief_file(paths: Paths, project: str | None) -> Path:
    """The project's brief, or the global one for project None."""
    return paths.global_brief_file if project is None else paths.brief_file(project)


def write_brief(paths: Paths, project: str | None, text: str) -> Path:
    """Replace the project's brief (the global one for project None) with text."""
    if project is None:
        ensure_private_dir(paths.home)
    path = brief_file(paths, project)
    atomic_write_text(path, text)
    return path


def brief_template(project: str | None) -> str:
    """The new brief's text: the global brief's for project None."""
    if project is None:
        return GLOBAL_BRIEF_TEMPLATE
    return BRIEF_TEMPLATE.format(project=project)
