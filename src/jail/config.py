"""jail configuration: schema, loading, and comment-preserving edits."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

import tomlkit
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from tomlkit import TOMLDocument
from tomlkit.exceptions import ParseError
from tomlkit.items import AbstractTable, Array

from jail.fsutil import atomic_write_text

NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,39}$"
ENV_NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
DEB_PACKAGE_PATTERN = r"^[a-z0-9][a-z0-9+.-]*(=[A-Za-z0-9.+~:-]+)?$"
# An optional registry with a port (localhost:5000/), a repository and an
# optional tag. No @digest: `jail build` tags the image with this name.
IMAGE_PATTERN = r"^([A-Za-z0-9.-]+:[0-9]+/)?[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9._-]+)?$"
RESERVED_ENV_PREFIX = "JAIL_"
RESERVED_ENV_NAMES = frozenset({"HOME", "PATH", "USER", "TERM", "COLORTERM"})

Name = Annotated[str, Field(pattern=NAME_PATTERN)]
EnvName = Annotated[str, Field(pattern=ENV_NAME_PATTERN)]
Agent = Literal["pi", "claude"]
AGENTS: tuple[Agent, ...] = ("pi", "claude")
# The agent's own sign-in or providers instead of a jail endpoint: Claude Code's
# /login (or CLAUDE_CODE_OAUTH_TOKEN), pi's /login and built-in providers.
ACCOUNT_ENDPOINT = "account"


class ConfigError(Exception):
    """The config file is missing, unparsable, or invalid."""


def is_reserved_env(name: str) -> bool:
    """Variables jail sets itself; projects may not set or forward them."""
    return name.startswith(RESERVED_ENV_PREFIX) or name in RESERVED_ENV_NAMES


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Mount(_Strict):
    path: Annotated[str, Field(min_length=1)]
    mode: Literal["rw", "ro"] = "rw"


class Resources(_Strict):
    memory: Annotated[str, Field(pattern=r"^[1-9][0-9]*[bkmg]$")] = "8g"
    cpus: Annotated[float, Field(gt=0)] = 4.0
    pids: Annotated[int, Field(ge=64)] = 512


class Endpoint(_Strict):
    """A model server every project can use. jail converts it for each agent at launch."""

    # Without /v1: pi gets <url>/v1 (OpenAI-style API), Claude Code gets <url>
    # (Anthropic Messages API).
    url: Annotated[str, Field(pattern=r"^https?://\S+$")]
    # The name of the host variable that holds the key, never the key itself.
    key: EnvName | None = None
    # A model id to use. Without it, the agents use whatever the server has loaded.
    model: Annotated[str, Field(min_length=1)] | None = None
    # The context window in tokens the server runs its model with (Unsloth
    # Studio's context length, llama.cpp's -c). Without it, pi assumes 128000
    # and Claude Code 1M for a model id it doesn't recognize.
    context_window: Annotated[int, Field(gt=0, strict=True)] | None = None
    agents: Annotated[list[Agent], Field(min_length=1)] = Field(default_factory=lambda: [*AGENTS])
    # Settings only one agent has, merged into what that agent gets: pi's
    # provider entry, Claude Code's settings (`env` is merged key by key).
    pi: dict[str, Any] = Field(default_factory=dict)
    claude: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> Endpoint:
        if self.base.endswith("/v1"):
            raise ValueError("url: leave out /v1; jail adds it for the agents that need it")
        if len(set(self.agents)) != len(self.agents):
            raise ValueError("agents lists an agent twice")
        if self.key is not None and is_reserved_env(self.key):
            raise ValueError(f"key: {self.key} is reserved by jail")
        if not isinstance(self.claude.get("env", {}), dict):
            raise ValueError("claude.env must be a table")
        return self

    @property
    def base(self) -> str:
        """The URL without a trailing slash."""
        return self.url.rstrip("/")


class AgentSettings(_Strict):
    """Settings that apply only when the project runs one agent ([projects.X.<agent>])."""

    pass_env: list[EnvName] = Field(default_factory=list)
    # A name under [endpoints], or "account" for the agent's own sign-in or providers.
    endpoint: Name = ACCOUNT_ENDPOINT


class Project(_Strict):
    """A sandbox setup. One settings field per agent."""

    mounts: list[Mount] = Field(default_factory=list)
    env: dict[EnvName, str] = Field(default_factory=dict)
    pass_env: list[EnvName] = Field(default_factory=list)
    resources: Resources = Field(default_factory=Resources)
    pi: AgentSettings = Field(default_factory=AgentSettings)
    claude: AgentSettings = Field(default_factory=AgentSettings)

    @model_validator(mode="after")
    def _check_env_names(self) -> Project:
        agent_lists = [name for agent in AGENTS for name in self.agent_pass_env(agent)]
        for name in [*self.env, *self.pass_env, *agent_lists]:
            if is_reserved_env(name):
                raise ValueError(f"env var {name} is reserved by jail")
        return self

    def agent_settings(self, agent: Agent) -> AgentSettings:
        settings: AgentSettings = getattr(self, agent)
        return settings

    def agent_pass_env(self, agent: Agent) -> list[str]:
        """The agent's own pass_env list (without the shared one)."""
        return self.agent_settings(agent).pass_env

    def endpoint_for(self, agent: Agent) -> str:
        """The agent's default endpoint name, or ACCOUNT_ENDPOINT."""
        return self.agent_settings(agent).endpoint

    def pass_env_for(self, agent: Agent | None) -> list[str]:
        """Variables forwarded to a run: the shared list, then the agent's own.

        `jail shell` (agent None) forwards every list, so both agents can be
        started by hand.
        """
        agents = AGENTS if agent is None else (agent,)
        names = [*self.pass_env, *(name for a in agents for name in self.agent_pass_env(a))]
        return list(dict.fromkeys(names))


