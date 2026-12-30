"""Helpers shared by the unit tests."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Protocol

from click.testing import Result

SECRET = "fake-test-key-value"


class CliRunnerFn(Protocol):
    def __call__(
        self, *args: str, extra_env: dict[str, str | None] | None = None, cwd: Path | None = None
    ) -> Result: ...


def ok(result: Result) -> str:
    """The output of a command that must succeed."""
    assert result.exit_code == 0, result.output
    return result.output


def last_argv(output: str) -> list[str]:
    """The command on the output's last line, such as the docker argv of --dry-run."""
    return shlex.split(output.strip().splitlines()[-1])


def after_image(argv: list[str]) -> list[str]:
    """The command run in the container: what follows the image in a docker argv."""
    return argv[argv.index("jail:latest") + 1 :]


def write_pi_session(
    home: Path, project: str, session_id: str, cwd: Path, text: str = "hello"
) -> Path:
    """A pi session file in the project home, as pi writes it."""
    group = home / "projects" / project / "home" / ".pi" / "agent" / "sessions" / "group"
    group.mkdir(parents=True, exist_ok=True)
    path = group / f"{session_id}.jsonl"
    lines = [
        json.dumps({"type": "session", "id": session_id, "cwd": str(cwd)}),
        json.dumps({"type": "message", "text": text}),
    ]
    path.write_text("\n".join(lines) + "\n")
    return path


def write_claude_session(
    home: Path, project: str, session_id: str, cwd: Path, text: str = "hello"
) -> Path:
    """A Claude Code transcript in the project home, as Claude Code writes it."""
    name = "".join(ch if ch.isalnum() else "-" for ch in str(cwd))
    root = home / "projects" / project / "home" / ".claude" / "projects" / name
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{session_id}.jsonl"
    lines = [
        json.dumps({"type": "summary", "cwd": str(cwd), "sessionId": session_id}),
        json.dumps({"type": "message", "text": text, "sessionId": session_id}),
    ]
    path.write_text("\n".join(lines) + "\n")
    return path
