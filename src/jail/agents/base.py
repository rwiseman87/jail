"""The interface every coding agent implements, and what jail passes to it.

One `AgentSpec` subclass per agent, registered in `jail.agents.REGISTRY`.
Generic code (launching, doctor, the project wizard, MCP files, skills) loops
over the registry instead of branching on agent names.
`test_agent_is_registered_everywhere` in `tests/test_agents.py` checks the few
registration points that have to stay static for typing.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar, Literal
from urllib.parse import urlsplit

from jail.config import ACCOUNT_ENDPOINT, Agent, Endpoint, Project
from jail.mcp import Definition, McpError
from jail.paths import CONTAINER_HOME, Environment, Paths
from jail.sessions import SessionInfo

Status = Literal["OK", "WARN", "FAIL"]
Check = tuple[Status, str]
SessionChoice = Literal["new", "continue", "resume"]
# (url of an OpenAI-style /models listing, key variable or None) -> served ids, or None.
ModelLister = Callable[[str, str | None], list[str] | None]

# Model ids in old starter files that the user has to replace.
PLACEHOLDER_PREFIX = "REPLACE-"
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})  # noqa: S104


class AgentError(Exception):
    """An agent's own config file is missing, unparsable, or invalid."""


def is_host_local(url: str) -> bool:
    """True for URLs that, inside the container, point at the container itself."""
    host = urlsplit(url).hostname
    return host is not None and host.lower() in LOOPBACK_HOSTS


def key_var_check(
    label: str, var: str, forwarded: Sequence[str], host_env: Mapping[str, str]
) -> Check | None:
    """A FAIL if a key variable a config references is not forwarded or not set."""
    if var not in forwarded:
        return ("FAIL", f"{label}: key uses ${var}; add {var} to pass_env")
    if not host_env.get(var):
        return ("FAIL", f"{label}: key uses ${var}, which is not set")
    return None


