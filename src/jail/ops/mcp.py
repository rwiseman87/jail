"""MCP servers: the shared definition and each project's own."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from jail.agents.base import AgentSpec
from jail.fsutil import require_within
from jail.mcp import (
    Definition,
    McpError,
    Server,
    build_server,
    load_definition,
    load_project_definition,
    save_definition,
)
from jail.mounts import same_path
from jail.ops.projects import create_project_state, require_project
from jail.paths import Environment


def definition_path(env: Environment, project: str | None) -> Path:
    """The shared definition, or a project's own (refusing an unknown project)."""
    if project is None:
        return env.paths.shared_mcp_definition
    require_project(env, project)
    return env.paths.mcp_definition(project)


def load_or_empty(path: Path) -> Definition:
    return load_definition(path) or Definition()


def write_definition(env: Environment, project: str | None, definition: Definition) -> Path:
    """Save the shared definition, or the project's own. Returns the file written."""
    path = definition_path(env, project)
    if project is not None:
        create_project_state(env, project)
    save_definition(path, definition)
    return path


def load_server(env: Environment, project: str | None, name: str) -> Server | None:
    """The server called name in the shared definition or the project's own, if any."""
    definition = load_definition(definition_path(env, project))
    return definition.mcp_servers.get(name) if definition else None


def _kept_settings(existing: Server, transport: object) -> dict[str, Any]:
    """What a replaced server keeps unless the new data sets it.

    Its agent-only blocks and OAuth settings: neither the CLI nor the console
    can set the blocks, so dropping them would lose what `jail mcp edit` wrote.
    """
    kept: dict[str, Any] = {}
    if existing.pi:
        kept["pi"] = existing.pi
    if existing.claude:
        kept["claude"] = existing.claude
    # OAuth belongs to url servers; a server replaced by a command one drops it.
    if existing.oauth is not None and transport != "stdio":
        kept["oauth"] = existing.oauth.model_dump(exclude_none=True)
    return kept


def save_server(
    env: Environment, project: str | None, name: str, data: dict[str, Any], replace: bool
) -> tuple[Path, Server]:
    """Add a server, or with replace overwrite one of the same name.

    Args:
        env: The host environment.
        project: The project whose own definition to change; None for the shared one.
        name: The server's name.
        data: The server's fields, as the definition stores them.
        replace: Overwrite a server of the same name (keeping its agent-only blocks
            and OAuth settings unless data sets them).

    Returns:
        The definition file written, and the server as stored.
    """
    current = load_or_empty(definition_path(env, project))
    existing = current.mcp_servers.get(name)
    if existing is not None and replace:
        data = {**_kept_settings(existing, data.get("type")), **data}
    server = build_server(data, name)
    path = write_definition(env, project, current.with_server(name, server, replace))
    return path, server


def remove_server(env: Environment, project: str | None, name: str) -> Path:
    """Remove a server from the shared definition or the project's own."""
    current = load_or_empty(definition_path(env, project))
    return write_definition(env, project, current.without_server(name))


def literal_warning(name: str, server: Server, path: Path) -> str | None:
    """A warning when the server stores env or header values as plain text."""
    if not server.has_literal_values():
        return None
    return (
        f"{name} has env or header values without ${{VAR}}; they are stored as plain text in {path}"
    )


def set_server_enabled(env: Environment, project: str | None, name: str, enabled: bool) -> Path:
    """Turn a server on or off without changing anything else about it."""
    current = load_or_empty(definition_path(env, project))
    server = current.mcp_servers.get(name)
    if server is None:
        raise McpError(f"no MCP server named {name!r}")
    updated = server.model_copy(update={"enabled": enabled})
    return write_definition(env, project, current.with_server(name, updated, replace=True))


def import_definition(
    env: Environment,
    spec: AgentSpec,
    source: Path,
    replace: bool,
    project: str | None,
) -> tuple[int, Path]:
    """Add the servers in an agent's own MCP file to the shared definition, or
    the project's own (with replace: write them in place of what it has).

    When source is the agent's own file in project, jail generates that file
    from then on. Returns the number of servers imported and the definition file.
    """
    target = definition_path(env, project)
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
    if project is None:
        return imported, target
    own = spec.mcp_file(env.paths, project)
    if own is not None and same_path(Path(os.path.realpath(source)), Path(os.path.realpath(own))):
        # The agent's own file is now generated from the definitions.
        spec.write_mcp(env.paths, project, load_project_definition(env.paths, project), force=True)
    return imported, target
