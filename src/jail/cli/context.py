"""Commands for the briefs and notes in every run's context bundle."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from jail.cli import common
from jail.config import ConfigError
from jail.context import add_note, brief_template, read_text_lenient, recent_notes
from jail.fsutil import ensure_private_dir
from jail.paths import Environment


def _global_option[F: Callable[..., Any]](func: F) -> F:
    return click.option(
        "-g",
        "--global",
        "global_",
        is_flag=True,
        help="The global brief or notes, which every project's context starts with.",
    )(func)


def _target(env: Environment, project_name: str | None, global_: bool) -> str | None:
    """The project to act on, or None for the global brief and notes."""
    if global_:
        if project_name is not None:
            raise click.UsageError("use --global or --project, not both")
        return None
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    return project


def _brief_file(env: Environment, project: str | None) -> Path:
    return env.paths.global_brief_file if project is None else env.paths.brief_file(project)


def _notes_dir(env: Environment, project: str | None) -> Path:
    return env.paths.global_notes_dir if project is None else env.paths.notes_dir(project)


def _label(project: str | None) -> str:
    return "the global context" if project is None else f"project {project}"


@click.group(name="brief")
def brief_group() -> None:
    """Show or edit a project's brief, or the global one."""


@brief_group.command(name="show")
@common.project_option
@_global_option
@click.pass_obj
def brief_show(env: Environment, project_name: str | None, global_: bool) -> None:
    """Print the brief."""
    project = _target(env, project_name, global_)
    path = _brief_file(env, project)
    text = read_text_lenient(path)
    if text is None:
        if path.exists():
            raise ConfigError(f"can't read {path}")
        edit = "jail brief edit --global" if project is None else f"jail brief edit -P {project}"
        raise ConfigError(f"{_label(project)} has no brief yet; run `{edit}`")
    click.echo(text, nl=False)


@brief_group.command(name="edit")
@common.project_option
@_global_option
@click.pass_obj
def brief_edit(env: Environment, project_name: str | None, global_: bool) -> None:
    """Open the brief in $EDITOR, creating it from a template if needed."""
    project = _target(env, project_name, global_)
    if project is None:
        ensure_private_dir(env.paths.home)
    path = _brief_file(env, project)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(brief_template(project), encoding="utf-8")
    click.edit(filename=str(path))
    click.echo(str(path))


@brief_group.command(name="path")
@common.project_option
@_global_option
@click.pass_obj
def brief_path(env: Environment, project_name: str | None, global_: bool) -> None:
    """Print the brief's path."""
    project = _target(env, project_name, global_)
    click.echo(str(_brief_file(env, project)))


@click.group(name="note")
def note_group() -> None:
    """Add or list notes that agents see in their context bundle.

    Project notes reach that project's agents; global notes (--global) reach every project's.
    """


@note_group.command(name="add")
@click.argument("text", nargs=-1, required=True)
@common.project_option
@_global_option
@click.pass_obj
def note_add(
    env: Environment, text: tuple[str, ...], project_name: str | None, global_: bool
) -> None:
    """Add a note."""
    project = _target(env, project_name, global_)
    if project is None:
        ensure_private_dir(env.paths.home)
    path = add_note(_notes_dir(env, project), " ".join(text))
    click.echo(f"added note {path.stem}")


@note_group.command(name="list")
@common.project_option
@_global_option
@click.option("-n", "--limit", default=20, show_default=True, type=click.IntRange(1, 200))
@click.pass_obj
def note_list(env: Environment, project_name: str | None, global_: bool, limit: int) -> None:
    """List recent notes, newest first."""
    project = _target(env, project_name, global_)
    notes = recent_notes(_notes_dir(env, project), limit=limit)
    if not notes:
        click.echo(f"no notes in {_label(project)}")
        return
    for stamp, _, text in notes:
        first = text.strip().splitlines()[0] if text.strip() else ""
        click.echo(f"{stamp}  {first}")


@note_group.command(name="path")
@common.project_option
@_global_option
@click.pass_obj
def note_path(env: Environment, project_name: str | None, global_: bool) -> None:
    """Print the notes directory."""
    project = _target(env, project_name, global_)
    click.echo(str(_notes_dir(env, project)))


COMMANDS: tuple[click.Command, ...] = (brief_group, note_group)
