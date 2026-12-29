"""`jail mcp`: the MCP servers every project gets, plus each project's own.

Without -P, the commands work on the shared definition. jail converts the
servers into each agent's own format on every launch.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import click

from jail.agents import REGISTRY, specs
from jail.agents.base import AgentSpec
from jail.cli import common
from jail.config import AGENTS, Agent
from jail.fsutil import require_within
from jail.mcp import (
    MCP_TRANSPORTS,
    Definition,
    McpError,
    build_server,
    load_definition,
    load_project_definition,
    save_definition,
)
from jail.mounts import same_path
from jail.paths import Environment


@click.group(name="mcp")
def mcp_group() -> None:
    """Manage MCP servers: one shared definition, plus servers only one project gets.

    Every project gets the shared servers. -P NAME works on that project's own
    servers instead, which are added on top (and win on a name clash). jail
    converts them into each agent's own format on every launch.
    """


def _project_option[F: Callable[..., Any]](func: F) -> F:
    # Only an explicit -P: $JAIL_PROJECT and default_project pick where agents
    # run, not where a server is stored.
    return click.option(
        "-P",
        "--project",
        "project_name",
        help="Use this project's own servers instead of the shared ones.",
    )(func)


def _target(env: Environment, project_name: str | None) -> Path:
    """The shared definition, or a project's own."""
    if project_name is None:
        return env.paths.shared_mcp_definition
    common.load(env).project(project_name)  # refuses an unknown project
    return env.paths.mcp_definition(project_name)


def _definition(path: Path) -> Definition:
    return load_definition(path) or Definition()


def _save(env: Environment, project_name: str | None, definition: Definition) -> Path:
    path = _target(env, project_name)
    if project_name is not None:
        common.create_project_state(env, project_name)
    save_definition(path, definition)
    return path


def _where(project_name: str | None) -> str:
    return f"project {project_name}" if project_name else "the shared MCP servers"


@mcp_group.command(name="path")
@_project_option
@click.pass_obj
def mcp_path(env: Environment, project_name: str | None) -> None:
    """Print the shared MCP definition's path (or a project's with -P)."""
    click.echo(str(_target(env, project_name)))


@mcp_group.command(name="list")
@_project_option
@click.pass_obj
def mcp_list(env: Environment, project_name: str | None) -> None:
    """List the shared MCP servers, or with -P every server the project gets."""
    shared = _definition(env.paths.shared_mcp_definition)
    own = _definition(_target(env, project_name)) if project_name else Definition()
    for server_name, server in {**shared.mcp_servers, **own.mcp_servers}.items():
        agents = ", ".join(server.agents) if server.enabled else "disabled"
        line = f"{server_name}  {server.type}  {server.summary()}  [{agents}]"
        if project_name:
            line += "  (project)" if server_name in own.mcp_servers else "  (shared)"
        click.echo(line)


@mcp_group.command(name="edit")
@_project_option
@click.pass_obj
def mcp_edit(env: Environment, project_name: str | None) -> None:
    """Open the shared MCP definition (or a project's with -P) in $EDITOR, then validate it."""
    path = _target(env, project_name)
    if not path.exists():
        _save(env, project_name, Definition())
    click.edit(filename=str(path))
    definition = _definition(path)
    click.echo(f"MCP definition OK ({len(definition.mcp_servers)} server(s))")


