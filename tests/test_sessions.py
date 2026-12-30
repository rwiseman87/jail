from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from helpers import CliRunnerFn, after_image, last_argv, ok, write_claude_session, write_pi_session

from jail.sessions import list_named


def test_session_list_search_and_name(
    run_cli: CliRunnerFn, jail_home: Path, host_home: Path
) -> None:
    ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    write_pi_session(jail_home, "default", "pi-1111", cwd, "fix the flaky parser")
    write_claude_session(jail_home, "default", "claude-2222", cwd, "review the parser")

    listing = ok(run_cli("session", "list"))
    assert "pi-1111" in listing and "claude-2222" in listing
    assert str(cwd) in listing

    found = ok(run_cli("session", "search", "flaky"))
    assert "pi-1111" in found and "fix the flaky parser" in found
    assert "claude-2222" not in found

    ok(run_cli("session", "name", "parsers", "pi-1111"))
    assert "parsers" in ok(run_cli("session", "list"))
    named = list_named(jail_home / "projects" / "default")
    assert named["parsers"].session_id == "pi-1111"
    argv = last_argv(ok(run_cli("pi", "--session", "parsers", "--dry-run", extra_env=None)))
    after = after_image(argv)
    assert "--session" in after
    assert any("/home/jail/.pi/agent/sessions/" in arg for arg in after)

    # A name records its agent, so it needs no --agent, whichever agent that is.
    ok(run_cli("session", "name", "reviews", "claude-2222"))
    ok(run_cli("session", "name", "reviews-too", "reviews"))
    assert list_named(jail_home / "projects" / "default")["reviews-too"].agent == "claude"
    refused = run_cli("session", "name", "other", "reviews", "--agent", "pi")
    assert refused.exit_code == 1 and "belongs to claude" in refused.output


def test_launch_resumes_by_id_or_continues(
    run_cli: CliRunnerFn, jail_home: Path, host_home: Path
) -> None:
    ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    write_pi_session(jail_home, "default", "pi-1111", cwd, "hello")
    write_claude_session(jail_home, "default", "claude-2222", cwd, "hello")

    pi = after_image(last_argv(ok(run_cli("pi", "--resume", "pi-1111", "--dry-run"))))
    assert pi[-2] == "--session" and pi[-1].endswith("/.pi/agent/sessions/group/pi-1111.jsonl")
    claude = after_image(last_argv(ok(run_cli("claude", "--resume", "claude-2222", "--dry-run"))))
    assert claude[-2:] == ["--resume", "claude-2222"]
    assert after_image(last_argv(ok(run_cli("pi", "--continue", "--dry-run"))))[-1] == "--continue"

    assert "no pi session 'nope'" in run_cli("pi", "--resume", "nope", "--dry-run").output
    both = run_cli("pi", "--resume", "pi-1111", "--continue", "--dry-run")
    assert both.exit_code != 0 and "cannot be used together" in both.output


def test_launching_an_unknown_session_name_starts_new_and_binds(
    run_cli: CliRunnerFn, jail_home: Path, host_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    write_pi_session(jail_home, "default", "pi-before", cwd)

    def agent_saves_a_session(argv: list[str], env: dict[str, str]) -> None:
        write_pi_session(jail_home, "default", "pi-new", cwd)

    monkeypatch.setattr("jail.cli.launch._preflight", lambda env, config: None)
    monkeypatch.setattr("jail.cli.launch.exec_docker", agent_saves_a_session)
    ok(run_cli("run", "--session", "fresh"))
    named = list_named(jail_home / "projects" / "default")
    assert named["fresh"].session_id == "pi-new"
    # The name now resumes that session.
    argv = after_image(last_argv(ok(run_cli("run", "--session", "fresh", "--dry-run"))))
    assert argv[-1].endswith("/pi-new.jsonl")


def test_session_fork_keeps_original_and_names_copy(
    run_cli: CliRunnerFn, jail_home: Path, host_home: Path
) -> None:
    ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    original = write_pi_session(jail_home, "default", "pi-original", cwd, "keep me")
    before = original.read_text()
    output = ok(run_cli("session", "fork", "pi-original", "--name", "copy"))
    assert "forked" in output and "copy" in output
    assert original.read_text() == before
    files = list(original.parent.glob("*.jsonl"))
    assert len(files) == 2
    forked = next(path for path in files if path != original)
    header = json.loads(forked.read_text().splitlines()[0])
    assert header["id"] != "pi-original"
    named = list_named(jail_home / "projects" / "default")["copy"]
    assert named.session_id == header["id"]

    claude = write_claude_session(jail_home, "default", "claude-old", cwd, "hello")
    assert "forked" in ok(run_cli("session", "fork", "claude-old"))
    new_claude = [p for p in claude.parent.glob("*.jsonl") if p != claude]
    assert len(new_claude) == 1
    assert json.loads(new_claude[0].read_text().splitlines()[0])["sessionId"] != "claude-old"


def test_session_prune_removes_old_sessions_and_names(
    run_cli: CliRunnerFn, jail_home: Path, host_home: Path
) -> None:
    ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    old = write_pi_session(jail_home, "default", "old-one", cwd, "old")
    keep = write_pi_session(jail_home, "default", "new-one", cwd, "new")
    old_time = time.time() - 40 * 86400
    os.utime(old, (old_time, old_time))
    ok(run_cli("session", "name", "old", "old-one"))

    output = ok(run_cli("session", "prune", "--older-than", "30", "--yes"))
    assert "old-one" in output and "removed name" in output
    assert not old.exists() and keep.exists()
    assert "old" not in list_named(jail_home / "projects" / "default")


def test_session_commands_never_follow_symlinks_the_sandbox_plants(
    run_cli: CliRunnerFn, jail_home: Path, host_home: Path
) -> None:
    ok(run_cli("init"))
    cwd = host_home / "code" / "repo-a"
    secret = host_home / "secret.txt"
    secret.write_text("AWS_SECRET=hunter2\n")
    # A file link into the host, among real sessions.
    real = write_claude_session(jail_home, "default", "claude-real", cwd, "keep me")
    (real.parent / "claude-link.jsonl").symlink_to(secret)
    # The pi sessions dir swapped for a link to a host dir with an old jsonl file.
    host_dir = host_home / "host-dir"
    host_dir.mkdir()
    host_file = host_dir / "notes.jsonl"
    host_file.write_text("{}\n")
    os.utime(host_file, (0, 0))
    (jail_home / "projects" / "default" / "home" / ".pi" / "agent").mkdir(parents=True)
    (jail_home / "projects" / "default" / "home" / ".pi" / "agent" / "sessions").symlink_to(
        host_dir
    )

    listed = ok(run_cli("session", "list"))
    assert "claude-real" in listed
    assert "claude-link" not in listed and "notes" not in listed
    assert "no matches" in ok(run_cli("session", "search", "hunter2"))
    assert run_cli("session", "fork", "claude-link").exit_code != 0
    ok(run_cli("session", "prune", "--older-than", "1", "--yes"))
    assert host_file.exists() and secret.read_text() == "AWS_SECRET=hunter2\n"
    assert not any(
        "hunter2" in p.read_text() for p in real.parent.glob("*.jsonl") if not p.is_symlink()
    )
