"""Operations the CLI and the console share.

Each function does the work and returns what the caller should tell the user;
the CLI prints it and the console shows it, so neither repeats the steps.
Nothing here imports `jail.cli`, which imports every command module.
"""

from __future__ import annotations

from jail.agents.base import AgentError
from jail.config import ConfigError
from jail.docker import DockerError
from jail.fsutil import UnsafePathError
from jail.hostenv import MissingEnvError
from jail.mcp import McpError
from jail.mounts import MountError
from jail.sessions import SessionError

# What an operation raises for a request it refuses: shown to the user, never a traceback.
DOMAIN_ERRORS = (
    ConfigError,
    MountError,
    MissingEnvError,
    DockerError,
    McpError,
    AgentError,
    UnsafePathError,
    SessionError,
)
