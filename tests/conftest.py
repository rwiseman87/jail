from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def no_docker_exec(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests must never replace the test process with docker."""

    def refuse(argv: object, env: object) -> None:
        raise AssertionError("unit test reached exec_docker; use --dry-run or stub it")

    monkeypatch.setattr("jail.cli.launch.exec_docker", refuse)


@pytest.fixture
def host_home(tmp_path: Path) -> Path:
    """A fake host home with sensitive dirs and a few repos."""
    home = tmp_path / "home"
    for rel in (".ssh", ".config", "code/repo-a/.git", "code/org/repo-b/.git", "notes"):
        (home / rel).mkdir(parents=True)
    (home / "code/repo-a/.git/config").write_text("[core]\n")
    return Path(os.path.realpath(home))


@pytest.fixture
def jail_home(tmp_path: Path) -> Path:
    path = tmp_path / "jail"
    path.mkdir()
    return Path(os.path.realpath(path))