def _parse_pairs(values: Sequence[str], separator: str, what: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for value in values:
        key, found, rest = value.partition(separator)
        if not found or not key.strip():
            raise McpError(f"{what} {value!r}: expected NAME{separator}VALUE")
        pairs[key.strip()] = rest.strip() if separator == ":" else rest
    return pairs


def _check_transport(transport: str, only: Agent | None) -> None:
    """Refuse a transport some of the server's agents cannot use."""
    unsupported = [a for a in AGENTS if transport not in MCP_TRANSPORTS[a]]
    if only is not None and only in unsupported:
        raise McpError(f"{only} does not support --transport {transport}")
    if only is None and unsupported:
        supported = [a for a in AGENTS if a not in unsupported]
        raise McpError(
            f"--transport {transport} needs --only {supported[0]}: "
            f"{', '.join(unsupported)} does not support {transport}"
        )


@mcp_group.command(name="add")
@click.argument("server_name", metavar="NAME")
@click.argument("command", nargs=-1, type=click.UNPROCESSED)
@click.option("--url", help="HTTP server URL. Without it, give the command after `--`.")
@click.option(
    "--transport",
    type=click.Choice(["http", "sse"]),
    default="http",
    show_default=True,
    help="For --url servers. sse works only in Claude Code (needs --only claude).",
)
@click.option(
    "--header",
    "headers",
    multiple=True,
    metavar="'NAME: VALUE'",
    help="HTTP header (repeatable). Single-quote ${VAR} so your shell leaves it alone.",
)
@click.option(
    "--env",
    "env_pairs",
    multiple=True,
    metavar="KEY=VALUE",
    help="Environment for a command server (repeatable). Use '${VAR}' for secrets.",
)
@click.option("--timeout", type=click.IntRange(min=1), help="Per-request timeout in seconds.")
@click.option(
    "--only", type=click.Choice(AGENTS), help="Give the server to one agent instead of all."
)
@click.option("--replace", is_flag=True, help="Overwrite a server with the same name.")
@_project_option
@click.pass_obj
def mcp_add(
    env: Environment,
    server_name: str,
    command: tuple[str, ...],
    url: str | None,
    transport: str,
    headers: tuple[str, ...],
    env_pairs: tuple[str, ...],
    timeout: int | None,
    only: Agent | None,
    replace: bool,
    project_name: str | None,
) -> None:
    """Add an MCP server for every project (or only one with -P).

    \b
    jail mcp add docs --url https://example.com/mcp --header 'Authorization: Bearer ${TOKEN}'
    jail mcp add fetch -- uvx mcp-server-fetch

    Variables referenced as ${VAR} are forwarded by name at launch. A server
    whose variables are not set is left out of that launch, with a warning.
    """
    if (url is None) == (not command):
        raise McpError("give either --url URL, or the server command after `--`")
    data: dict[str, Any] = {}
    if url is not None:
        _check_transport(transport, only)
        data.update(type=transport, url=url, headers=_parse_pairs(headers, ":", "--header"))
        if env_pairs:
            raise McpError("--env is for command servers; use --header for --url servers")
    else:
        data.update(type="stdio", command=command[0], args=list(command[1:]))
        data["env"] = _parse_pairs(env_pairs, "=", "--env")
        if headers:
            raise McpError("--header is for --url servers; use --env for command servers")
    if timeout is not None:
        data["timeout"] = timeout
    if only is not None:
        data["agents"] = [only]
    server = build_server(data, server_name)
    path = _target(env, project_name)
    definition = _definition(path).with_server(server_name, server, replace)
    _save(env, project_name, definition)
    agents = ", ".join(server.agents)
    click.echo(f"added MCP server {server_name} to {_where(project_name)} ({agents})")
    if server.env_vars():
        click.echo(f"  forwarded at launch when set: {', '.join(sorted(server.env_vars()))}")
    if server.has_literal_values():
        click.echo(
            f"warning: {server_name} has env or header values without ${{VAR}}; they are "
            f"stored as plain text in {path}",
            err=True,
        )


@mcp_group.command(name="remove")
@click.argument("server_name", metavar="NAME")
@_project_option
@click.pass_obj
def mcp_remove(env: Environment, server_name: str, project_name: str | None) -> None:
    """Remove an MCP server from the shared definition (or a project's with -P)."""
    definition = _definition(_target(env, project_name)).without_server(server_name)
    _save(env, project_name, definition)
    click.echo(f"removed MCP server {server_name} from {_where(project_name)}")


def import_definition(
    env: Environment,
    spec: AgentSpec,
    source: Path,
    target: Path,
    replace: bool,
    project: str | None,
) -> None:
    """Add the servers in an agent's own MCP file to target, a definition file
    (with replace: write them in place of what target has).

    When source is the agent's own file in project, jail generates that file
    from then on.
    """
    home = env.paths.project_home(project) if project is not None else None
    if home is not None and source.absolute().is_relative_to(home):
        # The sandbox can make its own MCP file a link to a file on the host.
        require_within(source, home)
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise McpError(f"no {source}") from None
    except OSError as exc:
        raise McpError(f"cannot read {source}: {exc.strerror}") from None
    definition, problems = spec.import_mcp(text, str(source))
    if problems:
        raise McpError(
            f"cannot import these servers from {source}:\n  "
            + "\n  ".join(problems)
            + "\nfix or remove them there, then import again (nothing was written)"
        )
    imported = len(definition.mcp_servers)
    existing = None if replace else load_definition(target)
    if existing is not None:
        clashes = sorted(set(existing.mcp_servers) & set(definition.mcp_servers))
        if clashes:
            raise McpError(
                f"{target} already has {', '.join(clashes)}; rename them in one of the "
                "files, or pass --replace to replace its servers (nothing was written)"
            )
        definition = Definition(
            mcp_servers={**existing.mcp_servers, **definition.mcp_servers},
            pi={**existing.pi, **definition.pi},
        )
    save_definition(target, definition)
    click.echo(f"imported {imported} MCP server(s) into {target}")
    if project is None:
        return
    own = spec.mcp_file(env.paths, project)
    if own is not None and same_path(Path(os.path.realpath(source)), Path(os.path.realpath(own))):
        # The agent's own file is now generated from the definitions.
        spec.write_mcp(env.paths, project, load_project_definition(env.paths, project), force=True)


IMPORTABLE = [spec.name for spec in specs() if spec.mcp_importable]


@mcp_group.command(name="import")
@click.option(
    "--agent",
    "agent",
    type=click.Choice(IMPORTABLE),
    default=IMPORTABLE[0],
    show_default=True,
    help="The agent whose MCP file format to read.",
)
@click.option(
    "--from",
    "source",
    type=click.Path(path_type=Path, dir_okay=False),
    help="The file to read (default: the agent's own MCP file in the -P project).",
)
@click.option(
    "--replace", is_flag=True, help="Replace the definition's servers instead of adding to them."
)
@_project_option
@click.pass_obj
def mcp_import(
    env: Environment, agent: Agent, source: Path | None, replace: bool, project_name: str | None
) -> None:
    """Take an agent's own MCP servers into the shared definition (or a project's with -P)."""
    spec = REGISTRY[agent]
    if source is None:
        if project_name is None:
            raise McpError("give --from FILE, or -P NAME to import that project's own MCP file")
        source = spec.mcp_file(env.paths, project_name)
        if source is None:
            raise McpError(f"{spec.label} has no MCP file in the project; give --from FILE")
    import_definition(env, spec, source, _target(env, project_name), replace, project_name)


COMMANDS: tuple[click.Command, ...] = (mcp_group,)
