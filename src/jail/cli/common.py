"""Helpers shared by the jail commands.

Functions that tests replace (`prompts_allowed`, `make_prompter`) are always
called through this module, so one patch reaches every caller.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from typing import Any

import click

from jail.agents.base import AgentSpec
from jail.config import Config, Endpoint, Project, load_config
from jail.interactive import Prompter, QuestionaryPrompter
from jail.ops import DOMAIN_ERRORS
from jail.ops.settings import init_config as ops_init_config
from jail.paths import Environment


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


def resolve_project(
    env: Environment, option: str | None, config: Config | None = None
) -> tuple[str, Project]:
    """The project a command acts on: -P, then $JAIL_PROJECT, then default_project.

    Pass config when the caller has it already loaded.
    """
    config = config or load(env)
    name = option or env.project_override or config.default_project
    return name, config.project(name)


def load(env: Environment) -> Config:
    return load_config(env.paths.config_file)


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
    click.echo(f"wrote {ops_init_config(env)}")


def prompts_allowed() -> bool:
    """Interactive prompts only when both stdin and stdout are a terminal."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def make_prompter() -> Prompter:
    return QuestionaryPrompter()


def interactive_prompter() -> Prompter | None:
    return make_prompter() if prompts_allowed() else None
