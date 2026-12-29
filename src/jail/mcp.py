"""jail's MCP definition: one agent-neutral list of servers.

One shared definition holds the servers every project gets; a project can add
its own on top. Each agent converts the result into its own format on every
launch (see `AgentSpec.mcp_config` and `write_mcp` in `jail.agents`). A server
whose `${VAR}`s are not set on the host is left out of that launch.

Both files live outside every sandbox home, so an agent cannot add servers to
them. The agents' formats differ (timeout units, `type`
defaults, which fields expand variables and how), so the definition accepts
only what every agent reads the same way. Agent-only options go in a server's
per-agent block (`pi`, `claude`), merged into that agent's entry last.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic.alias_generators import to_camel

from jail.config import AGENTS, Agent, EnvName, is_reserved_env
from jail.fsutil import atomic_write_text, require_not_dir, require_within
from jail.paths import Paths

SERVER_NAME_PATTERN = r"^[A-Za-z0-9_-]+$"
VAR_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
Transport = Literal["stdio", "http", "sse"]
# The transports each agent can use. pi rejects the legacy sse transport.
MCP_TRANSPORTS: dict[Agent, frozenset[Transport]] = {
    "pi": frozenset({"stdio", "http"}),
    "claude": frozenset({"stdio", "http", "sse"}),
}

ServerName = Annotated[str, Field(pattern=SERVER_NAME_PATTERN)]


def name_problem(name: str) -> str | None:
    """Why name can't name an MCP server, or None."""
    if re.fullmatch(SERVER_NAME_PATTERN, name):
        return None
    return "use only letters, digits, dashes and underscores in the name"


class McpError(Exception):
    """The MCP definition is invalid, or a generated file was changed outside jail."""


class UnmanagedMcpError(McpError):
    """An agent has an MCP file that jail did not generate, and there is no definition."""


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )


class OAuth(_Model):
    """OAuth client settings every agent understands. Sign-ins stay per agent."""

    client_id: str | None = None
    callback_port: Annotated[int, Field(ge=1, le=65535)] | None = None
    auth_server_metadata_url: Annotated[str, Field(pattern=r"^https://\S")] | None = None
    scopes: str | None = None  # space-separated, as in RFC 6749 section 3.3

    def entry(self, scope_key: str) -> dict[str, Any]:
        """The agent's oauth object; agents differ only in the scope key's name."""
        data = self.model_dump(exclude_none=True)
        if "scopes" in data:
            data[scope_key] = data.pop("scopes")
        return data


def _check_portable(field: str, value: str) -> str | None:
    """Why value would be read differently by the agents, or None."""
    if value.startswith("!"):
        return f"{field}: a leading ! runs a command in pi but is literal text in Claude Code"
    if "$" in VAR_REFERENCE.sub("", value):
        return f"{field}: use ${{NAME}} for variables; $NAME, $$ and ${{NAME:-default}} differ"
    return None


