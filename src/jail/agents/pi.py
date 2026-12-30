"""pi (pi.dev): endpoints, models.json checks, sessions, MCP conversion and import.

jail's endpoints reach pi as providers: jail writes them to the project home's
`~/.jail/pi-endpoints.json` on every launch, and its discovery extension
registers them. The project's `~/.pi/agent/models.json` stays pi's own file
for other providers; jail reads it for `jail doctor` but never writes it.
pi reads MCP servers only from `~/.pi/agent/mcp.json` (there is no flag for
another path), so jail owns that file and regenerates it on every launch.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from jail.agents.base import (
    PLACEHOLDER_PREFIX,
    AgentError,
    AgentSpec,
    Check,
    DoctorContext,
    LaunchContext,
    is_host_local,
    key_var_check,
    probe_check,
    served_models_check,
)
from jail.config import Endpoint
from jail.fsutil import write_or_remove
from jail.mcp import (
    Definition,
    McpError,
    OwnedFile,
    Server,
    name_problem,
    render,
    validation_reasons,
)
from jail.paths import CONTEXT_TARGET, Paths
from jail.sessions import SessionError, SessionInfo, new_session_id

PI_PACKAGE = "@earendil-works/pi-coding-agent"
PI_MCP_SCHEMA = "https://pi.dev/schemas/mcp.schema.json"
# Baked into the image (see Dockerfile) and loaded on every `jail pi`.
DISCOVERY_EXTENSION_FILE = "pi-discover-models.ts"
DISCOVERY_EXTENSION = f"/opt/jail/{DISCOVERY_EXTENSION_FILE}"
# Provider APIs whose servers list models at `GET <baseUrl>/models`.
DISCOVERABLE_APIS = frozenset({"openai-completions", "openai-responses"})
API_KEY_REFERENCE = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")
PI_VAR_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
# pi MCP fields with a neutral equivalent; everything else from a pi entry goes
# in its `pi` block on import.
PI_COMMON_FIELDS = frozenset(
    {"type", "command", "args", "env", "url", "headers", "timeout", "enabled", "oauth"}
)
OAUTH_COMMON_FIELDS = frozenset({"clientId", "callbackPort", "authServerMetadataUrl", "scope"})


class ModelsFileError(AgentError):
    """models.json cannot be parsed or does not have pi's providers shape."""


def agent_dir(paths: Paths, project: str) -> Path:
    """pi's agent dir (models.json, mcp.json, sessions) in the project home."""
    return paths.project_home(project) / ".pi" / "agent"


def models_file(paths: Paths, project: str) -> Path:
    return agent_dir(paths, project) / "models.json"


def endpoints_file(paths: Paths, project: str) -> Path:
    """jail's endpoints for the discovery extension, generated on every launch."""
    return paths.generated_dir(project) / "pi-endpoints.json"


# --- endpoints ---------------------------------------------------------------


def to_pi_endpoints(endpoints: Mapping[str, Endpoint], preferred: str) -> dict[str, Any]:
    """The discovery extension's input: a provider per endpoint, and the one to start on."""
    providers: dict[str, Any] = {}
    for name, endpoint in endpoints.items():
        entry: dict[str, Any] = {
            "baseUrl": f"{endpoint.base}/v1",
            "api": "openai-completions",
            # pi lists a provider's models only when it has some key.
            "apiKey": f"${endpoint.key}" if endpoint.key else "none",
        }
        if endpoint.model is not None:
            entry["model"] = endpoint.model
        providers[name] = {**entry, **endpoint.pi}
    return {"preferred": preferred if preferred in providers else None, "providers": providers}


# --- models.json -------------------------------------------------------------


