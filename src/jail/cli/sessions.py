"""Session management: list, search, name, fork and prune saved agent sessions."""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Iterable

import click

from jail.agents import REGISTRY
from jail.cli import common
from jail.config import AGENTS
from jail.paths import Environment
from jail.sessions import (
    SessionError,
    SessionInfo,
    list_named,
    now_iso,
    remove_named,
    save_named,
    search_session_file,
    validate_name,
)

NamedSession = tuple[str, str]  # (name, agent)


def all_sessions(env: Environment, project: str, agents: Iterable[str]) -> list[SessionInfo]:
    result: list[SessionInfo] = []
    for agent in agents:
        result.extend(REGISTRY[agent].sessions(env.paths, project))  # type: ignore[index]
    return sorted(result, key=lambda session: session.updated, reverse=True)


def _selected_agents(agent: str | None) -> tuple[str, ...]:
    if agent is None:
        return AGENTS
    if agent not in REGISTRY:
        raise SessionError(f"unknown agent {agent!r}")
    return (agent,)


def _find_session(
    env: Environment, project: str, agents: Iterable[str], reference: str
) -> tuple[str, SessionInfo]:
    from jail.sessions import lookup_named

    # Named references are project-scoped and include the agent they belong to.
    for candidate in agents:
        named = lookup_named(env.paths.project_dir(project), reference, candidate)
        if named is not None:
            for session in REGISTRY[candidate].sessions(env.paths, project):  # type: ignore[index]
                if session.id == named.session_id:
                    return candidate, session
            raise SessionError(
                f"named session {reference!r} points to a missing {candidate} session "
                f"({named.session_id})"
            )

    matches: list[SessionInfo] = []
    for session in all_sessions(env, project, agents):
        if session.id == reference or session.id.startswith(reference):
            matches.append(session)
    if not matches:
        raise SessionError(f"no session matching {reference!r} in project {project}")
    if len(matches) > 1:
        labels = ", ".join(f"{m.agent}:{m.id[:12]}" for m in matches[:5])
        raise SessionError(
            f"{reference!r} matches more than one session ({labels}); be more specific or pass "
            "--agent"
        )
    return matches[0].agent, matches[0]


@click.group(name="session")
def session_group() -> None:
    """List, search, name, fork and prune saved sessions."""


@session_group.command(name="list")
@common.project_option
@click.option("--agent", type=click.Choice(AGENTS), help="Only this agent.")
@click.option("--json", "as_json", is_flag=True, help="Print JSON.")
@click.pass_obj
def session_list(
    env: Environment, project_name: str | None, agent: str | None, as_json: bool
) -> None:
    """List saved sessions in a project."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    named = list_named(env.paths.project_dir(project))
    by_session = {(entry.agent, entry.session_id): name for name, entry in named.items()}
    sessions = all_sessions(env, project, _selected_agents(agent))
    if as_json:
        click.echo(
            json.dumps(
                [
                    {
                        "agent": s.agent,
                        "id": s.id,
                        "name": by_session.get((s.agent, s.id)),
                        "cwd": s.cwd,
                        "updated": s.updated,
                        "size": s.size,
                    }
                    for s in sessions
                ],
                indent=2,
            )
        )
        return
    if not sessions:
        click.echo(f"no sessions in project {project}")
        return
    for s in sessions:
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(s.updated))
        name = by_session.get((s.agent, s.id))
        label = f" [{name}]" if name else ""
        click.echo(f"{s.agent:6}  {s.id[:12]}{label}  {stamp}  {s.cwd or '-'}")


@session_group.command(name="search")
@click.argument("query")
@common.project_option
@click.option("--agent", type=click.Choice(AGENTS), help="Only this agent.")
@click.option("--limit", default=5, show_default=True, type=click.IntRange(1, 50))
@click.pass_obj
def session_search(
    env: Environment, query: str, project_name: str | None, agent: str | None, limit: int
) -> None:
    """Search session transcripts for a string."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    sessions = all_sessions(env, project, _selected_agents(agent))
    found = False
    for s in sessions:
        matches = search_session_file(s.path, query, limit=limit)
        for line_number, text in matches:
            found = True
            click.echo(f"{s.agent}:{s.id[:12]}:{line_number}: {text}")
    if not found:
        click.echo(f"no matches for {query!r} in project {project}")


