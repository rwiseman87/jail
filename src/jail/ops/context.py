"""Briefs and notes, for a project or (project None) the global context."""

from __future__ import annotations

from pathlib import Path

from jail.context import add_note
from jail.fsutil import ensure_private_dir
from jail.paths import Environment


def notes_dir(env: Environment, project: str | None) -> Path:
    return env.paths.global_notes_dir if project is None else env.paths.notes_dir(project)


def save_note(env: Environment, project: str | None, text: str) -> Path:
    """Store a note in the project's notes, or the global ones. Returns its file."""
    if project is None:
        ensure_private_dir(env.paths.home)
    return add_note(notes_dir(env, project), text)