@dataclass(frozen=True)
class ProviderEntry:
    name: str
    base_url: str | None
    api_key: str | None
    model_ids: tuple[str, ...]
    # No `models` list, an OpenAI-style api and a baseUrl: the extension discovers them.
    discovers: bool = False

    @property
    def label(self) -> str:
        return f"pi provider {self.name}"

    def key_env_var(self) -> str | None:
        """The variable named by an apiKey like `$NAME` or `${NAME}`, if any."""
        if self.api_key is None:
            return None
        match = API_KEY_REFERENCE.match(self.api_key)
        return match.group(1) if match else None

    def key_checkable(self) -> bool:
        """False for a literal apiKey: discovery sends it, but doctor sends only $VAR keys."""
        if self.api_key is None or self.api_key.startswith("!"):
            return True  # neither discovery nor doctor sends a key
        return self.key_env_var() is not None


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def read_providers(path: Path) -> list[ProviderEntry]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ModelsFileError(f"{path} is not valid JSON: {exc}") from None
    providers = data.get("providers", {}) if isinstance(data, dict) else None
    if not isinstance(providers, dict):
        raise ModelsFileError(f"{path}: expected an object with a `providers` object")
    entries: list[ProviderEntry] = []
    for name, provider in providers.items():
        if not isinstance(provider, dict):
            raise ModelsFileError(f"{path}: provider {name!r} is not an object")
        models = provider.get("models") or []
        if not isinstance(models, list):
            raise ModelsFileError(f"{path}: provider {name!r}: `models` must be a list")
        base_url = _optional_str(provider.get("baseUrl"))
        entries.append(
            ProviderEntry(
                name=str(name),
                base_url=base_url,
                api_key=_optional_str(provider.get("apiKey")),
                model_ids=tuple(str(m["id"]) for m in models if isinstance(m, dict) and "id" in m),
                discovers=(
                    "models" not in provider
                    and base_url is not None
                    and provider.get("api") in DISCOVERABLE_APIS
                ),
            )
        )
    return entries


def _check_provider(entry: ProviderEntry, ctx: DoctorContext) -> list[Check]:
    """Static checks on one models.json provider (no network)."""
    results: list[Check] = []
    if entry.base_url is not None and is_host_local(entry.base_url):
        results.append(
            (
                "FAIL",
                f"{entry.label}: baseUrl {entry.base_url} points at the container itself; "
                "use host.docker.internal for servers on this Mac",
            )
        )
    if any(m.startswith(PLACEHOLDER_PREFIX) for m in entry.model_ids):
        results.append(
            (
                "FAIL",
                f"{entry.label}: delete the placeholder `models` list; "
                "jail then lists the models the server has loaded",
            )
        )
    var = entry.key_env_var()
    if var is not None:
        problem = key_var_check(entry.label, var, ctx.forwarded, ctx.env.host_env)
        if problem is not None:
            results.append(problem)
    elif entry.api_key is not None and not entry.api_key.startswith("!"):
        results.append(("WARN", f"{entry.label}: apiKey is a literal value; prefer $VAR"))
    return results


# --- sessions ----------------------------------------------------------------


