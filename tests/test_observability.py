from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import Result

from jail.locks import ProjectLock, ProjectLockError
from jail.runs import write_run_log


def _ok(result: Result) -> str:
    assert result.exit_code == 0, result.output
    return result.output


def test_launch_records_a_run_and_history_shows_it(
    run_cli: Any, jail_home: Path, launched: list[list[str]]
) -> None:
    _ok(run_cli("init"))
    _ok(run_cli("run"))
    assert len(launched) == 1
    runs = jail_home / "runs"
    records = list(runs.glob("*.json"))
    assert len(records) == 1
    record = json.loads(records[0].read_text())
    assert (record["project"], record["agent"], record["exit_code"]) == ("default", "pi", 0)
    assert record["finished_at"] is not None
    assert "UNSLOTH_API_KEY" in record["env_names"]
    assert "fake-test-key-value" not in records[0].read_text()

    output = _ok(run_cli("history"))
    assert "default" in output and "pi" in output and "exit=0" in output
    data = json.loads(_ok(run_cli("history", "--json")))
    assert data[0]["id"] == record["id"]

    write_run_log(jail_home, record["id"], "hello from the sandbox\n")
    assert _ok(run_cli("logs")) == "hello from the sandbox\n"
    assert _ok(run_cli("logs", record["id"][:10])) == "hello from the sandbox\n"


def test_logs_uses_latest_record_when_no_id(
    run_cli: Any, jail_home: Path, launched: list[list[str]]
) -> None:
    _ok(run_cli("init"))
    _ok(run_cli("run"))
    record = next((jail_home / "runs").glob("*.json"))
    run_id = json.loads(record.read_text())["id"]
    write_run_log(jail_home, run_id, "captured\n")
    assert _ok(run_cli("logs")) == "captured\n"
    assert _ok(run_cli("logs", run_id)) == "captured\n"


def test_ps_formats_labelled_containers(run_cli: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _ok(run_cli("init"))
    monkeypatch.setattr(
        "jail.cli.observability.list_containers",
        lambda: [
            {
                "Names": "jail-default-abc123",
                "Labels": "jail.project=default,jail.agent=pi,jail.run=r1",
                "Status": "Up 2 minutes",
            }
        ],
    )
    output = _ok(run_cli("ps"))
    assert "default" in output and "pi" in output and "r1" in output
    assert "jail-default-abc123" in output
    assert json.loads(_ok(run_cli("ps", "--json")))[0]["Names"] == "jail-default-abc123"


def test_second_run_is_blocked_by_the_project_lock(
    run_cli: Any, jail_home: Path, launched: list[list[str]]
) -> None:
    _ok(run_cli("init"))
    lock = ProjectLock(jail_home / "projects" / "default", "default")
    lock.acquire()
    try:
        result = run_cli("run")
        assert result.exit_code == 1
        assert "already in use" in result.output
        assert not launched
    finally:
        lock.release()
    _ok(run_cli("run"))
    assert len(launched) == 1


def test_lock_rejects_a_second_holder(tmp_path: Path) -> None:
    lock = ProjectLock(tmp_path, "p")
    lock.acquire()
    other = ProjectLock(tmp_path, "p")
    with pytest.raises(ProjectLockError):
        other.acquire()
    lock.release()
