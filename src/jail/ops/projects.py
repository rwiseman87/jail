"""Projects and their mounts."""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from jail.agents import specs
from jail.config import (
    ConfigError,
    Mount,
    Project,
    add_mount,
    add_project,
    load_config,
    read_document,
    remove_mount,
    remove_project,
    set_agent_settings,
    set_pass_env,
    write_document,
)
from jail.docker import remove_volume, uv_volume_name
from jail.fsutil import ensure_private_dir, require_not_dir, require_within
from jail.locks import project_in_use
from jail.mounts import MountError, expand_path, resolve_mount, same_path
from jail.paths import Environment


def require_project(env: Environment, name: str) -> Project:
    """The project called name, refusing an unknown one."""
    return load_config(env.paths.config_file).project(name)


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


def create_project(
    env: Environment,
    name: str,
    mounts: Sequence[Mount] = (),
    settings_from: str | None = None,
) -> str | None:
    """Add a project to the config and create its state.

    Args:
        env: The host environment.
        name: The new project's name.
        mounts: Dirs the project mounts on every run.
        settings_from: A project to copy pass_env and each agent's settings from.

    Returns:
        A notice when the project takes over the state a deleted project of that
        name left (its sessions and sign-ins), else None.
    """
    config = load_config(env.paths.config_file)
    source = config.project(settings_from) if settings_from else None
    doc = read_document(env.paths.config_file)
    add_project(doc, name)
    for mount in mounts:
        add_mount(doc, name, mount)
    set_pass_env(doc, name, list(source.pass_env) if source else [])
    if source is not None:
        for spec in specs():
            set_agent_settings(doc, name, spec.name, source.agent_settings(spec.name))
    state = env.paths.project_dir(name)
    notice = None
    if state.exists():
        notice = (
            f"reusing {state}, kept from an earlier project {name}: its sessions, "
            "sign-ins and project-only MCP servers. To start clean, run "
            f"`jail project delete {name} --purge-state` and create it again."
        )
    write_document(env.paths.config_file, doc)
    create_project_state(env, name)
    return notice


def delete_project(env: Environment, name: str, purge_state: bool) -> list[str]:
    """Remove a project from the config, and with purge_state its state and uv volume.

    Returns:
        Warnings about state that could not be removed.
    """
    config = load_config(env.paths.config_file)
    if name == config.default_project:
        raise ConfigError(f"{name!r} is the default_project; change that first")
    doc = read_document(env.paths.config_file)
    remove_project(doc, name)
    # After remove_project has refused an unknown name: the lock check creates the dir.
    if purge_state and project_in_use(env.paths.project_dir(name)):
        raise ConfigError(
            f"project {name!r} is in use by a jail run, whose sandbox has its state "
            "mounted; close that run first"
        )
    # The config first, so state that won't fully delete never leaves the project half there.
    write_document(env.paths.config_file, doc)
    warnings: list[str] = []
    if purge_state:
        volume = uv_volume_name(env.paths.home, name)
        if not remove_volume(volume):
            warnings.append(f"could not remove docker volume {volume}")
        state = env.paths.project_dir(name)
        if state.exists():
            _remove_tree(state)
    return warnings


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


def configured_path(mount: Mount, host_home: Path) -> Path | None:
    """Where a configured mount points, or None if its path can't be expanded."""
    try:
        return Path(os.path.realpath(expand_path(mount.path, host_home)))
    except MountError:
        return None


def _absolute(raw: str) -> str:
    return raw if raw.startswith("~") else str(Path(raw).absolute())


def add_project_mount(
    env: Environment, project: str, raw: str, mode: Literal["rw", "ro"] = "rw"
) -> Mount:
    """Validate a host dir and add it to the project's mounts. Returns the stored mount."""
    target = require_project(env, project)
    resolved = resolve_mount(Mount(path=_absolute(raw)), env.host_home, env.paths.home)
    # Only the new mount is checked: a configured one that is gone must not block it.
    for existing in target.mounts:
        configured = configured_path(existing, env.host_home)
        if configured is not None and same_path(configured, resolved.path):
            raise MountError(f"duplicate mount: {resolved.path}")
    mount = Mount(path=str(resolved.path), mode=mode)
    doc = read_document(env.paths.config_file)
    add_mount(doc, project, mount)
    write_document(env.paths.config_file, doc)
    return mount


def find_project_mount(env: Environment, project: str, raw: str) -> int:
    """The index of the project's mount spelled raw, or pointing at the same dir."""
    mounts = require_project(env, project).mounts
    target = configured_path(Mount(path=_absolute(raw)), env.host_home)
    for index, mount in enumerate(mounts):
        configured = configured_path(mount, env.host_home)
        same = target is not None and configured is not None and same_path(configured, target)
        if mount.path == raw or same:
            return index
    raise MountError(f"{raw} is not mounted in project {project}")


def remove_project_mount(env: Environment, project: str, index: int) -> Mount:
    """Remove the project's mount at index. Returns the removed mount."""
    mounts = require_project(env, project).mounts
    if index < 0 or index >= len(mounts):
        raise MountError(f"no mount at index {index} in project {project}")
    doc = read_document(env.paths.config_file)
    remove_mount(doc, project, index)
    write_document(env.paths.config_file, doc)
    return mounts[index]