def served_models(payload: object) -> list[str]:
    """Model ids in an OpenAI-style `/models` listing: only loaded ones when it flags them.

    The pi extension and the Claude Code launcher in the image apply the same rule.
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    models = [m for m in data or [] if isinstance(m, dict) and isinstance(m.get("id"), str)]
    flagged = any(isinstance(m.get("loaded"), bool) for m in models)
    return [str(m["id"]) for m in models if not flagged or m.get("loaded") is True]


def served_models_check(
    label: str,
    url: str,
    key_var: str | None,
    lister: ModelLister | None,
    key_checkable: bool = True,
) -> Check:
    """What a discovering endpoint serves, as seen from the sandbox.

    key_checkable is False when the agent's key is one doctor can't send (a
    literal value, or a key command other than `printenv NAME`). A failed
    listing then only warns: the agent may still get in with its key.
    """
    if lister is None:
        return ("WARN", f"{label}: models at {url} not checked")
    models = lister(url, key_var)
    if models is None and not key_checkable:
        return ("WARN", f"{label}: models at {url} not checked; doctor can't send this key")
    if models is None:
        return ("FAIL", f"{label}: cannot list models at {url} from the sandbox")
    if not models:
        return ("FAIL", f"{label}: {url} serves no loaded models")
    return ("OK", f"{label}: discovers {', '.join(models)} from {url}")


def probe_check(label: str, url: str, probe: Callable[[str], str] | None) -> Check:
    """Whether url is reachable from the sandbox."""
    if probe is None:
        return ("WARN", f"{label}: reachability not checked")
    status = probe(url)
    if status == "000":
        return ("FAIL", f"{label}: {url} unreachable from sandbox")
    return ("OK", f"{label}: {url} reachable (HTTP {status})")


@dataclass(frozen=True)
class LaunchContext:
    """What an agent needs to build its command line for one run."""

    env: Environment
    project_name: str
    project: Project
    definition: Definition | None
    # The endpoint this run uses: a name under [endpoints], or ACCOUNT_ENDPOINT.
    endpoint: str = ACCOUNT_ENDPOINT

    def container_path(self, host_path: Path) -> str:
        """Where a file in the project home appears inside the sandbox."""
        relative = host_path.relative_to(self.env.paths.project_home(self.project_name))
        return str(PurePosixPath(CONTAINER_HOME) / relative)


@dataclass(frozen=True)
class DoctorContext:
    """What an agent needs to check its setup for `jail doctor`."""

    env: Environment
    project_name: str
    project: Project
    forwarded: Sequence[str]  # the agent's effective pass_env
    # HTTP status of a URL as seen from the sandbox ("000" if unreachable), or
    # None when Docker or the image is not usable.
    probe: Callable[[str], str] | None
    # The served models at a `/models` URL as seen from the sandbox, using the
    # named key variable (None if unreachable), or None when Docker or the
    # image is not usable.
    list_models: ModelLister | None = None
    # The agent's default endpoint in this project, and every endpoint defined.
    endpoint: str = ACCOUNT_ENDPOINT
    endpoints: Mapping[str, Endpoint] = field(default_factory=dict)


class AgentSpec(ABC):
    """One coding agent: how to install, configure, launch and check it."""

    name: ClassVar[Agent]
    label: ClassVar[str]
    # Image build context files that pin this agent (part of the image fingerprint).
    image_files: ClassVar[tuple[str, ...]]
    # Host config locations, relative to the host home; the mount denylist must cover them.
    host_config_paths: ClassVar[tuple[str, ...]]
    # The agent's own skills dir, relative to the project home, made a link to the
    # shared ~/.agents/skills. None if the agent reads ~/.agents/skills itself.
    shared_skills_link: ClassVar[str | None] = None
    # Skill dirs only this agent loads, relative to the project home.
    own_skill_dirs: ClassVar[tuple[str, ...]] = ()
    # True if import_mcp can read the agent's own MCP file (`jail mcp import --agent`).
    mcp_importable: ClassVar[bool] = False
    # True if the agent can switch endpoints while it runs (pi's /model): it then
    # gets every endpoint for it, with its default first. Otherwise it gets only
    # the one it uses for the run.
    switches_endpoints: ClassVar[bool] = False

    @property
    def version_label(self) -> str:
        return f"jail.{self.name}-version"

    @abstractmethod
    def read_version(self, image_files: Mapping[str, bytes]) -> str:
        """The pinned version, from this agent's image files."""

    @abstractmethod
    def has_sessions(self, paths: Paths, project: str, start_dir: Path) -> bool:
        """True if the agent has saved sessions for start_dir in this project."""

    def session_args(self, choice: SessionChoice) -> tuple[str, ...]:
        """Agent arguments for the launcher's session choice."""
        return {"new": (), "continue": ("--continue",), "resume": ("--resume",)}[choice]

    def sessions(self, paths: Paths, project: str) -> list[SessionInfo]:
        """All saved sessions for this agent in this project, newest first."""
        return []

    def resume_session_args(self, ctx: LaunchContext, session: SessionInfo) -> tuple[str, ...]:
        """Arguments that resume one specific session."""
        raise AgentError(f"{self.label} cannot resume a specific session")

    def fork_session(self, paths: Paths, project: str, session: SessionInfo) -> SessionInfo:
        """Create a separate copy of session with a new id and return it."""
        raise AgentError(f"{self.label} cannot fork sessions")

    @abstractmethod
    def mcp_config(self, definition: Definition) -> dict[str, Any]:
        """The definition converted into this agent's MCP format."""

    def mcp_problem(
        self, paths: Paths, project: str, definition: Definition | None
    ) -> McpError | None:
        """Why write_mcp must not run now (outside edits to an owned file), or None."""
        return None

    @abstractmethod
    def write_mcp(
        self, paths: Paths, project: str, definition: Definition | None, force: bool = False
    ) -> None:
        """Write this agent's MCP file from the definition. Called on every launch."""

    def import_mcp(self, text: str, source: str) -> tuple[Definition, list[str]]:
        """Convert the agent's own MCP file into a definition, plus the servers that
        could not be. Agents that support this set mcp_importable."""
        raise McpError(f"jail cannot import {self.label}'s MCP files")

    def mcp_file(self, paths: Paths, project: str) -> Path | None:
        """The agent's own MCP file that `jail mcp import` reads by default."""
        return None

    @abstractmethod
    def write_endpoints(
        self, paths: Paths, project: str, endpoints: Mapping[str, Endpoint], selected: str
    ) -> None:
        """Write what the agent reads its endpoints from. Called on every launch.

        endpoints are the ones it gets this launch (see switches_endpoints), and
        selected is its endpoint for the run, or ACCOUNT_ENDPOINT.
        """

    @abstractmethod
    def command(self, ctx: LaunchContext, args: Sequence[str]) -> tuple[str, ...]:
        """The command run in the sandbox."""

    def doctor(self, ctx: DoctorContext) -> list[Check]:
        """Checks of this agent's own config for `jail doctor`."""
        return []
