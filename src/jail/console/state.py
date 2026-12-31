"""The console's sanitized snapshot of jail state.

Nothing in a snapshot carries an environment value, endpoint key value, MCP
header value or project env value. Names are returned with set/unset flags.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from jail.agents import specs
from jail.catalog import skills_in
from jail.config import (
    AGENTS,
    Config,
    load_config,
)
from jail.context import context_bundle, read_text_lenient, recent_notes
from jail.mcp import (
    VAR_REFERENCE,
    Definition,
    McpError,
    Server,
    load_definition,
    merge,
    missing_vars,
)
from jail.mounts import MountError, outside_shared_roots, resolve_mount
from jail.ops.image import image_status
from jail.ops.runs import finish_abandoned_runs
from jail.ops.sessions import all_sessions, session_dict, session_names
from jail.paths import Environment
from jail.runs import list_runs

MAX_SESSIONS = 200
MAX_RUNS = 100
MAX_NOTES = 50


def _file_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _state_files(env: Environment) -> list[Path]:
    """Files whose contents define the mutable state the console edits."""
    paths = env.paths
    files = [
        paths.config_file,
        paths.shared_mcp_definition,
        paths.global_brief_file,
        *sorted(paths.global_notes_dir.glob("*.md")),
    ]
    projects = paths.home / "projects"
    if projects.is_dir():
        for project_dir in sorted(projects.iterdir(), key=lambda p: p.name):
            if not project_dir.is_dir():
                continue
            files.extend(
                [
                    project_dir / "mcp.json",
                    project_dir / "brief.md",
                    project_dir / "named-sessions.json",
                    *sorted((project_dir / "notes").glob("*.md")),
                ]
            )
    return files


def revision(env: Environment) -> str:
    """A hash of the editable state, for detecting edits made outside the console."""
    digest = hashlib.sha256()
    for path in _state_files(env):
        data = _file_bytes(path)
        if data is None:
            continue
        digest.update(str(path).encode())
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")
    return digest.hexdigest()[:24]


def _presence(host_env: Mapping[str, str], names: Iterable[str]) -> list[dict[str, Any]]:
    return [{"name": name, "set": bool(host_env.get(name))} for name in names]


def _project_mounts(env: Environment, project: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for index, mount in enumerate(project.mounts):
        item: dict[str, Any] = {
            "index": index,
            "path": mount.path,
            "mode": mount.mode,
            "valid": True,
            "resolved": None,
            "problem": None,
            "outside_shared": False,
        }
        try:
            resolved = resolve_mount(mount, env.host_home, env.paths.home)
        except MountError as exc:
            item["valid"] = False
            item["problem"] = str(exc)
        else:
            item["resolved"] = str(resolved.path)
            item["outside_shared"] = outside_shared_roots(resolved)
        items.append(item)
    return items


def _notes(root: Path) -> list[dict[str, Any]]:
    return [{"id": stamp, "text": text} for stamp, text in recent_notes(root, limit=MAX_NOTES)]


def _context(env: Environment, project: str | None) -> dict[str, Any]:
    if project is None:
        return {
            "brief": read_text_lenient(env.paths.global_brief_file),
            "notes": _notes(env.paths.global_notes_dir),
        }
    return {
        "brief": read_text_lenient(env.paths.brief_file(project)),
        "notes": _notes(env.paths.notes_dir(project)),
        "bundle": context_bundle(env.paths, project),
    }


def _sessions(env: Environment, project: str) -> dict[str, Any]:
    by_session = session_names(env, project)
    items = all_sessions(env, project)
    return {
        "total": len(items),
        "items": [
            session_dict(session, by_session.get((session.agent, session.id)))
            for session in items[:MAX_SESSIONS]
        ],
    }


def _mcp_entries(values: Mapping[str, str], host_env: Mapping[str, str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for key, value in values.items():
        names = VAR_REFERENCE.findall(value)
        entries.append(
            {
                "key": key,
                "kind": "var" if names else "literal",
                "vars": names,
                "set": bool(names) and all(bool(host_env.get(name)) for name in names),
            }
        )
    return entries


def _mcp_server(
    name: str,
    server: Server,
    scope: str,
    host_env: Mapping[str, str],
) -> dict[str, Any]:
    missing = missing_vars(server, host_env)
    return {
        "name": name,
        "scope": scope,
        "type": server.type,
        "command": server.command,
        "args": list(server.args),
        "url": server.url,
        "timeout": server.timeout,
        "enabled": server.enabled,
        "agents": list(server.agents),
        "env": _mcp_entries(server.env, host_env),
        "headers": _mcp_entries(server.headers, host_env),
        "oauth": server.oauth.model_dump(exclude_none=True, mode="json") if server.oauth else None,
        "missing": missing,
        "summary": server.summary(),
    }


def _definition_servers(
    definition: Definition | None, scope: str, host_env: Mapping[str, str]
) -> list[dict[str, Any]]:
    if definition is None:
        return []
    return [
        _mcp_server(name, server, scope, host_env)
        for name, server in definition.mcp_servers.items()
    ]


def _endpoint(name: str, endpoint: Any, host_env: Mapping[str, str]) -> dict[str, Any]:
    return {
        "name": name,
        "url": endpoint.url,
        "key": endpoint.key,
        "key_set": None if endpoint.key is None else bool(host_env.get(endpoint.key)),
        "model": endpoint.model,
        "context_window": endpoint.context_window,
        "agents": list(endpoint.agents),
        "advanced": {"pi": bool(endpoint.pi), "claude": bool(endpoint.claude)},
    }


def _image(env: Environment, config: Config) -> dict[str, Any]:
    name = config.image
    try:
        _, problems = image_status(env, config)
    except OSError, ValueError:
        problems = ["could not inspect the image"]
    return {"name": name, "ok": not problems, "problems": problems}


def _active_by_project(terminals: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
    active: dict[str, list[str]] = {}
    for terminal in terminals:
        if terminal.get("state") in {"running", "starting"}:
            active.setdefault(str(terminal.get("project")), []).append(str(terminal.get("id")))
    return active


def snapshot(
    env: Environment,
    terminals: Iterable[dict[str, Any]] = (),
    jobs: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """A complete, sanitized view of jail state for the console."""
    finish_abandoned_runs(env)
    terminal_list = list(terminals)
    config = load_config(env.paths.config_file)
    host_env = env.host_env
    try:
        shared = load_definition(env.paths.shared_mcp_definition)
    except McpError as exc:
        shared_error: str | None = str(exc)
        shared = None
    else:
        shared_error = None

    active = _active_by_project(terminal_list)
    projects: list[dict[str, Any]] = []
    sessions: dict[str, Any] = {}
    contexts: dict[str, Any] = {}
    project_mcp: dict[str, list[dict[str, Any]]] = {}
    for name, project in config.projects.items():
        try:
            own = load_definition(env.paths.mcp_definition(name))
        except McpError:
            own, merged = None, None
        else:
            merged = merge(shared, own)
        if merged is not None:
            project_mcp[name] = [
                _mcp_server(
                    server_name,
                    server,
                    "project" if own and server_name in own.mcp_servers else "shared",
                    host_env,
                )
                for server_name, server in merged.mcp_servers.items()
            ]
        else:
            project_mcp[name] = []
        sessions[name] = _sessions(env, name)
        contexts[name] = _context(env, name)
        projects.append(
            {
                "name": name,
                "is_default": name == config.default_project,
                "mounts": _project_mounts(env, project),
                "env": [
                    {"name": key, "set": bool(value)} for key, value in sorted(project.env.items())
                ],
                "pass_env": _presence(host_env, project.pass_env),
                "resources": project.resources.model_dump(),
                "agents": {
                    agent: {
                        "endpoint": project.endpoint_for(agent),
                        "pass_env": _presence(host_env, project.agent_pass_env(agent)),
                    }
                    for agent in AGENTS
                },
                "active_terminals": active.get(name, []),
            }
        )

    return {
        "revision": revision(env),
        "config": {
            "path": str(env.paths.config_file),
            "image": config.image,
            "default_project": config.default_project,
            "default_agent": config.default_agent,
            "extra_packages": list(config.image_build.extra_packages),
            "network_mode": config.network.mode,
        },
        "image": _image(env, config),
        "projects": projects,
        "endpoints": [
            _endpoint(name, endpoint, host_env) for name, endpoint in config.endpoints.items()
        ],
        "mcp": {
            "shared": _definition_servers(shared, "shared", host_env),
            "shared_error": shared_error,
            "projects": project_mcp,
        },
        "context": {"global": _context(env, None), "projects": contexts},
        "sessions": sessions,
        "runs": [asdict(record) for record in list_runs(env.paths.home)[:MAX_RUNS]],
        "terminals": terminal_list,
        "jobs": list(jobs),
        "skills": {"path": str(env.paths.skills_dir), "names": skills_in(env.paths.skills_dir)},
        "mcp_import_agents": [spec.name for spec in specs() if spec.mcp_importable],
    }