class Network(_Strict):
    # "allowlist" is reserved for a future egress-proxy mode.
    mode: Literal["open"] = "open"


class ImageBuild(_Strict):
    extra_packages: list[Annotated[str, Field(pattern=DEB_PACKAGE_PATTERN)]] = Field(
        default_factory=list
    )


class Config(_Strict):
    version: Literal[2]
    image: Annotated[str, Field(pattern=IMAGE_PATTERN)] = "jail:latest"
    default_project: Name = "default"
    default_agent: Agent = "pi"
    network: Network = Field(default_factory=Network)
    image_build: ImageBuild = Field(default_factory=ImageBuild)
    endpoints: dict[Name, Endpoint] = Field(default_factory=dict)
    projects: dict[Name, Project] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_references(self) -> Config:
        if self.default_project not in self.projects:
            raise ValueError(f"default_project {self.default_project!r} is not under [projects]")
        if ACCOUNT_ENDPOINT in self.endpoints:
            raise ValueError(
                f"endpoints.{ACCOUNT_ENDPOINT}: that name means the agent's own sign-in"
            )
        for name, project in self.projects.items():
            for agent in AGENTS:
                problem = self.endpoint_problem(agent, project.endpoint_for(agent))
                if problem is not None:
                    raise ValueError(f"projects.{name}.{agent}.endpoint: {problem}")
        return self

    def endpoint_problem(self, agent: Agent, name: str) -> str | None:
        """Why agent cannot use the endpoint called name, or None."""
        if name == ACCOUNT_ENDPOINT:
            return None
        endpoint = self.endpoints.get(name)
        if endpoint is None:
            known = ", ".join([ACCOUNT_ENDPOINT, *sorted(self.endpoints)])
            return f"no endpoint {name!r} (known: {known})"
        if agent not in endpoint.agents:
            return (
                f"endpoint {name!r} is not for {agent} (its agents: {', '.join(endpoint.agents)})"
            )
        return None

    def project(self, name: str) -> Project:
        try:
            return self.projects[name]
        except KeyError:
            known = ", ".join(sorted(self.projects)) or "none"
            raise ConfigError(f"unknown project {name!r} (known: {known})") from None


def validation_reasons(error: ValidationError) -> list[tuple[str, str]]:
    """(location, message) for each problem, without pydantic's "Value error, " prefix."""
    return [
        (
            ".".join(str(part) for part in item["loc"]) or "<root>",
            str(item["msg"]).removeprefix("Value error, "),
        )
        for item in error.errors()
    ]


def format_validation_error(error: ValidationError, what: str = "config") -> str:
    lines = [f"  {location}: {message}" for location, message in validation_reasons(error)]
    return f"invalid {what}:\n" + "\n".join(lines)


def read_document(path: Path) -> TOMLDocument:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"no config at {path}; run `jail init`") from None
    try:
        return tomlkit.parse(text)
    except ParseError as exc:
        raise ConfigError(f"{path}: {exc}") from None


