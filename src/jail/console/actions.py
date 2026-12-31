"""Mutating console actions, built on the same helpers the CLI commands use."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from jail.agents import REGISTRY
from jail.config import (
    AGENTS,
    Agent,
    ConfigError,
)
from jail.context import write_brief
from jail.mcp import (
    McpError,
)
from jail.mounts import MountError
from jail.ops.context import save_note
from jail.ops.endpoints import delete_endpoint, save_endpoint
from jail.ops.mcp import (
    import_definition,
    literal_warning,
    load_server,
    remove_server,
    save_server,
    set_server_enabled,
)
from jail.ops.projects import (
    add_project_mount,
    create_project,
    delete_project,
    remove_project_mount,
    require_project,
)
from jail.ops.sessions import (
    delete_sessions,
    fork_session,
    name_session,
    old_sessions,
    search_sessions,
    unname_session,
)
from jail.ops.settings import (
    init_config,
    remove_project_env,
    set_defaults,
    set_project_env,
    set_project_pass_env,
    set_resources,
    use_endpoint,
)
from jail.paths import Environment
from jail.sessions import SessionError

Action = Callable[[Environment, dict[str, Any]], dict[str, Any]]
ACTIONS: dict[str, Action] = {}


def action(name: str) -> Callable[[Action], Action]:
    def register(func: Action) -> Action:
        ACTIONS[name] = func
        return func

    return register


def _text(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} is required")
    return value.strip()


def _optional_text(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be text")
    stripped = value.strip()
    return stripped or None


def _string_list(data: dict[str, Any], key: str) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{key} must be a list of strings")
    return [item.strip() for item in value if item.strip()]


def _flag(data: dict[str, Any], key: str, default: bool = False) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be true or false")
    return value


def _project_name(data: dict[str, Any]) -> str:
    return _text(data, "project")


# --- config defaults ---------------------------------------------------------


@action("config/init")
def config_init(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    return {"path": str(init_config(env))}


@action("config/default")
def config_default(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    set_defaults(
        env, _optional_text(data, "default_project"), _optional_text(data, "default_agent")
    )
    return {}


# --- projects ----------------------------------------------------------------


@action("project/create")
def project_create(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    name = _text(data, "name")
    notice = create_project(env, name, settings_from=_optional_text(data, "copy_from"))
    return {"project": name, "warnings": [notice] if notice else []}


@action("project/delete")
def project_delete(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    name = _text(data, "name")
    purge = _flag(data, "purge_state")
    warnings = delete_project(env, name, purge)
    return {"project": name, "purged": purge, "warnings": warnings}


@action("project/mount/add")
def project_mount_add(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    project = _project_name(data)
    raw = _text(data, "path")
    mode = _text(data, "mode") if data.get("mode") else "rw"
    if mode not in {"rw", "ro"}:
        raise MountError("mount mode must be rw or ro")
    mount = add_project_mount(env, project, raw, "ro" if mode == "ro" else "rw")
    return {"mount": {"path": mount.path, "mode": mount.mode}}


@action("project/mount/remove")
def project_mount_remove(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    project = _project_name(data)
    index = data.get("index")
    if not isinstance(index, int) or isinstance(index, bool):
        raise ConfigError("index is required")
    return {"removed": remove_project_mount(env, project, index).path}


def _agent(value: str | None) -> Agent | None:
    if value is None:
        return None
    if value not in AGENTS:
        raise ConfigError("agent must be pi or claude")
    return value


@action("project/pass_env")
def project_pass_env(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    scope = _text(data, "scope")
    agent = None if scope == "shared" else _agent(scope)
    set_project_pass_env(env, _project_name(data), _string_list(data, "names"), agent)
    return {}


@action("project/env/set")
def project_env_set(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    name = _text(data, "name")
    value = data.get("value")
    if not isinstance(value, str):
        raise ConfigError("value must be text")
    set_project_env(env, _project_name(data), name, value)
    return {"name": name}


@action("project/env/remove")
def project_env_remove(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    name = _text(data, "name")
    remove_project_env(env, _project_name(data), name)
    return {"name": name}


@action("project/routing")
def project_routing(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    agent = _agent(_text(data, "agent"))
    use_endpoint(env, _project_name(data), _text(data, "endpoint"), [agent] if agent else [])
    return {}


@action("project/resources")
def project_resources(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    resources = data.get("resources")
    if not isinstance(resources, dict):
        raise ConfigError("resources must be an object")
    set_resources(
        env,
        _project_name(data),
        resources.get("memory"),
        resources.get("cpus"),
        resources.get("pids"),
    )
    return {}


# --- endpoints ---------------------------------------------------------------


@action("endpoint/save")
def endpoint_save(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    name = _text(data, "name")
    agents = _string_list(data, "agents")
    if not set(agents) <= set(AGENTS):
        raise ConfigError("agents must be pi or claude")
    save_endpoint(
        env,
        name,
        _text(data, "url"),
        _optional_text(data, "key"),
        _optional_text(data, "model"),
        cast(list[Agent], agents),
        _flag(data, "replace"),
        data.get("context_window"),
    )
    return {"name": name}


@action("endpoint/remove")
def endpoint_remove(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    name = _text(data, "name")
    delete_endpoint(env, name)
    return {"name": name}


# --- MCP ---------------------------------------------------------------------


def _mcp_scope(data: dict[str, Any]) -> tuple[str, str | None]:
    scope = _text(data, "scope")
    if scope == "shared":
        return scope, None
    if scope != "project":
        raise ConfigError("scope must be shared or project")
    return scope, _text(data, "project")


def _pairs(data: dict[str, Any], key: str) -> list[tuple[str, str]]:
    value = data.get(key, [])
    if not isinstance(value, list):
        raise ConfigError(f"{key} must be a list")
    pairs: list[tuple[str, str]] = []
    for item in value:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("key"), str)
            or not item["key"].strip()
            or not isinstance(item.get("value"), str)
        ):
            raise ConfigError(f"{key} entries need key and value")
        pairs.append((item["key"].strip(), item["value"]))
    return pairs


@action("mcp/save")
def mcp_save(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    scope, project = _mcp_scope(data)
    name = _text(data, "name")
    replace = _flag(data, "replace")
    payload = data.get("server")
    if not isinstance(payload, dict):
        raise ConfigError("server is required")
    transport = payload.get("type")
    if transport not in {"stdio", "http", "sse"}:
        raise McpError("server type must be stdio, http or sse")

    # The console never shows stored env and header values, so an edit sends only
    # the ones it changes or removes; the rest are kept.
    existing = load_server(env, project, name) if replace else None
    env_values = dict(existing.env) if existing else {}
    header_values = dict(existing.headers) if existing else {}
    for key, value in _pairs(payload, "env"):
        env_values[key] = value
    for key, value in _pairs(payload, "headers"):
        header_values[key] = value
    for key in _string_list(payload, "remove_env"):
        env_values.pop(key, None)
    for key in _string_list(payload, "remove_headers"):
        header_values.pop(key, None)

    build: dict[str, Any] = {
        "type": transport,
        "enabled": _flag(payload, "enabled", True),
        "agents": _string_list(payload, "agents") or list(AGENTS),
    }
    timeout = payload.get("timeout")
    if timeout not in (None, ""):
        build["timeout"] = timeout
    if transport == "stdio":
        build["command"] = payload.get("command")
        args = payload.get("args", [])
        if isinstance(args, str):
            args = [line for line in args.splitlines() if line.strip()]
        if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
            raise McpError("args must be a list of strings")
        build["args"] = args
        if env_values:
            build["env"] = env_values
    else:
        build["url"] = payload.get("url")
        if header_values:
            build["headers"] = header_values
        if payload.get("oauth"):
            build["oauth"] = payload["oauth"]
    path, server = save_server(env, project, name, build, replace)
    warning = literal_warning(name, server, path)
    return {
        "name": name,
        "scope": scope,
        "project": project,
        "warnings": [warning] if warning else [],
    }


@action("mcp/remove")
def mcp_remove(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    _, project = _mcp_scope(data)
    name = _text(data, "name")
    remove_server(env, project, name)
    return {"name": name}


@action("mcp/enabled")
def mcp_enabled(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    _, project = _mcp_scope(data)
    name = _text(data, "name")
    enabled = _flag(data, "enabled")
    set_server_enabled(env, project, name, enabled)
    return {"name": name, "enabled": enabled}


@action("mcp/import")
def mcp_import(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    """Take an agent's own MCP file in the project into the project's definition.

    Like `jail mcp import -P NAME`. The console reads only that file; importing an
    arbitrary host file (`--from FILE`) stays in the CLI.
    """
    project = _project_name(data)
    agent = _agent(_text(data, "agent"))
    if agent is None or not REGISTRY[agent].mcp_importable:
        raise McpError(f"{agent} has no MCP file jail can import")
    spec = REGISTRY[agent]
    source = spec.mcp_file(env.paths, project)
    if source is None:
        raise McpError(f"{spec.label} has no MCP file in the project")
    imported, target = import_definition(env, spec, source, _flag(data, "replace"), project)
    return {"imported": imported, "target": str(target)}


# --- context -----------------------------------------------------------------


def _context_project(env: Environment, data: dict[str, Any]) -> str | None:
    """The project to act on, or None for the global brief and notes."""
    scope = _text(data, "scope")
    if scope == "global":
        return None
    if scope != "project":
        raise ConfigError("scope must be global or project")
    project = _text(data, "project")
    require_project(env, project)
    return project


@action("context/brief")
def context_brief(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    project = _context_project(env, data)
    text = data.get("text")
    if not isinstance(text, str):
        raise ConfigError("text must be text")
    write_brief(env.paths, project, text)
    return {"scope": project or "global"}


@action("context/note/add")
def context_note_add(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    project = _context_project(env, data)
    path = save_note(env, project, _text(data, "text"))
    return {"scope": project or "global", "id": path.stem}


# --- sessions ----------------------------------------------------------------


@action("session/name")
def session_name_action(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    project = _project_name(data)
    name = _text(data, "name")
    agent, session = name_session(
        env,
        project,
        name,
        _text(data, "ref"),
        _optional_text(data, "agent"),
        _flag(data, "replace"),
    )
    return {"name": name, "agent": agent, "session": session.id}


@action("session/unname")
def session_unname(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    name = _text(data, "name")
    unname_session(env, _project_name(data), name)
    return {"name": name}


@action("session/fork")
def session_fork(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    new_name = _optional_text(data, "name")
    agent, _, forked = fork_session(
        env, _project_name(data), _text(data, "ref"), _optional_text(data, "agent"), new_name
    )
    return {"agent": agent, "session": forked.id, "name": new_name}


@action("session/prune")
def session_prune(env: Environment, data: dict[str, Any]) -> dict[str, Any]:
    project = _project_name(data)
    days = data.get("days", 30)
    if not isinstance(days, (int, float)) or isinstance(days, bool):
        raise SessionError("older-than must be a positive number of days")
    sessions = old_sessions(env, project, float(days), _optional_text(data, "agent"))
    delete_sessions(env, project, sessions)
    return {"deleted": len(sessions)}


def session_matches(
    env: Environment, project: str, query: str, agent: str | None, limit: int = 5
) -> list[dict[str, Any]]:
    """Search session transcripts, returning metadata and matching lines."""
    return [
        {
            "agent": session.agent,
            "id": session.id,
            "cwd": session.cwd,
            "updated": session.updated,
            "matches": [{"line": line_number, "text": text} for line_number, text in matches],
        }
        for session, matches in search_sessions(env, project, query, agent, limit)
    ]
