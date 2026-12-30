"""Setup commands: init, config, project, mount, build."""

from __future__ import annotations

import subprocess
from importlib.resources import as_file

import click

from jail.agents import image_file_names, specs, version_labels
from jail.cli import common
from jail.config import AGENTS, Agent, ConfigError
from jail.docker import (
    DockerError,
    build_build_argv,
    image_context,
    read_image_files,
    uv_volume_name,
)
from jail.interactive import Prompter, new_project_wizard
from jail.mounts import MountError, resolve_mount
from jail.ops.image import image_fingerprint
from jail.ops.projects import (
    add_project_mount,
    create_project,
    delete_project,
    find_project_mount,
    remove_project_mount,
)
from jail.ops.settings import (
    remove_project_env,
    set_defaults,
    set_project_env,
    set_project_pass_env,
    set_resources,
)
from jail.paths import Environment

# --- init / config -----------------------------------------------------------


@click.command()
@click.pass_obj
def init(env: Environment) -> None:
    """Write a starter config, with an endpoint for Unsloth Studio and a default project."""
    common.init_config(env)
    click.echo(
        "next: export UNSLOTH_API_KEY, `jail build`, load a model in Unsloth Studio, then "
        "`jail pi` or `jail claude --endpoint custom` (models are discovered)"
    )


@click.group(name="config")
def config_group() -> None:
    """Locate or edit the config file."""


@config_group.command(name="path")
@click.pass_obj
def config_path(env: Environment) -> None:
    """Print the config file path."""
    click.echo(str(env.paths.config_file))


@config_group.command(name="edit")
@click.pass_obj
def config_edit(env: Environment) -> None:
    """Open the config in $EDITOR, then validate it."""
    path = env.paths.config_file
    if not path.exists():
        raise ConfigError(f"no config at {path}; run `jail init`")
    click.edit(filename=str(path))
    common.load(env)
    click.echo("config OK")


@config_group.command(name="default")
@click.option("--project", "project_name", help="Set default_project.")
@click.option("--agent", type=click.Choice(AGENTS), help="Set default_agent.")
@click.pass_obj
def config_default(env: Environment, project_name: str | None, agent: str | None) -> None:
    """Show or set the default project and agent (what `jail` and `jail run` use)."""
    if project_name is None and agent is None:
        config = common.load(env)
    else:
        config = set_defaults(env, project_name, agent)
    click.echo(f"default_project = {config.default_project}")
    click.echo(f"default_agent = {config.default_agent}")


# --- projects ----------------------------------------------------------------


def _echo_notice(notice: str | None) -> None:
    if notice is not None:
        click.echo(f"note: {notice}", err=True)


def run_wizard(env: Environment, prompter: Prompter, name: str | None = None) -> str:
    """Ask for a new project and create it. Returns its name."""
    config = common.load(env)
    new = new_project_wizard(prompter, config, env.paths, env.host_home, env.cwd, name)
    _echo_notice(create_project(env, new.name, new.mounts, new.settings_from))
    click.echo(f"created project {new.name}")
    return new.name


@click.group(name="project")
def project_group() -> None:
    """Manage projects."""


@project_group.command(name="list")
@click.pass_obj
def project_list(env: Environment) -> None:
    """List projects."""
    config = common.load(env)
    for name, project in config.projects.items():
        marker = "*" if name == config.default_project else " "
        click.echo(f"{marker} {name}  mounts={len(project.mounts)}")


@project_group.command(name="create")
@click.argument("name", required=False)
@click.pass_obj
def project_create(env: Environment, name: str | None) -> None:
    """Create a project. In a terminal, asks for mounts and which project to copy
    the agents' endpoints and pass_env from.
    """
    if common.prompts_allowed():
        run_wizard(env, common.make_prompter(), name)
        return
    if name is None:
        raise ConfigError("give a project name, or run in a terminal for the guided setup")
    _echo_notice(create_project(env, name))
    click.echo(f"created project {name}")


@project_group.command(name="delete")
@click.argument("name")
@click.option(
    "--purge-state", is_flag=True, help="Also delete sessions, auth, home dir and uv volume."
)
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
@click.pass_obj
def project_delete(env: Environment, name: str, purge_state: bool, yes: bool) -> None:
    """Delete a project from the config."""
    if purge_state and not yes:
        state = env.paths.project_dir(name)
        volume = uv_volume_name(env.paths.home, name)
        click.confirm(f"delete {state} and docker volume {volume}?", abort=True)
    warnings = delete_project(env, name, purge_state)
    click.echo(f"deleted project {name}")
    for warning in warnings:
        click.echo(f"warning: {warning}", err=True)


@project_group.command(name="pass-env")
@click.argument("names", nargs=-1)
@click.option("--agent", type=click.Choice(AGENTS), help="Set this agent's own list.")
@click.option("--clear", is_flag=True, help="Forward nothing (empty the list).")
@common.project_option
@click.pass_obj
def project_pass_env(
    env: Environment,
    names: tuple[str, ...],
    agent: Agent | None,
    clear: bool,
    project_name: str | None,
) -> None:
    """Show or set the host variables a project forwards by name.

    Without NAMES, prints the list. With NAMES, replaces it. --agent works on
    that agent's own list, which only its runs get.
    """
    name, project = common.resolve_project(env, project_name)
    if names and clear:
        raise click.UsageError("give NAMES or --clear, not both")
    which = f"{agent} pass_env" if agent else "pass_env"
    if not names and not clear:
        current = project.agent_pass_env(agent) if agent else project.pass_env
        click.echo(f"{which}: {', '.join(current) or '(none)'}")
        return
    set_project_pass_env(env, name, list(names), agent)
    click.echo(f"project {name}: {which} is now {', '.join(names) or '(none)'}")


