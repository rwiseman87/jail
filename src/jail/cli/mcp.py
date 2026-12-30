"""`jail mcp`: the MCP servers every project gets, plus each project's own.

Without -P, the commands work on the shared definition. jail converts the
servers into each agent's own format on every launch.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import click

from jail.agents import REGISTRY, specs
from jail.config import AGENTS, Agent
from jail.mcp import MCP_TRANSPORTS, Definition, McpError
from jail.ops.mcp import (
    definition_path,
    import_definition,
    literal_warning,
    load_or_empty,
    remove_server,
    save_server,
    set_server_enabled,
    write_definition,
)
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


def _where(project_name: str | None) -> str:
    return f"project {project_name}" if project_name else "the shared MCP servers"


@mcp_group.command(name="path")
@_project_option
@click.pass_obj
def mcp_path(env: Environment, project_name: str | None) -> None:
    """Print the shared MCP definition's path (or a project's with -P)."""
    click.echo(str(definition_path(env, project_name)))


@mcp_group.command(name="list")
@_project_option
@click.pass_obj
def mcp_list(env: Environment, project_name: str | None) -> None:
    """List the shared MCP servers, or with -P every server the project gets."""
    shared = load_or_empty(env.paths.shared_mcp_definition)
    own = load_or_empty(definition_path(env, project_name)) if project_name else Definition()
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
    path = definition_path(env, project_name)
    if not path.exists():
        write_definition(env, project_name, Definition())
    click.edit(filename=str(path))
    definition = load_or_empty(path)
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
@click.option("--disabled", is_flag=True, help="Store it turned off (`jail mcp enable` later).")
@click.option("--oauth-client-id", help="OAuth client id, for --url servers.")
@click.option("--oauth-callback-port", type=click.IntRange(1, 65535), help="OAuth callback port.")
@click.option("--oauth-metadata-url", help="OAuth authorization server metadata URL (https).")
@click.option("--oauth-scopes", help="OAuth scopes, space-separated.")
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
    disabled: bool,
    oauth_client_id: str | None,
    oauth_callback_port: int | None,
    oauth_metadata_url: str | None,
    oauth_scopes: str | None,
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
    if disabled:
        data["enabled"] = False
    oauth = {
        key: value
        for key, value in (
            ("client_id", oauth_client_id),
            ("callback_port", oauth_callback_port),
            ("auth_server_metadata_url", oauth_metadata_url),
            ("scopes", oauth_scopes),
        )
        if value is not None
    }
    if oauth:
        if url is None:
            raise McpError("--oauth-* options are for --url servers")
        data["oauth"] = oauth
    path, server = save_server(env, project_name, server_name, data, replace)
    agents = ", ".join(server.agents)
    click.echo(f"added MCP server {server_name} to {_where(project_name)} ({agents})")
    if server.env_vars():
        click.echo(f"  forwarded at launch when set: {', '.join(sorted(server.env_vars()))}")
    warning = literal_warning(server_name, server, path)
    if warning is not None:
        click.echo(f"warning: {warning}", err=True)


@mcp_group.command(name="remove")
@click.argument("server_name", metavar="NAME")
@_project_option
@click.pass_obj
def mcp_remove(env: Environment, server_name: str, project_name: str | None) -> None:
    """Remove an MCP server from the shared definition (or a project's with -P)."""
    remove_server(env, project_name, server_name)
    click.echo(f"removed MCP server {server_name} from {_where(project_name)}")


def _set_enabled(env: Environment, server_name: str, project_name: str | None, on: bool) -> None:
    set_server_enabled(env, project_name, server_name, on)
    state = "enabled" if on else "disabled"
    click.echo(f"{state} MCP server {server_name} in {_where(project_name)}")


@mcp_group.command(name="enable")
@click.argument("server_name", metavar="NAME")
@_project_option
@click.pass_obj
def mcp_enable(env: Environment, server_name: str, project_name: str | None) -> None:
    """Turn a server back on."""
    _set_enabled(env, server_name, project_name, True)


@mcp_group.command(name="disable")
@click.argument("server_name", metavar="NAME")
@_project_option
@click.pass_obj
def mcp_disable(env: Environment, server_name: str, project_name: str | None) -> None:
    """Turn a server off without removing it: no agent gets it until it is enabled."""
    _set_enabled(env, server_name, project_name, False)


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
    imported, target = import_definition(env, spec, source, replace, project_name)
    click.echo(f"imported {imported} MCP server(s) into {target}")


COMMANDS: tuple[click.Command, ...] = (mcp_group,)
