"""Helpers shared by the jail commands.

Functions that tests replace (`prompts_allowed`, `make_prompter`) are always
called through this module, so one patch reaches every caller.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any

import click

from jail.agents import specs
from jail.agents.base import AgentError, AgentSpec
from jail.config import Config, ConfigError, Endpoint, Project, load_config
from jail.docker import DockerError
from jail.fsutil import (
    UnsafePathError,
    atomic_write_text,
    ensure_private_dir,
    require_not_dir,
    require_within,
)
from jail.hostenv import MissingEnvError
from jail.interactive import Prompter, QuestionaryPrompter
from jail.mcp import McpError
from jail.mounts import MountError
from jail.paths import Environment
from jail.sessions import SessionError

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


class JailGroup(click.Group):
    """Top-level group that turns domain errors into clean CLI errors."""

    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except DOMAIN_ERRORS as exc:
            raise click.ClickException(str(exc)) from exc


def project_option[F: Callable[..., Any]](func: F) -> F:
    return click.option(
        "-P",
        "--project",
        "project_name",
        help="Project to use (default: $JAIL_PROJECT, then default_project).",
    )(func)


def resolve_project(env: Environment, config: Config, option: str | None) -> tuple[str, Project]:
    name = option or env.project_override or config.default_project
    return name, config.project(name)


def load(env: Environment) -> Config:
    return load_config(env.paths.config_file)


def create_project_state(env: Environment, name: str) -> None:
    """Create the project's private home, where the shared skills dir is mounted in it,
    and the agents' links to that.
    """
    paths = env.paths
    home = paths.project_home(name)
    ensure_private_dir(paths.skills_dir)
    ensure_private_dir(paths.project_dir(name))
    ensure_private_dir(home)
    shared = paths.shared_skills_dir(name)
    require_within(shared, home)
    shared.mkdir(parents=True, exist_ok=True)
    # The context bundle is mounted over this file; an empty one keeps Docker from
    # creating it, root-owned, itself.
    mount_point = paths.context_mount_point(name)
    require_within(mount_point, home)
    require_not_dir(mount_point)
    mount_point.parent.mkdir(parents=True, exist_ok=True)
    if not mount_point.is_file():
        mount_point.touch()
    for spec in specs():
        if spec.shared_skills_link is None:
            continue
        link = home / spec.shared_skills_link
        if not link.exists() and not link.is_symlink():
            require_within(link.parent, home)
            link.parent.mkdir(parents=True, exist_ok=True)
            # Relative, so it resolves both on the host and inside the sandbox.
            link.symlink_to(Path(os.path.relpath(shared, link.parent)))


def agent_endpoints(
    config: Config, spec: AgentSpec, selected: str, host_env: Mapping[str, str]
) -> tuple[dict[str, Endpoint], list[str]]:
    """The endpoints an agent gets this launch, and the ones left out for an unset key.

    An agent that switches endpoints while it runs gets every endpoint for it;
    the others get only the one selected for the run.
    """
    if spec.switches_endpoints:
        candidates = {n: e for n, e in config.endpoints.items() if spec.name in e.agents}
    elif selected in config.endpoints:
        candidates = {selected: config.endpoints[selected]}
    else:
        candidates = {}
    offered = {n: e for n, e in candidates.items() if e.key is None or host_env.get(e.key)}
    return offered, [n for n in candidates if n not in offered]


def init_config(env: Environment) -> None:
    """Write the starter config and create the default project."""
    path = env.paths.config_file
    if path.exists():
        raise ConfigError(f"config already exists at {path}")
    template = (files("jail") / "config.template.toml").read_text(encoding="utf-8")
    ensure_private_dir(env.paths.home)
    atomic_write_text(path, template)
    create_project_state(env, load(env).default_project)
    click.echo(f"wrote {path}")


def prompts_allowed() -> bool:
    """Interactive prompts only when both stdin and stdout are a terminal."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def make_prompter() -> Prompter:
    return QuestionaryPrompter()


def interactive_prompter() -> Prompter | None:
    return make_prompter() if prompts_allowed() else None
