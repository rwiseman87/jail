"""Session management: list, search, name, fork and prune saved agent sessions."""

from __future__ import annotations

import json
import time

import click

from jail.cli import common
from jail.config import AGENTS
from jail.ops.sessions import (
    all_sessions,
    delete_sessions,
    fork_session,
    name_session,
    old_sessions,
    search_sessions,
    session_dict,
    session_names,
    unname_session,
)
from jail.paths import Environment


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
    project, _ = common.resolve_project(env, project_name)
    by_session = session_names(env, project)
    sessions = all_sessions(env, project, agent)
    if as_json:
        click.echo(
            json.dumps(
                [session_dict(s, by_session.get((s.agent, s.id))) for s in sessions], indent=2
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
    project, _ = common.resolve_project(env, project_name)
    found = search_sessions(env, project, query, agent, limit)
    for s, matches in found:
        for line_number, text in matches:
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
    project, _ = common.resolve_project(env, project_name)
    matched_agent, session = name_session(env, project, name, reference, agent, replace)
    click.echo(f"named {matched_agent} session {session.id[:12]} as {name!r}")


@session_group.command(name="unname")
@click.argument("name")
@common.project_option
@click.pass_obj
def session_unname(env: Environment, name: str, project_name: str | None) -> None:
    """Remove a session name (the session itself stays)."""
    project, _ = common.resolve_project(env, project_name)
    unname_session(env, project, name)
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
    project, _ = common.resolve_project(env, project_name)
    matched_agent, session, forked = fork_session(env, project, reference, agent, new_name)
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
    project, _ = common.resolve_project(env, project_name)
    sessions = old_sessions(env, project, days, agent)
    if not sessions:
        click.echo(f"no sessions older than {days:g} days in project {project}")
        return
    if not yes:
        click.confirm(f"delete {len(sessions)} session(s)?", abort=True)
    removed = delete_sessions(env, project, sessions)
    for session in sessions:
        click.echo(f"deleted {session.agent}:{session.id[:12]}")
    for name in removed:
        click.echo(f"removed name {name!r}")


COMMANDS: tuple[click.Command, ...] = (session_group,)
