"""Config-wide defaults and a project's own settings: pass_env, env, resources, endpoints."""

from __future__ import annotations

from collections.abc import Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.items import AbstractTable

from jail.config import (
    AGENTS,
    Agent,
    Config,
    ConfigError,
    Resources,
    load_config,
    read_document,
    set_agent_endpoint,
    set_pass_env,
    write_document,
)
from jail.fsutil import atomic_write_text, ensure_private_dir
from jail.ops.projects import create_project_state
from jail.paths import Environment


def init_config(env: Environment) -> Path:
    """Write the starter config and create the default project. Returns the config path."""
    path = env.paths.config_file
    if path.exists():
        raise ConfigError(f"config already exists at {path}")
    template = (files("jail") / "config.template.toml").read_text(encoding="utf-8")
    ensure_private_dir(env.paths.home)
    atomic_write_text(path, template)
    create_project_state(env, load_config(path).default_project)
    return path


def _project_table(doc: tomlkit.TOMLDocument, project: str) -> Any:
    projects = doc.get("projects")
    if not isinstance(projects, AbstractTable) or project not in projects:
        raise ConfigError(f"unknown project {project!r}")
    return projects[project]


def _load(env: Environment, project: str | None = None) -> tuple[tomlkit.TOMLDocument, Config]:
    config = load_config(env.paths.config_file)
    if project is not None:
        config.project(project)  # refuses an unknown project
    return read_document(env.paths.config_file), config


def set_defaults(env: Environment, project: str | None = None, agent: str | None = None) -> Config:
    """Set default_project and/or default_agent. Returns the config as written."""
    doc, config = _load(env)
    if project is not None:
        config.project(project)
        doc["default_project"] = project
    if agent is not None:
        if agent not in AGENTS:
            raise ConfigError("default_agent must be pi or claude")
        doc["default_agent"] = agent
    return write_document(env.paths.config_file, doc)


def set_project_pass_env(
    env: Environment, project: str, names: Sequence[str], agent: Agent | None = None
) -> None:
    """Set the variables forwarded by name: the shared list, or agent's own."""
    doc, _ = _load(env, project)
    set_pass_env(doc, project, list(names), agent)
    write_document(env.paths.config_file, doc)


def set_project_env(env: Environment, project: str, name: str, value: str) -> None:
    """Set a literal environment value for the project's runs."""
    doc, _ = _load(env, project)
    table = _project_table(doc, project)
    env_table = table.get("env")
    if not isinstance(env_table, AbstractTable):
        env_table = tomlkit.inline_table()
        table["env"] = env_table
    env_table[name] = value
    write_document(env.paths.config_file, doc)


def remove_project_env(env: Environment, project: str, name: str) -> None:
    """Remove a literal environment value from the project."""
    doc, _ = _load(env, project)
    table = _project_table(doc, project)
    env_table = table.get("env")
    if not isinstance(env_table, AbstractTable) or name not in env_table:
        raise ConfigError(f"project {project} has no env value {name}")
    del env_table[name]
    if not env_table:
        del table["env"]
    write_document(env.paths.config_file, doc)


def set_resources(
    env: Environment,
    project: str,
    memory: str | None = None,
    cpus: float | None = None,
    pids: int | None = None,
) -> Resources:
    """Change the project's memory, CPU and process limits; the others stay as they are."""
    doc, config = _load(env, project)
    current = config.project(project).resources
    values = tomlkit.inline_table()
    values["memory"] = memory if memory is not None else current.memory
    values["cpus"] = cpus if cpus is not None else current.cpus
    values["pids"] = pids if pids is not None else current.pids
    _project_table(doc, project)["resources"] = values
    return write_document(env.paths.config_file, doc).project(project).resources


def use_endpoint(
    env: Environment, project: str, endpoint: str, agents: Sequence[Agent] = ()
) -> list[Agent]:
    """Make endpoint the project's default for agents.

    With no agents: every agent the endpoint is for ('account': both). Returns
    the agents changed.
    """
    doc, config = _load(env, project)
    known = config.endpoints.get(endpoint)
    chosen: list[Agent] = list(agents) or (list(known.agents) if known else list(AGENTS))
    for agent in chosen:
        problem = config.endpoint_problem(agent, endpoint)
        if problem is not None:
            raise ConfigError(problem)
        set_agent_endpoint(doc, project, agent, endpoint)
    write_document(env.paths.config_file, doc)
    return chosen
