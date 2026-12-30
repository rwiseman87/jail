"""Agent-neutral session records, named sessions, search, fork and prune.

Each agent module knows where its session files live and their format; this
module provides the shared types and the project-level named-session table.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jail.fsutil import atomic_write_text

SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class SessionError(Exception):
    """A session or session name is invalid or unavailable."""


@dataclass(frozen=True)
class SessionInfo:
    agent: str
    id: str
    path: Path
    cwd: str | None
    updated: float
    size: int

    @property
    def label(self) -> str:
        return self.id[:12] or self.path.stem


@dataclass(frozen=True)
class NamedSession:
    name: str
    agent: str
    session_id: str
    created_at: str


def validate_name(name: str) -> str:
    if not SAFE_NAME.fullmatch(name):
        raise SessionError(
            "session name must use 1-64 letters, digits, dots, dashes or underscores"
        )
    return name


def named_file(project_dir: Path) -> Path:
    return project_dir / "named-sessions.json"


def _load_named_raw(project_dir: Path) -> dict[str, dict[str, Any]]:
    path = named_file(project_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    raw = data.get("sessions", data)
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def list_named(project_dir: Path) -> dict[str, NamedSession]:
    result: dict[str, NamedSession] = {}
    for name, entry in _load_named_raw(project_dir).items():
        agent = entry.get("agent")
        session_id = entry.get("sessionId") or entry.get("session_id")
        if isinstance(agent, str) and isinstance(session_id, str):
            result[name] = NamedSession(
                name=name,
                agent=agent,
                session_id=session_id,
                created_at=str(entry.get("createdAt") or entry.get("created_at") or ""),
            )
    return result


def save_named(project_dir: Path, name: str, session: NamedSession) -> None:
    raw = _load_named_raw(project_dir)
    raw[name] = {
        "agent": session.agent,
        "sessionId": session.session_id,
        "createdAt": session.created_at,
    }
    atomic_write_text(named_file(project_dir), json.dumps({"sessions": raw}, indent=2) + "\n")


def remove_named(project_dir: Path, name: str) -> bool:
    raw = _load_named_raw(project_dir)
    if name not in raw:
        return False
    del raw[name]
    atomic_write_text(named_file(project_dir), json.dumps({"sessions": raw}, indent=2) + "\n")
    return True


def lookup_named(project_dir: Path, name: str, agent: str) -> NamedSession | None:
    named = list_named(project_dir).get(name)
    if named is None:
        return None
    if named.agent != agent:
        raise SessionError(
            f"session {name!r} belongs to {named.agent}, not {agent}; "
            "use it with the matching agent or pick another name"
        )
    return named


def new_session_id() -> str:
    return str(uuid.uuid4())


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def search_session_file(path: Path, query: str, limit: int = 5) -> list[tuple[int, str]]:
    """Matching lines with their 1-based line numbers, truncated for display."""
    matches: list[tuple[int, str]] = []
    needle = query.casefold()
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for number, line in enumerate(handle, 1):
                if needle in line.casefold():
                    text = line.strip()
                    matches.append((number, text[:240]))
                    if len(matches) >= limit:
                        break
    except OSError:
        return []
    return matches
