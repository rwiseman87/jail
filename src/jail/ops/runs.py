"""Run records and their logs."""

from __future__ import annotations

from datetime import datetime

from jail.docker import (
    LABEL_AGENT,
    LABEL_PROJECT,
    LABEL_RUN,
    DockerError,
    container_logs,
    container_state,
    list_containers,
    remove_container,
)
from jail.locks import project_in_use
from jail.paths import Environment
from jail.runs import (
    RunRecord,
    latest_run,
    list_runs,
    load_run,
    run_log_path,
    save_run,
    write_run_log,
)
from jail.sessions import now_iso


def resolve_run(env: Environment, run_id: str | None) -> RunRecord:
    """The run with this id or unambiguous id prefix; the most recent one for None."""
    if run_id is None:
        record = latest_run(env.paths.home)
        if record is None:
            raise DockerError("no runs recorded yet; check `jail history`")
        return record
    record = load_run(env.paths.home, run_id)
    if record is not None:
        return record
    matches = [item for item in list_runs(env.paths.home) if item.id.startswith(run_id)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise DockerError(f"run id {run_id!r} is ambiguous; pass more characters")
    raise DockerError(f"no record of run {run_id!r}; check `jail history`")


def finish_abandoned_runs(env: Environment) -> None:
    """Record the end of runs whose jail process died before it could.

    A launch holds its project's lock until it has saved the finished record,
    so an unfinished record whose project lock is free was abandoned: the
    console closed its terminal, the process was killed, or it crashed. Its
    container's exit code and logs are kept and the container removed, as the
    launch would have done. A container still running is left alone; one that
    is gone leaves the exit code unknown. Without Docker nothing changes.
    """
    for record in list_runs(env.paths.home):
        if record.finished_at is not None:
            continue
        project_dir = env.paths.project_dir(record.project)
        if project_dir.is_dir() and project_in_use(project_dir):
            continue
        try:
            state = container_state(record.container) if record.container else None
        except DockerError:
            continue
        if state is not None and state.get("Running"):
            continue
        if state is None:
            record.finished_at = now_iso()
        else:
            finished = datetime.fromisoformat(state["FinishedAt"])
            record.finished_at = finished.isoformat(timespec="seconds")
            record.exit_code = int(state["ExitCode"])
        if record.container:
            if not run_log_path(env.paths.home, record.id).exists():
                captured = container_logs(record.container)
                if captured:
                    write_run_log(env.paths.home, record.id, captured)
            remove_container(record.container)
        save_run(env.paths.home, record)


def run_log_text(env: Environment, record: RunRecord, from_docker: bool = False) -> str:
    """The run's captured output, or Docker's logs for its container when none was
    captured (or from_docker asks for them).
    """
    path = run_log_path(env.paths.home, record.id)
    if not from_docker and path.exists():
        return path.read_text(encoding="utf-8", errors="replace")
    if record.container is None:
        raise DockerError(f"run {record.id} has no container name")
    text = container_logs(record.container)
    if not text:
        raise DockerError(
            f"no logs for run {record.id}; the container may have exited and been removed"
        )
    return text


def _labels(raw: str) -> dict[str, str]:
    labels: dict[str, str] = {}
    for part in raw.split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            labels[key] = value
    return labels


def running_containers() -> list[dict[str, str]]:
    """The jail containers running now: project, agent, run id, name and status."""
    rows: list[dict[str, str]] = []
    for item in list_containers():
        labels = _labels(item.get("Labels", ""))
        rows.append(
            {
                "project": labels.get(LABEL_PROJECT, "?"),
                "agent": labels.get(LABEL_AGENT, "?"),
                "run_id": labels.get(LABEL_RUN, "-"),
                "name": item.get("Names", "?"),
                "status": item.get("Status", "?"),
            }
        )
    return rows