def _pi_header(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as handle:
            header = json.loads(handle.readline())
    except OSError, ValueError:
        return {}
    return header if isinstance(header, dict) else {}


def has_pi_sessions(pi_agent_dir: Path, start_dir: Path) -> bool:
    """True if pi has saved sessions for start_dir (matched on each session's header)."""
    root = pi_agent_dir / "sessions"
    if not root.is_dir():
        return False
    for group in root.iterdir():
        files = sorted(group.glob("*.jsonl")) if group.is_dir() else []
        if not files:
            continue
        if _pi_header(files[0]).get("cwd") == str(start_dir):
            return True
    return False


def list_pi_sessions(pi_agent_dir: Path) -> list[SessionInfo]:
    root = pi_agent_dir / "sessions"
    if not root.is_dir():
        return []
    sessions: list[SessionInfo] = []
    for path in root.rglob("*.jsonl"):
        header = _pi_header(path)
        try:
            stat = path.stat()
        except OSError:
            continue
        session_id = header.get("id") or header.get("sessionId") or path.stem
        sessions.append(
            SessionInfo(
                agent="pi",
                id=str(session_id),
                path=path,
                cwd=header.get("cwd") if isinstance(header.get("cwd"), str) else None,
                updated=stat.st_mtime,
                size=stat.st_size,
            )
        )
    return sorted(sessions, key=lambda s: s.updated, reverse=True)


def fork_pi_session(session: SessionInfo) -> SessionInfo:
    new_id = new_session_id()
    target = session.path.parent / f"{session.path.stem}-{new_id[:8]}.jsonl"
    lines = session.path.read_text(encoding="utf-8").splitlines(keepends=True)
    if not lines:
        raise SessionError(f"session {session.id} is empty")
    try:
        header = json.loads(lines[0])
    except ValueError:
        raise SessionError(f"session {session.id} has an unreadable header") from None
    if isinstance(header, dict):
        header["id"] = new_id
        header["timestamp"] = datetime.now(UTC).isoformat(timespec="seconds")
        lines[0] = json.dumps(header, separators=(",", ":")) + "\n"
    target.write_text("".join(lines), encoding="utf-8")
    stat = target.stat()
    return SessionInfo(
        agent="pi",
        id=new_id,
        path=target,
        cwd=session.cwd,
        updated=stat.st_mtime,
        size=stat.st_size,
    )


# --- MCP ---------------------------------------------------------------------


def to_pi(definition: Definition) -> dict[str, Any]:
    """pi's mcp.json: timeout stays in seconds; OAuth scopes are `scope`."""
    servers: dict[str, Any] = {}
    for name, server in definition.servers_for("pi").items():
        entry: dict[str, Any] = {"type": server.type}
        if server.type == "stdio":
            entry["command"] = server.command
            if server.args:
                entry["args"] = server.args
            if server.env:
                entry["env"] = server.env
        else:
            entry["url"] = server.url
            if server.headers:
                entry["headers"] = server.headers
            if server.oauth is not None:
                entry["oauth"] = server.oauth.entry("scope")
        if server.timeout is not None:
            entry["timeout"] = server.timeout
        servers[name] = {**entry, **server.pi}
    return {"$schema": PI_MCP_SCHEMA, **definition.pi, "mcpServers": servers}


def _to_braces(value: str) -> str:
    return PI_VAR_REFERENCE.sub(lambda m: "${" + (m.group(1) or m.group(2)) + "}", value)


def _import_server(entry: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {key: entry[key] for key in PI_COMMON_FIELDS if key in entry}
    pi_only = {key: value for key, value in entry.items() if key not in PI_COMMON_FIELDS}
    kind = data.get("type") or ("http" if "url" in data else "stdio")
    data["type"] = "http" if kind == "streamable-http" else kind
    for section in ("env", "headers"):
        if isinstance(data.get(section), dict):
            data[section] = {
                k: _to_braces(v) if isinstance(v, str) else v for k, v in data[section].items()
            }
    oauth = data.pop("oauth", None)
    if isinstance(oauth, dict):
        common = {key: oauth[key] for key in OAUTH_COMMON_FIELDS if key in oauth}
        if "scope" in common:
            common["scopes"] = common.pop("scope")
        data["oauth"] = common
        if set(oauth) - OAUTH_COMMON_FIELDS:
            pi_only["oauth"] = oauth  # pi keeps its full OAuth settings
    if "auth" in pi_only:
        data["agents"] = ["pi"]  # pi-provider sign-in has no equivalent in other agents
    if pi_only:
        data["pi"] = pi_only
    return data


def import_pi_mcp(text: str, source: str) -> tuple[Definition, list[str]]:
    """Convert a pi mcp.json into a definition, plus the servers that could not be."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise McpError(f"{source} is not valid JSON: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise McpError(f"{source}: expected an object with an `mcpServers` object")
    servers: dict[str, Server] = {}
    problems: list[str] = []
    for name, entry in data.get("mcpServers", {}).items():
        bad_name = name_problem(name)
        if bad_name is not None:
            problems.append(f"{name}: {bad_name}")
            continue
        if not isinstance(entry, dict):
            problems.append(f"{name}: not an object")
            continue
        try:
            servers[name] = Server.model_validate(_import_server(entry))
        except ValidationError as exc:
            reasons = "; ".join(message for _, message in validation_reasons(exc))
            problems.append(f"{name}: {reasons}")
    top = {k: v for k, v in data.items() if k not in ("$schema", "mcpServers")}
    return Definition(mcp_servers=servers, pi=top), problems


# --- the agent ---------------------------------------------------------------


class PiAgent(AgentSpec):
    name = "pi"
    label = "pi"
    image_files = ("package.json", "package-lock.json", DISCOVERY_EXTENSION_FILE)
    host_config_paths = (".pi",)
    own_skill_dirs = (".pi/agent/skills",)
    mcp_importable = True
    switches_endpoints = True

    def read_version(self, image_files: Mapping[str, bytes]) -> str:
        try:
            lock = json.loads(image_files["package-lock.json"])
            return str(lock["packages"][f"node_modules/{PI_PACKAGE}"]["version"])
        except KeyError, ValueError, TypeError:
            raise AgentError(f"image/package-lock.json does not pin {PI_PACKAGE}") from None

    def has_sessions(self, paths: Paths, project: str, start_dir: Path) -> bool:
        return has_pi_sessions(agent_dir(paths, project), start_dir)

    def sessions(self, paths: Paths, project: str) -> list[SessionInfo]:
        return list_pi_sessions(agent_dir(paths, project))

    def resume_session_args(self, ctx: LaunchContext, session: SessionInfo) -> tuple[str, ...]:
        return ("--session", ctx.container_path(session.path))

    def fork_session(self, paths: Paths, project: str, session: SessionInfo) -> SessionInfo:
        return fork_pi_session(session)

    def mcp_config(self, definition: Definition) -> dict[str, Any]:
        return to_pi(definition)

    def mcp_file(self, paths: Paths, project: str) -> Path:
        return agent_dir(paths, project) / "mcp.json"

    def _owned(self, paths: Paths, project: str) -> OwnedFile:
        return OwnedFile(
            self.name,
            self.mcp_file(paths, project),
            paths.mcp_hash(project, "pi"),
            paths.project_home(project),
        )

    def mcp_problem(
        self, paths: Paths, project: str, definition: Definition | None
    ) -> McpError | None:
        text = None if definition is None else render(to_pi(definition))
        return self._owned(paths, project).problem(project, text)

    def write_mcp(
        self, paths: Paths, project: str, definition: Definition | None, force: bool = False
    ) -> None:
        if not force:
            problem = self.mcp_problem(paths, project, definition)
            if problem is not None:
                raise problem
        owned = self._owned(paths, project)
        if definition is None and not owned.target.exists():
            return
        # A missing definition with a jail-generated file means it was deleted: no servers.
        owned.write(render(to_pi(definition or Definition())))

    def import_mcp(self, text: str, source: str) -> tuple[Definition, list[str]]:
        return import_pi_mcp(text, source)

    def write_endpoints(
        self, paths: Paths, project: str, endpoints: Mapping[str, Endpoint], selected: str
    ) -> None:
        text = render(to_pi_endpoints(endpoints, selected)) if endpoints else None
        write_or_remove(endpoints_file(paths, project), text, paths.project_home(project))

    def command(self, ctx: LaunchContext, args: Sequence[str]) -> tuple[str, ...]:
        # pi reads models.json and mcp.json from the project home itself; the
        # extension adds the models of providers that do not list any.
        # --append-system-prompt reads a path's contents: the read-only brief and notes.
        return (
            "pi", "--extension", DISCOVERY_EXTENSION,
            "--append-system-prompt", CONTEXT_TARGET,
            *args,
        )  # fmt: skip

    def doctor(self, ctx: DoctorContext) -> list[Check]:
        models = models_file(ctx.env.paths, ctx.project_name)
        if not models.exists():
            return []
        try:
            providers = read_providers(models)
        except ModelsFileError as exc:
            return [("FAIL", str(exc))]
        results: list[Check] = []
        for entry in providers:
            if entry.name in ctx.endpoints:
                note = f"{entry.label}: jail's endpoint {entry.name} replaces it"
                results.append(("WARN", note))
                continue
            found = _check_provider(entry, ctx)
            results.extend(found)
            if entry.base_url is None or any(s == "FAIL" for s, _ in found):
                continue
            if entry.discovers:
                url = f"{entry.base_url.rstrip('/')}/models"
                key_var, checkable = entry.key_env_var(), entry.key_checkable()
                check = served_models_check(entry.label, url, key_var, ctx.list_models, checkable)
                results.append(check)
            else:
                results.append(probe_check(entry.label, entry.base_url, ctx.probe))
        return results
