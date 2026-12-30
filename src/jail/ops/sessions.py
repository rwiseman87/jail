"""Saved agent sessions: list, look up, name, fork and prune."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Iterable
from typing import Any

from jail.agents import REGISTRY
from jail.config import AGENTS, Agent
from jail.ops.projects import require_project
from jail.paths import Environment
from jail.sessions import (
    NamedSession,
    SessionError,
    SessionInfo,
    list_named,
    lookup_named,
    now_iso,
    remove_named,
    require_session_file,
    save_named,
    search_session_file,
    validate_name,
)


def selected_agents(agent: str | None) -> tuple[Agent, ...]:
    """Every agent, or only agent."""
    if agent is None:
        return AGENTS
    if agent not in REGISTRY:
        raise SessionError(f"unknown agent {agent!r}")
    return (agent,)


def all_sessions(env: Environment, project: str, agent: str | None = None) -> list[SessionInfo]:
    """Every agent's saved sessions in project (or only agent's), newest first."""
    result: list[SessionInfo] = []
    for each in selected_agents(agent):
        result.extend(REGISTRY[each].sessions(env.paths, project))
    return sorted(result, key=lambda session: session.updated, reverse=True)


def session_dict(session: SessionInfo, name: str | None) -> dict[str, Any]:
    """A session as `jail session list --json` and the console show it."""
    return {
        "agent": session.agent,
        "id": session.id,
        "name": name,
        "cwd": session.cwd,
        "updated": session.updated,
        "size": session.size,
    }


def session_names(env: Environment, project: str) -> dict[tuple[str, str], str]:
    """Each named session's name, by (agent, session id)."""
    named = list_named(env.paths.project_dir(project))
    return {(entry.agent, entry.session_id): name for name, entry in named.items()}


def named_session(env: Environment, project: str, name: str, agent: Agent) -> SessionInfo | None:
    """The session name is bound to, if it is agent's; None if name is not bound."""
    named = lookup_named(env.paths.project_dir(project), name, agent)
    if named is None:
        return None
    for session in REGISTRY[agent].sessions(env.paths, project):
        if session.id == named.session_id:
            return session
    raise SessionError(
        f"named session {name!r} points to a missing {agent} session ({named.session_id})"
    )


def bind_session_name(env: Environment, project: str, name: str, session: SessionInfo) -> None:
    """Point name at session, replacing whatever it pointed at."""
    save_named(
        env.paths.project_dir(project),
        name,
        NamedSession(name=name, agent=session.agent, session_id=session.id, created_at=now_iso()),
    )


def find_session(
    env: Environment, project: str, agent: str | None, reference: str
) -> tuple[Agent, SessionInfo]:
    """The session a name, an id or an unambiguous id prefix refers to, and its agent."""
    agents = selected_agents(agent)
    # Named references are project-scoped and record the agent they belong to. With
    # --agent given, named_session refuses a name that belongs to another.
    named = list_named(env.paths.project_dir(project)).get(reference)
    if named is not None:
        owner = named.agent if agent is None else agents[0]
        session = named_session(env, project, reference, owner)
        if session is not None:
            return owner, session

    matches = [
        session
        for session in all_sessions(env, project, agent)
        if session.id == reference or session.id.startswith(reference)
    ]
    if not matches:
        raise SessionError(f"no session matching {reference!r} in project {project}")
    if len(matches) > 1:
        labels = ", ".join(f"{m.agent}:{m.id[:12]}" for m in matches[:5])
        raise SessionError(
            f"{reference!r} matches more than one session ({labels}); be more specific or pass "
            "--agent"
        )
    return matches[0].agent, matches[0]


def session_by_id(env: Environment, project: str, agent: Agent, session_id: str) -> SessionInfo:
    """agent's session with exactly this id, for `--resume`."""
    for session in REGISTRY[agent].sessions(env.paths, project):
        if session.id == session_id:
            return session
    raise SessionError(f"no {agent} session {session_id!r} in project {project}")


def name_session(
    env: Environment,
    project: str,
    name: str,
    reference: str,
    agent: str | None = None,
    replace: bool = False,
) -> tuple[Agent, SessionInfo]:
    """Give the session reference refers to a name. Returns its agent and the session."""
    validate_name(name)
    require_project(env, project)
    if not replace and name in list_named(env.paths.project_dir(project)):
        raise SessionError(f"session name {name!r} already exists; pass --replace to overwrite")
    matched_agent, session = find_session(env, project, agent, reference)
    bind_session_name(env, project, name, session)
    return matched_agent, session


def unname_session(env: Environment, project: str, name: str) -> None:
    """Remove a session name; the session itself stays."""
    require_project(env, project)
    if not remove_named(env.paths.project_dir(project), name):
        raise SessionError(f"no named session {name!r} in project {project}")


def fork_session(
    env: Environment,
    project: str,
    reference: str,
    agent: str | None = None,
    new_name: str | None = None,
) -> tuple[Agent, SessionInfo, SessionInfo]:
    """Copy a session to a new id, optionally naming the copy.

    Returns:
        The agent, the original session and the copy.
    """
    if new_name is not None:
        validate_name(new_name)
    require_project(env, project)
    if new_name is not None and new_name in list_named(env.paths.project_dir(project)):
        raise SessionError(f"session name {new_name!r} already exists")
    matched_agent, session = find_session(env, project, agent, reference)
    forked = REGISTRY[matched_agent].fork_session(session)
    if new_name is not None:
        bind_session_name(env, project, new_name, forked)
    return matched_agent, session, forked


def old_sessions(
    env: Environment, project: str, days: float, agent: str | None = None
) -> list[SessionInfo]:
    """Sessions last changed more than days ago, for prune to delete."""
    if days <= 0:
        raise SessionError("older-than must be a positive number of days")
    require_project(env, project)
    cutoff = time.time() - days * 86400
    return [s for s in all_sessions(env, project, agent) if s.updated < cutoff]


def delete_sessions(env: Environment, project: str, sessions: Iterable[SessionInfo]) -> list[str]:
    """Delete sessions and the names pointing at them. Returns the names removed."""
    sessions = list(sessions)
    for session in sessions:
        with contextlib.suppress(FileNotFoundError):
            require_session_file(session).unlink()
    project_dir = env.paths.project_dir(project)
    deleted = {(session.agent, session.id) for session in sessions}
    removed: list[str] = []
    for name, entry in list_named(project_dir).items():
        if (entry.agent, entry.session_id) in deleted:
            remove_named(project_dir, name)
            removed.append(name)
    return removed


def search_sessions(
    env: Environment, project: str, query: str, agent: str | None = None, limit: int = 5
) -> list[tuple[SessionInfo, list[tuple[int, str]]]]:
    """The sessions whose transcripts contain query, with up to limit matching lines each."""
    require_project(env, project)
    found = []
    for session in all_sessions(env, project, agent):
        matches = search_session_file(session, query, limit=limit)
        if matches:
            found.append((session, matches))
    return found