def validate_document(doc: TOMLDocument) -> Config:
    try:
        return Config.model_validate(doc.unwrap())
    except ValidationError as exc:
        raise ConfigError(format_validation_error(exc)) from None


def load_config(path: Path) -> Config:
    return validate_document(read_document(path))


def write_document(path: Path, doc: TOMLDocument) -> Config:
    """Validate doc, then atomically replace the config file with it."""
    config = validate_document(doc)
    atomic_write_text(path, tomlkit.dumps(doc))
    return config


def _child_table(parent: TOMLDocument | AbstractTable, key: str, label: str) -> AbstractTable:
    item = parent.get(key)
    if not isinstance(item, AbstractTable):
        raise ConfigError(f"{label} is missing or is not a table")
    return item


def _mounts_array(doc: TOMLDocument, project: str) -> Array:
    projects = _child_table(doc, "projects", "[projects]")
    table = _child_table(projects, project, f"[projects.{project}]")
    mounts = table.get("mounts")
    if mounts is None:
        mounts = tomlkit.array()
        table["mounts"] = mounts
    if not isinstance(mounts, Array):
        raise ConfigError(f"projects.{project}.mounts is not an array")
    return mounts


def add_project(doc: TOMLDocument, name: str) -> None:
    projects = _child_table(doc, "projects", "[projects]")
    if name in projects:
        raise ConfigError(f"project {name!r} already exists")
    table = tomlkit.table()
    table["mounts"] = tomlkit.array()
    projects[name] = table


def remove_project(doc: TOMLDocument, name: str) -> None:
    projects = _child_table(doc, "projects", "[projects]")
    if name not in projects:
        raise ConfigError(f"unknown project {name!r}")
    del projects[name]


def add_mount(doc: TOMLDocument, project: str, mount: Mount) -> None:
    entry = tomlkit.inline_table()
    entry["path"] = mount.path
    if mount.mode != "rw":
        entry["mode"] = mount.mode
    mounts = _mounts_array(doc, project)
    mounts.append(entry)
    mounts.multiline(True)


def _project_table(doc: TOMLDocument, project: str, agent: Agent | None) -> AbstractTable:
    """[projects.<project>], or its [projects.<project>.<agent>] table (created if missing)."""
    projects = _child_table(doc, "projects", "[projects]")
    table = _child_table(projects, project, f"[projects.{project}]")
    if agent is None:
        return table
    if agent not in table:
        table[agent] = tomlkit.table()
    return _child_table(table, agent, f"[projects.{project}.{agent}]")


def set_pass_env(
    doc: TOMLDocument, project: str, names: list[str], agent: Agent | None = None
) -> None:
    """Set the shared pass_env, or an agent's own list when agent is given."""
    values = tomlkit.array()
    values.extend(names)
    _project_table(doc, project, agent)["pass_env"] = values


def set_agent_settings(
    doc: TOMLDocument, project: str, agent: Agent, values: AgentSettings
) -> None:
    """Write an agent's [projects.<project>.<agent>] table, leaving out default values."""
    data = values.model_dump(exclude_defaults=True)
    if not data:
        return
    table = _project_table(doc, project, agent)
    for key, value in data.items():
        table[key] = value


def remove_mount(doc: TOMLDocument, project: str, index: int) -> None:
    """Remove the mount at index (same order as Config.projects[project].mounts)."""
    mounts = _mounts_array(doc, project)
    del mounts[index]


def set_endpoint(doc: TOMLDocument, name: str, endpoint: Endpoint, replace: bool) -> None:
    """Write [endpoints.<name>], leaving out default values."""
    if "endpoints" not in doc:
        doc["endpoints"] = tomlkit.table(is_super_table=True)
    endpoints = _child_table(doc, "endpoints", "[endpoints]")
    if name in endpoints and not replace:
        raise ConfigError(f"endpoint {name!r} already exists; pass --replace to overwrite it")
    table = tomlkit.table()
    for key, value in endpoint.model_dump(exclude_defaults=True).items():
        table[key] = value
    endpoints[name] = table


def remove_endpoint(doc: TOMLDocument, name: str) -> None:
    endpoints = doc.get("endpoints")
    if not isinstance(endpoints, AbstractTable) or name not in endpoints:
        raise ConfigError(f"no endpoint {name!r}")
    del endpoints[name]


def set_agent_endpoint(doc: TOMLDocument, project: str, agent: Agent, name: str) -> None:
    """Set the endpoint an agent uses by default in a project."""
    _project_table(doc, project, agent)["endpoint"] = name