@project_group.group(name="env")
def project_env_group() -> None:
    """Literal environment values a project's runs get (not secrets: use pass-env)."""


@project_env_group.command(name="list")
@common.project_option
@click.pass_obj
def project_env_list(env: Environment, project_name: str | None) -> None:
    """List the names of the project's env values."""
    name, project = common.resolve_project(env, project_name)
    if not project.env:
        click.echo(f"no env values in project {name}")
    for key in sorted(project.env):
        click.echo(key)


@project_env_group.command(name="set")
@click.argument("var_name", metavar="NAME")
@click.argument("value")
@common.project_option
@click.pass_obj
def project_env_set(env: Environment, var_name: str, value: str, project_name: str | None) -> None:
    """Set NAME to VALUE in the project's runs."""
    name, _ = common.resolve_project(env, project_name)
    set_project_env(env, name, var_name, value)
    click.echo(f"project {name}: set {var_name}")


@project_env_group.command(name="remove")
@click.argument("var_name", metavar="NAME")
@common.project_option
@click.pass_obj
def project_env_remove(env: Environment, var_name: str, project_name: str | None) -> None:
    """Remove NAME from the project's env values."""
    name, _ = common.resolve_project(env, project_name)
    remove_project_env(env, name, var_name)
    click.echo(f"project {name}: removed {var_name}")


@project_group.command(name="resources")
@click.option("--memory", help="Memory limit, e.g. 8g.")
@click.option("--cpus", type=float, help="CPU limit, e.g. 4.")
@click.option("--pids", type=int, help="Process limit, at least 64.")
@common.project_option
@click.pass_obj
def project_resources(
    env: Environment,
    memory: str | None,
    cpus: float | None,
    pids: int | None,
    project_name: str | None,
) -> None:
    """Show or change a project's memory, CPU and process limits."""
    name, project = common.resolve_project(env, project_name)
    resources = project.resources
    if memory is not None or cpus is not None or pids is not None:
        resources = set_resources(env, name, memory, cpus, pids)
    click.echo(f"memory={resources.memory}  cpus={resources.cpus:g}  pids={resources.pids}")


# --- mounts ------------------------------------------------------------------


@click.group(name="mount")
def mount_group() -> None:
    """Manage the dirs a project mounts on every run."""


@mount_group.command(name="list")
@common.project_option
@click.pass_obj
def mount_list(env: Environment, project_name: str | None) -> None:
    """List mounts and whether each one validates."""
    _, project = common.resolve_project(env, project_name)
    for mount in project.mounts:
        try:
            resolve_mount(mount, env.host_home, env.paths.home)
            status = "ok"
        except MountError as exc:
            status = f"INVALID: {exc}"
        click.echo(f"{mount.mode}  {mount.path}  [{status}]")


@mount_group.command(name="add")
@click.argument("path")
@click.option("--ro", is_flag=True, help="Mount read-only (a reference dir).")
@common.project_option
@click.pass_obj
def mount_add(env: Environment, path: str, ro: bool, project_name: str | None) -> None:
    """Add a host directory to a project."""
    name, _ = common.resolve_project(env, project_name)
    mount = add_project_mount(env, name, path, "ro" if ro else "rw")
    click.echo(f"added {mount.mode} mount {mount.path} to project {name}")


@mount_group.command(name="remove")
@click.argument("path")
@common.project_option
@click.pass_obj
def mount_remove(env: Environment, path: str, project_name: str | None) -> None:
    """Remove a host directory from a project."""
    name, _ = common.resolve_project(env, project_name)
    mount = remove_project_mount(env, name, find_project_mount(env, name, path))
    click.echo(f"removed {mount.path} from project {name}")


# --- build -------------------------------------------------------------------


@click.command()
@click.option("--no-cache", is_flag=True, help="Build without the docker layer cache.")
@click.option("--pull", is_flag=True, help="Re-pull the pinned base images.")
@click.pass_obj
def build(env: Environment, no_cache: bool, pull: bool) -> None:
    """Build the sandbox image (every agent) for your uid/gid."""
    config = common.load(env)
    image_files = read_image_files(image_file_names())
    labels = version_labels(image_files)
    extra = config.image_build.extra_packages
    fingerprint = image_fingerprint(env, config, image_files)
    with as_file(image_context()) as context_dir:
        argv = build_build_argv(
            tag=config.image,
            context_dir=context_dir,
            uid=env.uid,
            gid=env.gid,
            extra_packages=extra,
            labels=labels,
            fingerprint=fingerprint,
            no_cache=no_cache,
            pull=pull,
        )
        versions = ", ".join(f"{spec.label} {labels[spec.version_label]}" for spec in specs())
        click.echo(f"building {config.image} with {versions}", err=True)
        result = subprocess.run(argv, check=False)
    if result.returncode != 0:
        raise DockerError(f"docker build failed with exit code {result.returncode}")


COMMANDS: tuple[click.Command, ...] = (
    init,
    config_group,
    project_group,
    mount_group,
    build,
)
