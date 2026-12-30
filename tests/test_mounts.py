from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import jail
from jail.config import Mount
from jail.mounts import (
    MountError,
    ResolvedMount,
    jail_code_paths,
    plan_start,
    resolve_mount,
    resolve_mounts,
)


def test_refuses_credential_dirs_in_any_spelling(host_home: Path, jail_home: Path) -> None:
    (host_home / ".config" / "sub").mkdir()
    (host_home / "code" / "link-to-ssh").symlink_to(host_home / ".ssh")
    for path in (
        host_home,  # contains everything
        host_home / ".ssh",
        host_home / ".SSH",  # APFS is case-insensitive
        host_home / ".config" / "sub",  # inside a denied dir
        host_home / "code" / "link-to-ssh",  # a symlink into one
        Path("/"),
        jail_home,  # jail's own config and project state
    ):
        with pytest.raises(MountError, match="sensitive"):
            resolve_mount(Mount(path=str(path)), host_home, jail_home)


def test_refuses_dirs_holding_the_code_jail_runs_on_the_host(
    host_home: Path, jail_home: Path
) -> None:
    package = Path(jail.__file__).resolve().parent
    assert package in [Path(os.path.realpath(p)) for p in jail_code_paths()]
    for path in (
        package,  # with an editable install, the checkout's own source
        package.parent,  # a dir that contains it, such as the checkout or ~/github
        Path(sys.prefix),  # the venv that imports jail
    ):
        with pytest.raises(MountError, match="sensitive"):
            resolve_mount(Mount(path=str(path)), host_home, jail_home)


def test_rejects_unusable_paths(host_home: Path, jail_home: Path) -> None:
    (host_home / "a,b").mkdir()
    for raw, message in (
        ("code/repo-a", "absolute"),
        (str(host_home / "missing"), "not an existing directory"),
        (str(host_home / "a,b"), "comma"),
    ):
        with pytest.raises(MountError, match=message):
            resolve_mount(Mount(path=raw), host_home, jail_home)
    with pytest.raises(MountError, match="duplicate"):
        resolve_mounts([Mount(path="~/code"), Mount(path="~/code")], host_home, jail_home)
    mount = resolve_mount(Mount(path="~/code", mode="ro"), host_home, jail_home)
    assert mount == ResolvedMount(path=host_home / "code", readonly=True)


def test_start_dir(host_home: Path, jail_home: Path) -> None:
    code = ResolvedMount(path=host_home / "code", readonly=True)
    # Inside a configured mount: nothing is added, and the mount's spelling is used.
    mounts, start, notice = plan_start([code], host_home / "CODE" / "repo-a", host_home, jail_home)
    assert (mounts, start, notice) == ([code], host_home / "code" / "repo-a", None)
    # Outside every mount: mounted read/write for this run only.
    notes = host_home / "notes"
    mounts, start, notice = plan_start([code], notes, host_home, jail_home)
    assert mounts == [code, ResolvedMount(path=notes, readonly=False)]
    assert start == notes and notice is not None and "read/write for this run" in notice


def test_start_in_a_denied_dir_is_refused(host_home: Path, jail_home: Path) -> None:
    with pytest.raises(MountError, match="cannot mount the start directory"):
        plan_start([], host_home, host_home, jail_home)
