"""The interactive launcher, driven by a scripted prompter (no terminal needed)."""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner, Result
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from jail.cli import cli
from jail.config import load_config
from jail.interactive import QuestionaryPrompter

SECRET = "fake-test-key-value"
DEFAULT = object()  # answer marker: accept the prompt's default (pressing Enter)


class FakePrompter:
    """Answers prompts from a script of (kind, answer) pairs, in order."""

    def __init__(self, script: Sequence[tuple[str, Any]]) -> None:
        self.script = list(script)
        self.messages: list[str] = []
        self.notes: list[str] = []

    def _next(self, kind: str, message: str) -> Any:
        self.messages.append(message)
        assert self.script, f"unexpected {kind} prompt: {message}"
        expected, answer = self.script.pop(0)
        assert expected == kind, f"expected a {expected} prompt, got {kind}: {message}"
        return answer

    def select(
        self, message: str, choices: Sequence[tuple[str, str]], default: str | None = None
    ) -> str:
        answer = self._next("select", message)
        value = default if answer is DEFAULT else answer
        assert value in [v for v, _ in choices], f"{value!r} not offered for {message}"
        return str(value)

    def text(self, message: str, validate: Callable[[str], str | None]) -> str:
        answer: str = self._next("text", message)
        assert validate(answer) is None, validate(answer)
        return answer

    def path(self, message: str, validate: Callable[[str], str | None]) -> str:
        answer: str = self._next("path", message)
        assert validate(answer) is None, validate(answer)
        return answer

    def confirm(self, message: str, default: bool) -> bool:
        answer = self._next("confirm", message)
        return default if answer is DEFAULT else bool(answer)

    def note(self, message: str) -> None:
        self.notes.append(message)


@pytest.fixture
def launch(
    host_home: Path, jail_home: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., tuple[Result, FakePrompter]]:
    def invoke(
        *args: str,
        script: Sequence[tuple[str, Any]] = (),
        cwd: Path | None = None,
        extra_env: dict[str, str | None] | None = None,
    ) -> tuple[Result, FakePrompter]:
        prompter = FakePrompter(script)
        monkeypatch.setattr("jail.cli.common.prompts_allowed", lambda: True)
        monkeypatch.setattr("jail.cli.common.make_prompter", lambda: prompter)
        monkeypatch.chdir(cwd or host_home / "code" / "repo-a")
        env = {
            "HOME": str(host_home),
            "JAIL_HOME": str(jail_home),
            "JAIL_PROJECT": None,
            "UNSLOTH_API_KEY": SECRET,
            **(extra_env or {}),
        }
        result = CliRunner().invoke(cli, list(args), env=env)
        assert not prompter.script, f"unused answers: {prompter.script}"
        return result, prompter

    return invoke


def _argv(result: Result) -> list[str]:
    assert result.exit_code == 0, result.output
    return shlex.split(result.output.strip().splitlines()[-1])


def _init(jail_home: Path, host_home: Path) -> None:
    result = CliRunner().invoke(
        cli, ["init"], env={"HOME": str(host_home), "JAIL_HOME": str(jail_home)}
    )
    assert result.exit_code == 0, result.output


Launch = Callable[..., tuple[Result, FakePrompter]]


