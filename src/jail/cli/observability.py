"""Run history, captured logs and live containers."""

from __future__ import annotations

import json

import click

from jail.cli import common
from jail.docker import DockerError, container_logs, list_containers
from jail.paths import Environment
from jail.runs import (
    RunRecord,
    latest_run,
    list_runs,
    load_run,
    run_log_path,
)

RUNS_COMMANDS_TAG = "runs"


def _format_record(record: RunRecord) -> str:
    stamp = record.started_at.replace("T", " ")
    status = "running" if record.finished_at is None else f"exit={record.exit_code}"
    endpoint = record.endpoint or "-"
    session = f" session={record.session}" if record.session else ""
    return f"{record.id}  {stamp}  {record.project}  {record.agent}  {endpoint}{session}  {status}"


@click.command(name="history")
@common.project_option
@click.option("-n", "--limit", default=20, show_default=True, type=click.IntRange(1, 500))
@click.option("--json", "as_json", is_flag=True, help="Print JSON records.")
@click.pass_obj
def history(env: Environment, project_name: str | None, limit: int, as_json: bool) -> None:
    """Show recent jail runs."""
    records = list_runs(env.paths.home)
    if project_name is not None:
        records = [record for record in records if record.project == project_name]
    records = records[:limit]
    if as_json:
        click.echo(json.dumps([record.to_dict() for record in records], indent=2))
        return
    if not records:
        click.echo("no runs recorded yet")
        return
    for record in records:
        click.echo(_format_record(record))


def _resolve_run(env: Environment, run_id: str | None) -> RunRecord:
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


@click.command(name="logs")
@click.argument("run_id", required=False)
@click.option("--docker", "from_docker", is_flag=True, help="Ask Docker for the container's logs.")
@click.pass_obj
def logs(env: Environment, run_id: str | None, from_docker: bool) -> None:
    """Print the captured output of a run (default: the most recent)."""
    record = _resolve_run(env, run_id)
    path = run_log_path(env.paths.home, record.id)
    if not from_docker and path.exists():
        click.echo(path.read_text(encoding="utf-8", errors="replace"), nl=False)
        return
    if record.container is None:
        raise DockerError(f"run {record.id} has no container name")
    text = container_logs(record.container)
    if not text:
        raise DockerError(
            f"no logs for run {record.id}; the container may have exited and been removed"
        )
    click.echo(text, nl=False)


@click.command(name="ps")
@click.option("--json", "as_json", is_flag=True, help="Print Docker's container records as JSON.")
@click.pass_obj
def ps(env: Environment, as_json: bool) -> None:
    """List jail containers that are currently running."""
    containers = list_containers()
    if as_json:
        click.echo(json.dumps(containers, indent=2))
        return
    if not containers:
        click.echo("no running jail containers")
        return
    for item in containers:
        labels = _labels(item.get("Labels", ""))
        project = labels.get("jail.project", "?")
        agent = labels.get("jail.agent", "?")
        run_id = labels.get("jail.run", "-")
        name = item.get("Names", "?")
        status = item.get("Status", "?")
        click.echo(f"{project:12}  {agent:7}  {run_id:22}  {name}  {status}")


def _labels(raw: str) -> dict[str, str]:
    labels: dict[str, str] = {}
    for part in raw.split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            labels[key] = value
    return labels


@click.command(name="last")
@click.pass_obj
def last(env: Environment) -> None:
    """Show the most recent run record."""
    record = latest_run(env.paths.home)
    if record is None:
        click.echo("no runs recorded yet")
        return
    click.echo(json.dumps(record.to_dict(), indent=2))


COMMANDS: tuple[click.Command, ...] = (history, logs, ps, last)
