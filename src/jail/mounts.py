"""Resolve and validate host mounts and the container workdir.

jail never inspects or changes git state in mounted dirs.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

import jail
from jail.config import Mount

# Relative to the host home dir. Mounting any of these, anything inside them,
# or anything that contains them is refused.
SENSITIVE_HOME_PATHS = (
    ".ssh",
    ".aws",
    ".azure",
    ".gnupg",
    ".config",
    ".docker",
    ".kube",
    ".pi",
    ".claude",
    ".claude.json",
    "Library",
    ".bashrc",
    ".bash_profile",
    ".profile",
    ".zshrc",
    ".zprofile",
    ".zshenv",
    ".zlogin",
    ".gitconfig",
    ".git-credentials",
    ".netrc",
    ".npmrc",
    ".pypirc",
)
SENSITIVE_ABSOLUTE_PATHS = ("/var/run/docker.sock",)

# Docker Desktop's default file-sharing roots on macOS.
DOCKER_DESKTOP_SHARED_ROOTS = ("/Users", "/Volumes", "/private", "/tmp", "/var/folders")  # noqa: S108

# Characters that break `--mount` CSV parsing or are otherwise unsafe in it.
FORBIDDEN_PATH_CHARS = (",", '"', "\n")


class MountError(Exception):
    """A mount is invalid, refused, or no workdir can be chosen."""


@dataclass(frozen=True)
class ResolvedMount:
    """A validated host dir, mounted at the same absolute path in the container."""

    path: Path
    readonly: bool


def _fold(path: Path) -> PurePosixPath:
    # APFS is case-insensitive by default, so compare case-folded.
    return PurePosixPath(str(path).casefold())


def is_within(child: Path, parent: Path) -> bool:
    """True if child equals parent or is inside it (case-insensitive)."""
    folded_child, folded_parent = _fold(child), _fold(parent)
    return folded_child == folded_parent or folded_parent in folded_child.parents


def same_path(a: Path, b: Path) -> bool:
    return _fold(a) == _fold(b)


def jail_code_paths() -> list[Path]:
    """Where the code that runs jail on the host lives.

    A sandbox that can write any of these runs its own code on the Mac at the
    next `jail` command: jail's package (the checkout itself with an editable
    install), the venv that imports it (and its .pth files), the Python it runs
    on, and the dir of the `jail` command.
    """
    paths = [Path(jail.__file__).parent, Path(sys.prefix), Path(sys.base_prefix)]
    command = shutil.which("jail")
    if command is not None:
        paths.append(Path(command).parent)
    return paths


def denied_paths(host_home: Path, jail_home: Path) -> list[Path]:
    paths = [host_home / rel for rel in SENSITIVE_HOME_PATHS]
    paths.extend(Path(p) for p in SENSITIVE_ABSOLUTE_PATHS)
    paths.append(jail_home)
    paths.extend(jail_code_paths())
    return [Path(os.path.realpath(p)) for p in paths]


def expand_path(raw: str, host_home: Path) -> Path:
    if raw == "~":
        return host_home
    if raw.startswith("~/"):
        return host_home / raw[2:]
    path = Path(raw)
    if not path.is_absolute():
        raise MountError(f"mount path must be absolute or start with ~/: {raw}")
    return path


def resolve_mount(mount: Mount, host_home: Path, jail_home: Path) -> ResolvedMount:
    """Expand, realpath, and check a mount against the denylist."""
    real = Path(os.path.realpath(expand_path(mount.path, host_home)))
    if not real.is_dir():
        raise MountError(f"mount path is not an existing directory: {real}")
    if any(char in str(real) for char in FORBIDDEN_PATH_CHARS):
        raise MountError(f"mount path contains a comma, quote or newline: {real}")
    for denied in denied_paths(host_home, jail_home):
        if is_within(real, denied) or is_within(denied, real):
            raise MountError(f"refusing to mount {real}: it overlaps sensitive path {denied}")
    return ResolvedMount(path=real, readonly=mount.mode == "ro")


def resolve_mounts(
    mounts: Sequence[Mount], host_home: Path, jail_home: Path
) -> list[ResolvedMount]:
    resolved: list[ResolvedMount] = []
    seen: set[PurePosixPath] = set()
    for mount in mounts:
        item = resolve_mount(mount, host_home, jail_home)
        key = _fold(item.path)
        if key in seen:
            raise MountError(f"duplicate mount: {item.path}")
        seen.add(key)
        resolved.append(item)
    return resolved


def parse_mount_option(value: str) -> Mount:
    """Parse an ad-hoc `--mount PATH[:ro|:rw]` value."""
    if value.endswith(":ro"):
        return Mount(path=value.removesuffix(":ro"), mode="ro")
    return Mount(path=value.removesuffix(":rw"))


def outside_shared_roots(mount: ResolvedMount) -> bool:
    """True if Docker Desktop does not share this path by default."""
    return not any(is_within(mount.path, Path(root)) for root in DOCKER_DESKTOP_SHARED_ROOTS)


def _containing_mount(path: Path, mounts: Sequence[ResolvedMount]) -> ResolvedMount | None:
    # The deepest mount wins when mounts are nested.
    matches = [m for m in mounts if is_within(path, m.path)]
    return max(matches, key=lambda m: len(m.path.parts), default=None)


def _map_into_mount(path: Path, mount: ResolvedMount) -> Path:
    # Re-root onto the mount's spelling so the path exists in the case-sensitive container.
    return mount.path.joinpath(*path.parts[len(mount.path.parts) :])


def is_covered(path: Path, mounts: Sequence[ResolvedMount]) -> bool:
    return _containing_mount(Path(os.path.realpath(path)), mounts) is not None


def plan_start(
    mounts: Sequence[ResolvedMount],
    start: Path,
    host_home: Path,
    jail_home: Path,
    mode: Literal["rw", "ro"] = "rw",
) -> tuple[list[ResolvedMount], Path, str | None]:
    """Choose where the agent starts, mounting that dir for this run if no mount covers it.

    Args:
        mounts: The project's configured and ad-hoc mounts.
        start: The host dir to start in (the current dir, or --workdir).
        host_home: Host home dir, for the denylist.
        jail_home: JAIL_HOME, for the denylist.
        mode: How to mount the start dir when no mount covers it.

    Returns:
        The mounts for this run, the start dir inside the container, and a
        notice when the start dir was added as a mount for this run only.
    """
    start = Path(os.path.realpath(start))
    mount = _containing_mount(start, mounts)
    if mount is not None:
        return list(mounts), _map_into_mount(start, mount), None
    try:
        added = resolve_mount(Mount(path=str(start), mode=mode), host_home, jail_home)
    except MountError as exc:
        raise MountError(
            f"cannot mount the start directory ({exc}); cd into a work dir or pass --workdir"
        ) from None
    access = "read-only" if added.readonly else "read/write"
    return [*mounts, added], added.path, f"mounting {added.path} {access} for this run"
