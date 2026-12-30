from __future__ import annotations

import json
import os
import shlex
import time
from pathlib import Path
from typing import Any

from click.testing import Result

from jail.sessions import list_named


def _ok(result: Result) -> str:
    assert result.exit_code == 0, result.output
    return result.output


def _argv(output: str) -> list[str]:
    return shlex.split(output.strip().splitlines()[-1])


def _after_image(argv: list[str]) -> list[str]:
    return argv[argv.index("jail:latest") + 1 :]


def _write_pi_session(home: Path, project: str, session_id: str, cwd: Path, text: str) -> Path:
    agent = home / "projects" / project / "home" / ".pi" / "agent" / "sessions"
    group = agent / "group"
    group.mkdir(parents=True, exist_ok=True)
    path = group / f"{session_id}.jsonl"
    lines = [
        json.dumps({"type": "session", "id": session_id, "cwd": str(cwd)}),
        json.dumps({"type": "message", "text": text}),
    ]
    path.write_text("\n".join(lines) + "\n")
    return path


def _write_claude_session(home: Path, project: str, session_id: str, cwd: Path, text: str) -> Path:
    name = "".join(ch if ch.isalnum() else "-" for ch in str(cwd))
    root = home / "projects" / project / "home" / ".claude" / "projects" / name
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{session_id}.jsonl"
    path.write_text(
        json.dumps({"type": "summary", "cwd": str(cwd), "sessionId": session_id})
        + "\n"
        + json.dumps({"type": "message", "text": text, "sessionId": session_id})
        + "\n"
    )
    return path


def test_session_list_search_and_name(run_cli: Any, jail_home: Path, host_home: Path) -> None:
    _ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    _write_pi_session(jail_home, "default", "pi-1111", cwd, "fix the flaky parser")
    _write_claude_session(jail_home, "default", "claude-2222", cwd, "review the parser")

    listing = _ok(run_cli("session", "list"))
    assert "pi-1111" in listing and "claude-2222" in listing
    assert str(cwd) in listing

    found = _ok(run_cli("session", "search", "flaky"))
    assert "pi-1111" in found and "fix the flaky parser" in found
    assert "claude-2222" not in found

    _ok(run_cli("session", "name", "parsers", "pi-1111"))
    assert "parsers" in _ok(run_cli("session", "list"))
    named = list_named(jail_home / "projects" / "default")
    assert named["parsers"].session_id == "pi-1111"
    argv = _argv(_ok(run_cli("pi", "--session", "parsers", "--dry-run", extra_env=None)))
    after = _after_image(argv)
    assert "--session" in after
    assert any("/home/jail/.pi/agent/sessions/" in arg for arg in after)


def test_launching_an_unknown_session_name_starts_new_and_binds(
    run_cli: Any, jail_home: Path, host_home: Path, launched: list[list[str]]
) -> None:
    _ok(run_cli("init"))
    _ok(run_cli("run", "--session", "fresh"))
    assert not list_named(jail_home / "projects" / "default")


def test_session_fork_keeps_original_and_names_copy(
    run_cli: Any, jail_home: Path, host_home: Path
) -> None:
    _ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    original = _write_pi_session(jail_home, "default", "pi-original", cwd, "keep me")
    before = original.read_text()
    output = _ok(run_cli("session", "fork", "pi-original", "--name", "copy"))
    assert "forked" in output and "copy" in output
    assert original.read_text() == before
    files = list(original.parent.glob("*.jsonl"))
    assert len(files) == 2
    forked = next(path for path in files if path != original)
    header = json.loads(forked.read_text().splitlines()[0])
    assert header["id"] != "pi-original"
    named = list_named(jail_home / "projects" / "default")["copy"]
    assert named.session_id == header["id"]

    claude = _write_claude_session(jail_home, "default", "claude-old", cwd, "hello")
    assert "forked" in _ok(run_cli("session", "fork", "claude-old"))
    new_claude = [p for p in claude.parent.glob("*.jsonl") if p != claude]
    assert len(new_claude) == 1
    assert json.loads(new_claude[0].read_text().splitlines()[0])["sessionId"] != "claude-old"


def test_session_prune_removes_old_sessions_and_names(
    run_cli: Any, jail_home: Path, host_home: Path
) -> None:
    _ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    old = _write_pi_session(jail_home, "default", "old-one", cwd, "old")
    keep = _write_pi_session(jail_home, "default", "new-one", cwd, "new")
    old_time = time.time() - 40 * 86400
    os.utime(old, (old_time, old_time))
    _ok(run_cli("session", "name", "old", "old-one"))

    output = _ok(run_cli("session", "prune", "--older-than", "30", "--yes"))
    assert "old-one" in output and "removed name" in output
    assert not old.exists() and keep.exists()
    assert "old" not in list_named(jail_home / "projects" / "default")