@session_group.command(name="name")
@click.argument("name")
@click.argument("reference")
@common.project_option
@click.option("--agent", type=click.Choice(AGENTS), help="Only this agent.")
@click.option("--replace", is_flag=True, help="Replace an existing name.")
@click.pass_obj
def session_name(
    env: Environment,
    name: str,
    reference: str,
    project_name: str | None,
    agent: str | None,
    replace: bool,
) -> None:
    """Give a session a memorable NAME."""
    validate_name(name)
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    project_dir = env.paths.project_dir(project)
    if not replace and name in list_named(project_dir):
        raise SessionError(f"session name {name!r} already exists; pass --replace to overwrite")
    matched_agent, session = _find_session(env, project, _selected_agents(agent), reference)
    from jail.sessions import NamedSession

    save_named(
        project_dir,
        name,
        NamedSession(name=name, agent=matched_agent, session_id=session.id, created_at=now_iso()),
    )
    click.echo(f"named {matched_agent} session {session.id[:12]} as {name!r}")


@session_group.command(name="unname")
@click.argument("name")
@common.project_option
@click.pass_obj
def session_unname(env: Environment, name: str, project_name: str | None) -> None:
    """Remove a session name (the session itself stays)."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    if not remove_named(env.paths.project_dir(project), name):
        raise SessionError(f"no named session {name!r} in project {project}")
    click.echo(f"removed name {name!r}")


@session_group.command(name="fork")
@click.argument("reference")
@common.project_option
@click.option("--agent", type=click.Choice(AGENTS), help="Only this agent.")
@click.option("--name", "new_name", help="Also give the fork a name.")
@click.pass_obj
def session_fork(
    env: Environment,
    reference: str,
    project_name: str | None,
    agent: str | None,
    new_name: str | None,
) -> None:
    """Copy a session to a new id without changing the original."""
    if new_name is not None:
        validate_name(new_name)
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    project_dir = env.paths.project_dir(project)
    if new_name is not None and new_name in list_named(project_dir):
        raise SessionError(f"session name {new_name!r} already exists")
    matched_agent, session = _find_session(env, project, _selected_agents(agent), reference)
    forked = REGISTRY[matched_agent].fork_session(env.paths, project, session)  # type: ignore[index]
    if new_name is not None:
        from jail.sessions import NamedSession

        save_named(
            project_dir,
            new_name,
            NamedSession(
                name=new_name,
                agent=matched_agent,
                session_id=forked.id,
                created_at=now_iso(),
            ),
        )
    click.echo(f"forked {matched_agent} session {session.id[:12]} -> {forked.id[:12]}")
    if new_name is not None:
        click.echo(f"named the fork {new_name!r}")


@session_group.command(name="prune")
@common.project_option
@click.option(
    "--older-than",
    "days",
    type=click.FloatRange(min=0.001),
    default=30.0,
    show_default=True,
    help="Delete sessions last modified more than this many days ago.",
)
@click.option("--agent", type=click.Choice(AGENTS), help="Only this agent.")
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
@click.pass_obj
def session_prune(
    env: Environment, project_name: str | None, days: float, agent: str | None, yes: bool
) -> None:
    """Delete old sessions and any names pointing at them."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    cutoff = time.time() - days * 86400
    sessions = [
        s for s in all_sessions(env, project, _selected_agents(agent)) if s.updated < cutoff
    ]
    if not sessions:
        click.echo(f"no sessions older than {days:g} days in project {project}")
        return
    if not yes:
        click.confirm(f"delete {len(sessions)} session(s)?", abort=True)
    project_dir = env.paths.project_dir(project)
    deleted_ids = {(s.agent, s.id) for s in sessions}
    for session in sessions:
        with contextlib.suppress(FileNotFoundError):
            session.path.unlink()
        click.echo(f"deleted {session.agent}:{session.id[:12]}")
    for name, entry in list_named(project_dir).items():
        if (entry.agent, entry.session_id) in deleted_ids:
            remove_named(project_dir, name)
            click.echo(f"removed name {name!r}")


COMMANDS: tuple[click.Command, ...] = (session_group,)
