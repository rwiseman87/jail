"""Setup commands: init, config, project, mount, build."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from collections.abc import Callable
from importlib.resources import as_file
from pathlib import Path

import click

from jail.agents import image_file_names, specs, version_labels
from jail.cli import common
from jail.config import (
    Config,
    ConfigError,
    Mount,
    add_mount,
    add_project,
    read_document,
    remove_mount,
    remove_project,
    set_agent_settings,
    set_pass_env,
    write_document,
)
from jail.docker import (
    DockerError,
    build_build_argv,
    context_hash,
    image_context,
    read_image_files,
    remove_volume,
    uv_volume_name,
)
from jail.interactive import NewProject, Prompter, new_project_wizard
from jail.mounts import MountError, expand_path, resolve_mount, same_path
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


# --- projects ----------------------------------------------------------------


def _apply_new_project(env: Environment, config: Config, new: NewProject) -> None:
    """Write the wizard's answers to the config.

    The project gets the shared endpoints, MCP servers and skills like every other one.
    """
    source = config.projects[new.settings_from] if new.settings_from else None
    source_pass_env = source.pass_env if source else []
    doc = read_document(env.paths.config_file)
    add_project(doc, new.name)
    for mount in new.mounts:
        add_mount(doc, new.name, mount)
    set_pass_env(doc, new.name, list(source_pass_env))
    if source is not None:
        for spec in specs():
            set_agent_settings(doc, new.name, spec.name, source.agent_settings(spec.name))
    write_document(env.paths.config_file, doc)

    _note_kept_state(env, new.name)
    common.create_project_state(env, new.name)
    click.echo(f"created project {new.name}")


def _note_kept_state(env: Environment, name: str) -> None:
    """Say so when a new project takes over the state a deleted one of that name left."""
    state = env.paths.project_dir(name)
    if state.exists():
        click.echo(
            f"note: reusing {state}, kept from an earlier project {name}: its sessions, "
            "sign-ins and project-only MCP servers. To start clean, run "
            f"`jail project delete {name} --purge-state` and create it again.",
            err=True,
        )


def run_wizard(env: Environment, prompter: Prompter, name: str | None = None) -> str:
    """Ask for a new project and create it. Returns its name."""
    config = common.load(env)
    new = new_project_wizard(prompter, config, env.paths, env.host_home, env.cwd, name)
    _apply_new_project(env, config, new)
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
    doc = read_document(env.paths.config_file)
    add_project(doc, name)
    write_document(env.paths.config_file, doc)
    _note_kept_state(env, name)
    common.create_project_state(env, name)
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
    config = common.load(env)
    if name == config.default_project:
        raise ConfigError(f"{name!r} is the default_project; change that first")
    doc = read_document(env.paths.config_file)
    remove_project(doc, name)
    state = env.paths.project_dir(name)
    volume = uv_volume_name(env.paths.home, name)
    if purge_state and not yes:
        click.confirm(f"delete {state} and docker volume {volume}?", abort=True)
    # The config first, so state that won't fully delete never leaves the project half there.
    write_document(env.paths.config_file, doc)
    click.echo(f"deleted project {name}")
    if purge_state:
        if not remove_volume(volume):
            click.echo(f"warning: could not remove docker volume {volume}", err=True)
        if state.exists():
            _remove_tree(state)


def _remove_tree(path: Path) -> None:
    """Delete project state, including dirs made read-only in the sandbox (Go's module cache)."""

    def make_writable(function: Callable[[str], object], failed: str, error: BaseException) -> None:
        if not isinstance(error, PermissionError):
            raise error
        entry = Path(failed)
        entry.parent.chmod(stat.S_IRWXU)
        if entry.is_dir() and not entry.is_symlink():
            entry.chmod(stat.S_IRWXU)
        function(failed)

    try:
        shutil.rmtree(path, onexc=make_writable)
    except OSError as exc:
        raise ConfigError(
            f"could not delete all of {path} ({exc.strerror}: {exc.filename}); the project is "
            "gone from the config, so delete the rest by hand"
        ) from None


# --- mounts ------------------------------------------------------------------


@click.group(name="mount")
def mount_group() -> None:
    """Manage the dirs a project mounts on every run."""


@mount_group.command(name="list")
@common.project_option
@click.pass_obj
def mount_list(env: Environment, project_name: str | None) -> None:
    """List mounts and whether each one validates."""
    config = common.load(env)
    _, project = common.resolve_project(env, config, project_name)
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
    config = common.load(env)
    name, project = common.resolve_project(env, config, project_name)
    raw = path if path.startswith("~") else str(Path(path).absolute())
    resolved = resolve_mount(Mount(path=raw), env.host_home, env.paths.home)
    # Only the new mount is checked: a configured one that is gone must not block it.
    for existing in project.mounts:
        configured = _configured_path(existing, env.host_home)
        if configured is not None and same_path(configured, resolved.path):
            raise MountError(f"duplicate mount: {resolved.path}")
    mount = Mount(path=str(resolved.path), mode="ro" if ro else "rw")
    doc = read_document(env.paths.config_file)
    add_mount(doc, name, mount)
    write_document(env.paths.config_file, doc)
    click.echo(f"added {mount.mode} mount {mount.path} to project {name}")


@mount_group.command(name="remove")
@click.argument("path")
@common.project_option
@click.pass_obj
def mount_remove(env: Environment, path: str, project_name: str | None) -> None:
    """Remove a host directory from a project."""
    config = common.load(env)
    name, project = common.resolve_project(env, config, project_name)
    raw = path if path.startswith("~") else str(Path(path).absolute())
    target = _configured_path(Mount(path=raw), env.host_home)
    for index, mount in enumerate(project.mounts):
        configured = _configured_path(mount, env.host_home)
        same = target is not None and configured is not None and same_path(configured, target)
        if mount.path == path or same:
            doc = read_document(env.paths.config_file)
            remove_mount(doc, name, index)
            write_document(env.paths.config_file, doc)
            click.echo(f"removed {mount.path} from project {name}")
            return
    raise MountError(f"{path} is not mounted in project {name}")


def _configured_path(mount: Mount, host_home: Path) -> Path | None:
    """Where a configured mount points, or None if its path can't be expanded."""
    try:
        return Path(os.path.realpath(expand_path(mount.path, host_home)))
    except MountError:
        return None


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
    fingerprint = context_hash(image_files, extra, env.uid, env.gid)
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
