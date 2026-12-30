from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import CliRunnerFn, ok

from jail.docker import DockerError
from jail.locks import ProjectLock
from jail.runs import RunRecord, load_run, save_run, write_run_log


def test_launch_records_a_run_and_history_shows_it(
    run_cli: CliRunnerFn, jail_home: Path, launched: list[list[str]]
) -> None:
    ok(run_cli("init"))
    ok(run_cli("run"))
    assert len(launched) == 1
    runs = jail_home / "runs"
    records = list(runs.glob("*.json"))
    assert len(records) == 1
    record = json.loads(records[0].read_text())
    assert (record["project"], record["agent"], record["exit_code"]) == ("default", "pi", 0)
    assert record["finished_at"] is not None
    assert "UNSLOTH_API_KEY" in record["env_names"]
    assert "fake-test-key-value" not in records[0].read_text()

    output = ok(run_cli("history"))
    assert "default" in output and "pi" in output and "exit=0" in output
    data = json.loads(ok(run_cli("history", "--json")))
    assert data[0]["id"] == record["id"]

    write_run_log(jail_home, record["id"], "hello from the sandbox\n")
    assert ok(run_cli("logs")) == "hello from the sandbox\n"
    assert ok(run_cli("logs", record["id"][:10])) == "hello from the sandbox\n"
    # A damaged record is skipped with a clean error, not a crash.
    (runs / "damaged.json").write_text("{}")
    assert isinstance(run_cli("logs", "damaged").exception, SystemExit)


def test_ps_formats_labelled_containers(
    run_cli: CliRunnerFn, monkeypatch: pytest.MonkeyPatch
) -> None:
    ok(run_cli("init"))

    def containers() -> list[dict[str, str]]:
        return [
            {
                "Names": "jail-default-abc123",
                "Labels": "jail.project=default,jail.agent=pi,jail.run=r1",
                "Status": "Up 2 minutes",
            }
        ]

    # `ps --json` prints Docker's records; the table goes through the shared rows.
    monkeypatch.setattr("jail.cli.observability.list_containers", containers)
    monkeypatch.setattr("jail.ops.runs.list_containers", containers)
    output = ok(run_cli("ps"))
    assert "default" in output and "pi" in output and "r1" in output
    assert "jail-default-abc123" in output
    assert json.loads(ok(run_cli("ps", "--json")))[0]["Names"] == "jail-default-abc123"


def test_second_run_is_blocked_by_the_project_lock(
    run_cli: CliRunnerFn, jail_home: Path, launched: list[list[str]]
) -> None:
    ok(run_cli("init"))
    lock = ProjectLock(jail_home / "projects" / "default", "default")
    lock.acquire()
    try:
        result = run_cli("run")
        assert result.exit_code == 1
        assert "already in use" in result.output
        assert not launched
    finally:
        lock.release()
    ok(run_cli("run"))
    assert len(launched) == 1


def _unfinished_run(jail_home: Path, run_id: str) -> RunRecord:
    record = RunRecord(
        id=run_id,
        started_at="2026-12-30T20:03:39+00:00",
        project="default",
        agent="claude",
        container=f"jail-default-{run_id}",
    )
    save_run(jail_home, record)
    return record


def test_history_finishes_a_run_whose_jail_process_died(
    run_cli: CliRunnerFn, jail_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ok(run_cli("init"))
    record = _unfinished_run(jail_home, "r1")
    removed: list[str] = []
    state = {"Running": False, "ExitCode": 143, "FinishedAt": "2026-12-30T21:02:02.107125925Z"}
    monkeypatch.setattr("jail.ops.runs.container_state", lambda name: state)
    monkeypatch.setattr("jail.ops.runs.container_logs", lambda name: "agent output\n")
    monkeypatch.setattr("jail.ops.runs.remove_container", removed.append)

    assert "exit=143" in ok(run_cli("history"))
    finished = load_run(jail_home, "r1")
    assert finished is not None
    assert finished.finished_at == "2026-12-30T21:02:02+00:00"
    assert removed == [record.container]
    assert ok(run_cli("logs", "r1")) == "agent output\n"


def test_history_leaves_live_and_unknown_runs_running(
    run_cli: CliRunnerFn, jail_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ok(run_cli("init"))
    _unfinished_run(jail_home, "r1")

    def no_docker(name: str) -> None:
        raise DockerError("cannot run docker container inspect")

    # The project lock is held: a jail process is still running it.
    monkeypatch.setattr("jail.ops.runs.container_state", no_docker)
    lock = ProjectLock(jail_home / "projects" / "default", "default")
    lock.acquire()
    try:
        assert "running" in ok(run_cli("history"))
    finally:
        lock.release()
    # Docker cannot be asked, or the container is still up: nothing to record yet.
    assert "running" in ok(run_cli("history"))
    monkeypatch.setattr("jail.ops.runs.container_state", lambda name: {"Running": True})
    assert "running" in ok(run_cli("history"))
    # The container is gone: finished, exit code unknown.
    monkeypatch.setattr("jail.ops.runs.container_state", lambda name: None)
    monkeypatch.setattr("jail.ops.runs.container_logs", lambda name: "")
    monkeypatch.setattr("jail.ops.runs.remove_container", lambda name: False)
    assert "exit=None" in ok(run_cli("history"))
    finished = load_run(jail_home, "r1")
    assert finished is not None and finished.finished_at is not None
