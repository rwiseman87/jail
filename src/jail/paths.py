"""Host environment and filesystem layout.

This is the only module that reads process environment variables or host
identity. Everything else receives an `Environment` or explicit values.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

JAIL_HOME_ENV = "JAIL_HOME"
JAIL_PROJECT_ENV = "JAIL_PROJECT"
DEFAULT_JAIL_HOME = Path("~/.config/jail")
# Where the project home is mounted inside the sandbox.
CONTAINER_HOME = "/home/jail"
# Where Paths.skills_dir is mounted: the skills dir both agents load.
SKILLS_TARGET = f"{CONTAINER_HOME}/.agents/skills"
# Where Paths.context_file is mounted read-only: the brief and notes bundle.
CONTEXT_TARGET = f"{CONTAINER_HOME}/.jail/context.md"


@dataclass(frozen=True)
class Paths:
    """Locations of jail config and per-project state under JAIL_HOME.

    Agent-specific locations inside the project home are defined by each agent
    in `jail.agents`.
    """

    home: Path

    @property
    def config_file(self) -> Path:
        return self.home / "config.toml"

    @property
    def shared_mcp_definition(self) -> Path:
        """The MCP servers every project gets. Outside every home, so no sandbox can change it."""
        return self.home / "mcp.json"

    @property
    def skills_dir(self) -> Path:
        """The skills every project gets, mounted read-only at SKILLS_TARGET."""
        return self.home / "skills"

    @property
    def global_brief_file(self) -> Path:
        """The brief every project's context bundle starts with. Outside every home."""
        return self.home / "brief.md"

    @property
    def global_notes_dir(self) -> Path:
        """Notes every project's context bundle includes. Outside every home."""
        return self.home / "notes"

    def project_dir(self, project: str) -> Path:
        return self.home / "projects" / project

    def project_home(self, project: str) -> Path:
        """Host dir bind-mounted at CONTAINER_HOME in the container."""
        return self.project_dir(project) / "home"

    def shared_skills_dir(self, project: str) -> Path:
        """Where skills_dir is mounted in the project home; every agent loads it."""
        return self.project_home(project) / ".agents" / "skills"

    def generated_dir(self, project: str) -> Path:
        """Files jail generates in the project home on every launch."""
        return self.project_home(project) / ".jail"

    def mcp_definition(self, project: str) -> Path:
        """The project's own MCP servers, added to the shared ones. Outside the home."""
        return self.project_dir(project) / "mcp.json"

    def brief_file(self, project: str) -> Path:
        """The project brief, host-managed and read-only to agents via the context bundle."""
        return self.project_dir(project) / "brief.md"

    def notes_dir(self, project: str) -> Path:
        """Host-managed project notes. The sandbox never mounts this dir directly."""
        return self.project_dir(project) / "notes"

    def context_file(self, project: str) -> Path:
        """The brief and notes bundle rendered on every launch. Outside the home, so no
        sandbox can change it; mounted read-only at CONTEXT_TARGET.
        """
        return self.project_dir(project) / "context.md"

    def context_mount_point(self, project: str) -> Path:
        """The empty file in the project home that CONTEXT_TARGET is mounted over."""
        return self.generated_dir(project) / "context.md"

    def mcp_hash(self, project: str, agent: str) -> Path:
        """sha256 of the MCP file jail last generated for agent, to detect outside edits."""
        return self.project_dir(project) / f".{agent}-mcp.sha256"


@dataclass(frozen=True)
class Environment:
    """Snapshot of everything jail needs from the host process."""

    paths: Paths
    project_override: str | None
    host_home: Path
    cwd: Path
    uid: int
    gid: int
    host_env: Mapping[str, str]


def load_environment() -> Environment:
    """Read host environment variables, identity and working directory."""
    host_env = dict(os.environ)
    host_home = Path.home()
    raw_home = host_env.get(JAIL_HOME_ENV) or str(DEFAULT_JAIL_HOME)
    jail_home = Path(os.path.realpath(Path(raw_home).expanduser()))
    return Environment(
        paths=Paths(home=jail_home),
        project_override=host_env.get(JAIL_PROJECT_ENV) or None,
        host_home=Path(os.path.realpath(host_home)),
        cwd=Path(os.path.realpath(Path.cwd())),
        uid=os.getuid(),
        gid=os.getgid(),
        host_env=host_env,
    )