def test_enter_accepts_every_default(
    launch: Launch, host_home: Path, jail_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executed: list[list[str]] = []
    monkeypatch.setattr("jail.cli.launch._preflight", lambda env, config: None)
    monkeypatch.setattr(
        "jail.cli.launch.exec_docker", lambda argv, env: executed.append(list(argv))
    )
    # Bare `jail` with no config: create it, take the default project, mount the repo.
    result, prompter = launch(
        script=[("confirm", DEFAULT), ("select", DEFAULT), ("select", DEFAULT)]
    )
    assert result.exit_code == 0, result.output
    repo = host_home / "code" / "repo-a"
    assert prompter.messages[1:] == ["Project", f"{repo} is not in this project's mounts"]
    assert f"type=bind,src={repo},dst={repo}" in executed[0]
    assert (jail_home / "config.toml").is_file()


def test_start_dir_can_be_added_to_the_project(
    launch: Launch, host_home: Path, jail_home: Path
) -> None:
    _init(jail_home, host_home)
    result, _ = launch("pi", "--dry-run", "-P", "default", script=[("select", "add")])
    _argv(result)
    mounts = load_config(jail_home / "config.toml").project("default").mounts
    assert [m.path for m in mounts] == [str(host_home / "code" / "repo-a")]


def test_session_question_uses_each_agents_sessions(
    launch: Launch, host_home: Path, jail_home: Path
) -> None:
    _init(jail_home, host_home)
    repo = host_home / "code" / "repo-a"
    pi_sessions = jail_home / "projects/default/home/.pi/agent/sessions/--x--"
    pi_sessions.mkdir(parents=True)
    (pi_sessions / "s.jsonl").write_text(json.dumps({"type": "session", "cwd": str(repo)}) + "\n")
    answers = [("select", DEFAULT), ("select", "continue")]
    result, prompter = launch("pi", "--dry-run", "-P", "default", script=answers)
    assert prompter.messages[-1] == "Session" and _argv(result)[-1] == "--continue"
    # pi's sessions do not count for Claude Code; its own transcripts do.
    result, prompter = launch("claude", "--dry-run", "-P", "default", script=[("select", DEFAULT)])
    assert "Session" not in prompter.messages
    encoded = str(repo).replace("/", "-").replace("_", "-").replace(".", "-")
    transcripts = jail_home / "projects/default/home/.claude/projects" / encoded
    transcripts.mkdir(parents=True)
    (transcripts / "s1.jsonl").write_text("{}\n")
    result, _ = launch("claude", "--dry-run", "-P", "default", script=answers)
    assert _argv(result)[-2:] == ["/home/jail/.jail/context.md", "--continue"]


def test_new_project_wizard_end_to_end(launch: Launch, host_home: Path, jail_home: Path) -> None:
    _init(jail_home, host_home)
    result, _ = launch(
        "project",
        "create",
        script=[
            ("text", "work"),
            ("path", "~/code"),
            ("select", "ro"),
            ("path", ""),
            ("select", DEFAULT),  # endpoints: copy from the default project
        ],
    )
    assert result.exit_code == 0, result.output
    work = load_config(jail_home / "config.toml").project("work")
    assert [(m.path, m.mode) for m in work.mounts] == [(str(host_home / "code"), "ro")]
    assert work.endpoint_for("pi") == "custom" and work.endpoint_for("claude") == "account"
    home = jail_home / "projects/work/home"
    assert not (home / ".pi/agent/mcp-auth.json").exists(), "sign-ins are never copied"


def test_launcher_offers_to_import_an_unmanaged_pi_mcp_json(
    launch: Launch, host_home: Path, jail_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executed: list[list[str]] = []
    monkeypatch.setattr("jail.cli.launch._preflight", lambda env, config: None)
    monkeypatch.setattr(
        "jail.cli.launch.exec_docker", lambda argv, env: executed.append(list(argv))
    )
    _init(jail_home, host_home)
    pi_file = jail_home / "projects/default/home/.pi/agent/mcp.json"
    pi_file.parent.mkdir(parents=True)
    fs = {"command": "uvx", "args": ["fs"], "env": {"TOKEN": "${FS_TOKEN}"}}
    gh = {"url": "https://gh/mcp", "headers": {"A": "${GH_TOKEN}"}, "auth": {"provider": "gh"}}
    pi_file.write_text(json.dumps({"mcpServers": {"fs": fs, "gh": gh}}))
    result, prompter = launch(
        "claude",
        "-P",
        "default",
        script=[("confirm", DEFAULT), ("select", DEFAULT)],
        extra_env={"FS_TOKEN": "f", "GH_TOKEN": "g"},
    )
    assert result.exit_code == 0, result.output
    assert "not managed by jail yet" in prompter.messages[0]
    assert executed[0][-4:] == [
        "jail-claude",
        "--append-system-prompt-file",
        "/home/jail/.jail/context.md",
        "--mcp-config=/home/jail/.jail/claude-mcp.json",
    ]
    assert "FS_TOKEN" in executed[0], "the imported servers' keys reach this first run"
    assert "GH_TOKEN" not in executed[0], "a pi-only server's key stays out of Claude Code"


def test_relative_workdir_in_a_terminal(launch: Launch, host_home: Path, jail_home: Path) -> None:
    _init(jail_home, host_home)
    args = ["pi", "--dry-run", "-P", "default", "--workdir", "../org/repo-b"]
    result, _ = launch(*args, script=[("select", DEFAULT)])
    repo_b = host_home / "code/org/repo-b"
    assert f"type=bind,src={repo_b},dst={repo_b}" in _argv(result)


def test_real_prompts_take_keys() -> None:
    def drive(keys: str, ask: Callable[[QuestionaryPrompter], Any]) -> Any:
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            pipe.send_text(keys)
            return ask(QuestionaryPrompter())

    choices = [("a", "A"), ("b", "B")]
    assert drive("\r", lambda p: p.select("Project", choices, default="b")) == "b"