class Server(_Model):
    """One MCP server, in the subset of fields every agent reads the same way."""

    type: Transport
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[EnvName, str] = Field(default_factory=dict)
    url: Annotated[str, Field(pattern=r"^https?://\S")] | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    timeout: Annotated[int, Field(ge=1)] | None = None  # seconds
    enabled: bool = True
    agents: Annotated[list[Agent], Field(min_length=1)] = Field(default_factory=lambda: [*AGENTS])
    oauth: OAuth | None = None
    # Agent-only keys, merged into that agent's entry last. One field per agent.
    pi: dict[str, Any] = Field(default_factory=dict)
    claude: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> Server:
        if len(set(self.agents)) != len(self.agents):
            raise ValueError("agents lists an agent twice")
        if self.type == "stdio":
            if not self.command:
                raise ValueError("a stdio server needs command")
            if self.url is not None or self.headers or self.oauth is not None:
                raise ValueError("a stdio server takes command, args and env, not url or headers")
        else:
            if not self.url:
                raise ValueError(f"an {self.type} server needs url")
            if self.command is not None or self.args or self.env:
                raise ValueError(f"an {self.type} server takes url and headers, not command")
        for agent in self.agents:
            if self.type not in MCP_TRANSPORTS[agent]:
                others = [a for a in AGENTS if self.type in MCP_TRANSPORTS[a]]
                raise ValueError(
                    f'{agent} does not support {self.type}; set "agents": {json.dumps(others)}'
                )
        # pi expands variables only in env and headers; Claude Code also in
        # command, args and url. Keep those literal so every agent agrees.
        literal = {"command": self.command or "", "url": self.url or ""}
        literal.update({f"args[{i}]": arg for i, arg in enumerate(self.args)})
        for field, value in literal.items():
            if "${" in value:
                raise ValueError(f"{field}: variables work only in env and headers")
        for section, values in (("env", self.env), ("headers", self.headers)):
            for key, value in values.items():
                problem = _check_portable(f"{section}.{key}", value)
                if problem is not None:
                    raise ValueError(problem)
        return self

    def env_vars(self) -> set[str]:
        """Host variables this server's env and headers reference."""
        values = [*self.env.values(), *self.headers.values()]
        return {name for value in values for name in VAR_REFERENCE.findall(value)}

    def has_literal_values(self) -> bool:
        """True if an env or header value is stored as plain text (no ${NAME})."""
        values = [*self.env.values(), *self.headers.values()]
        return any(not VAR_REFERENCE.search(value) for value in values)

    def summary(self) -> str:
        if self.url is not None:
            return self.url
        return " ".join([self.command or "", *self.args])

    def delivered_to(self, agent: Agent) -> bool:
        return self.enabled and agent in self.agents

    def agent_block(self, agent: Agent) -> dict[str, Any]:
        """This server's agent-only keys for agent."""
        block: dict[str, Any] = getattr(self, agent)
        return block


class Definition(_Model):
    mcp_servers: dict[ServerName, Server] = Field(default_factory=dict)
    # Top-level pi mcp.json options, such as autoEnableCodemode.
    pi: dict[str, Any] = Field(default_factory=dict)

    def servers_for(self, agent: Agent) -> dict[str, Server]:
        return {name: s for name, s in self.mcp_servers.items() if s.delivered_to(agent)}

    def env_vars_for(self, agent: Agent) -> set[str]:
        """Host variables the servers that agent gets reference."""
        return {v for server in self.servers_for(agent).values() for v in server.env_vars()}

    def with_server(self, name: str, server: Server, replace: bool = False) -> Definition:
        problem = name_problem(name)
        if problem is not None:
            raise McpError(f"MCP server {name!r}: {problem}")
        if name in self.mcp_servers and not replace:
            raise McpError(f"MCP server {name!r} already exists; pass --replace to overwrite it")
        return self.model_copy(update={"mcp_servers": {**self.mcp_servers, name: server}})

    def without_server(self, name: str) -> Definition:
        if name not in self.mcp_servers:
            raise McpError(f"no MCP server named {name!r}")
        servers = {key: value for key, value in self.mcp_servers.items() if key != name}
        return self.model_copy(update={"mcp_servers": servers})


def merge(shared: Definition | None, own: Definition | None) -> Definition | None:
    """A project's servers: the shared ones plus its own, which win on a name clash."""
    if shared is None:
        return own
    if own is None:
        return shared
    return Definition(
        mcp_servers={**shared.mcp_servers, **own.mcp_servers}, pi={**shared.pi, **own.pi}
    )


def without_unset(
    definition: Definition, host_env: Mapping[str, str]
) -> tuple[Definition, dict[str, list[str]]]:
    """The definition without the servers whose ${VAR}s are not set, and what each lacks.

    Variables jail sets itself (HOME and the like) come from the container, not the host.
    """
    kept: dict[str, Server] = {}
    skipped: dict[str, list[str]] = {}
    for name, server in definition.mcp_servers.items():
        missing = [
            v for v in sorted(server.env_vars()) if not is_reserved_env(v) and not host_env.get(v)
        ]
        if missing and server.enabled:
            skipped[name] = missing
        else:
            kept[name] = server
    return definition.model_copy(update={"mcp_servers": kept}), skipped


