"""Run history, captured logs and live containers."""

from __future__ import annotations

import json
from dataclasses import asdict

import click

from jail.cli import common
from jail.docker import list_containers
from jail.ops.runs import finish_abandoned_runs, resolve_run, run_log_text, running_containers
from jail.paths import Environment
from jail.runs import RunRecord, list_runs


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
    finish_abandoned_runs(env)
    records = list_runs(env.paths.home)
    if project_name is not None:
        records = [record for record in records if record.project == project_name]
    records = records[:limit]
    if as_json:
        click.echo(json.dumps([asdict(record) for record in records], indent=2))
        return
    if not records:
        click.echo("no runs recorded yet")
        return
    for record in records:
        click.echo(_format_record(record))


@click.command(name="logs")
@click.argument("run_id", required=False)
@click.option("--docker", "from_docker", is_flag=True, help="Ask Docker for the container's logs.")
@click.pass_obj
def logs(env: Environment, run_id: str | None, from_docker: bool) -> None:
    """Print the captured output of a run (default: the most recent)."""
    click.echo(run_log_text(env, resolve_run(env, run_id), from_docker), nl=False)


@click.command(name="ps")
@click.option("--json", "as_json", is_flag=True, help="Print Docker's container records as JSON.")
@click.pass_obj
def ps(env: Environment, as_json: bool) -> None:
    """List jail containers that are currently running."""
    if as_json:
        click.echo(json.dumps(list_containers(), indent=2))
        return
    rows = running_containers()
    if not rows:
        click.echo("no running jail containers")
        return
    for row in rows:
        click.echo(
            f"{row['project']:12}  {row['agent']:7}  {row['run_id']:22}  {row['name']}  "
            f"{row['status']}"
        )


COMMANDS: tuple[click.Command, ...] = (history, logs, ps)
