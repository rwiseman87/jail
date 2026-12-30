from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner, Result
from helpers import SECRET, CliRunnerFn

from jail.cli import cli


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


@pytest.fixture
def run_cli(host_home: Path, jail_home: Path, monkeypatch: pytest.MonkeyPatch) -> CliRunnerFn:
    """Invoke jail in-process, starting in ~/code/repo-a (a repo) by default."""
    env: dict[str, str | None] = {
        "HOME": str(host_home),
        "JAIL_HOME": str(jail_home),
        "JAIL_PROJECT": None,
        "UNSLOTH_API_KEY": SECRET,
        "EDITOR": "true",
        "VISUAL": None,
    }

    def invoke(
        *args: str,
        extra_env: dict[str, str | None] | None = None,
        cwd: Path | None = None,
    ) -> Result:
        monkeypatch.chdir(cwd or host_home / "code" / "repo-a")
        return CliRunner().invoke(cli, list(args), env={**env, **(extra_env or {})})

    return invoke


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Real launches with Docker stubbed out: records the argv jail would exec."""
    calls: list[list[str]] = []
    monkeypatch.setattr("jail.cli.launch._preflight", lambda env, config: None)
    monkeypatch.setattr("jail.cli.launch.exec_docker", lambda argv, env: calls.append(list(argv)))
    return calls