def validation_reasons(error: ValidationError) -> list[tuple[str, str]]:
    """(location, message) for each problem, without pydantic's "Value error, " prefix."""
    return [
        (
            ".".join(str(part) for part in item["loc"]) or "<root>",
            str(item["msg"]).removeprefix("Value error, "),
        )
        for item in error.errors()
    ]


def _format_error(source: str, error: ValidationError) -> str:
    lines = [f"  {location}: {message}" for location, message in validation_reasons(error)]
    return f"invalid MCP definition {source}:\n" + "\n".join(lines)


def parse_definition(text: str, source: str) -> Definition:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise McpError(f"{source} is not valid JSON: {exc}") from None
    try:
        return Definition.model_validate(data)
    except ValidationError as exc:
        raise McpError(_format_error(source, exc)) from None


def build_server(data: dict[str, Any], name: str) -> Server:
    """Validate one server, for `jail mcp add`."""
    try:
        return Server.model_validate(data)
    except ValidationError as exc:
        raise McpError(_format_error(f"(server {name})", exc)) from None


def load_definition(path: Path) -> Definition | None:
    """The definition in one file, or None if there is no such file."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return parse_definition(text, str(path))


def load_project_definition(paths: Paths, project: str) -> Definition | None:
    """The shared definition plus the project's own, or None if neither exists."""
    shared = load_definition(paths.shared_mcp_definition)
    return merge(shared, load_definition(paths.mcp_definition(project)))


def dump_definition(definition: Definition) -> str:
    data = definition.model_dump(mode="json", exclude_defaults=True)
    data.setdefault("mcpServers", {})
    return json.dumps(data, indent=2) + "\n"


def save_definition(path: Path, definition: Definition) -> None:
    atomic_write_text(path, dump_definition(definition))


# --- generated files ---------------------------------------------------------


def render(data: dict[str, Any]) -> str:
    """The text jail writes for a generated MCP file."""
    return json.dumps(data, indent=2) + "\n"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class OwnedFile:
    """An MCP file jail generates at a path the agent itself also writes to.

    jail records the hash of what it writes. A file that matches neither the
    new content nor that hash was written by someone else (the agent's own
    `mcp add`, the agent, an editor, or a setup from before jail managed MCP),
    and jail stops instead of discarding it.
    """

    agent: Agent
    target: Path
    hash_file: Path
    # The project home that target is in; a symlink must not lead the write outside it.
    home: Path

    def _matches_recorded(self) -> bool:
        # Callers check that target is a file first.
        try:
            recorded = self.hash_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return False
        return _sha256(self.target.read_bytes()) == recorded

    def problem(self, project: str, text: str | None) -> McpError | None:
        """Why jail must not write text (None: there is no definition), or None."""
        if not self.target.exists():
            return None
        if not self.target.is_file():
            return McpError(f"{self.target} is not a file; remove it so jail can write it")
        if self._matches_recorded():
            return None
        if text is not None and self.target.read_bytes() == text.encode():
            return None
        if not self.hash_file.exists():
            return UnmanagedMcpError(
                f"{self.target} is not managed by jail; run `jail mcp import --agent "
                f"{self.agent} -P {project}` to move its servers into the project's MCP definition"
            )
        return McpError(
            f"{self.target} was changed outside jail (for example by the agent's own "
            "`mcp add`). jail generates it from the MCP definitions: copy the change into "
            f"the shared one (`jail mcp edit`) or the project's (`jail mcp edit -P {project}`), "
            "or replace the project's servers with the file "
            f"(`jail mcp import --agent {self.agent} --replace -P {project}`)"
        )

    def write(self, text: str) -> None:
        atomic_write_text(self.target, text, within=self.home)
        atomic_write_text(self.hash_file, _sha256(text.encode()) + "\n")


def write_flag_file(target: Path, data: dict[str, Any], home: Path) -> bool:
    """Write an MCP file passed to the agent by flag. False (and removed) if it has no servers.

    target is in the project home; a symlink must not lead the write outside it.
    """
    require_within(target.parent, home)
    require_not_dir(target)
    if not data.get("mcpServers"):
        target.unlink(missing_ok=True)
        return False
    atomic_write_text(target, render(data))
    return True
