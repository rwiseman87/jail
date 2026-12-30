"""Commands for the project brief and notes."""

from __future__ import annotations

import click

from jail.cli import common
from jail.config import ConfigError
from jail.context import add_note, brief_template, read_text_lenient, recent_notes
from jail.paths import Environment


@click.group(name="brief")
def brief_group() -> None:
    """Show or edit a project's brief."""


@brief_group.command(name="show")
@common.project_option
@click.pass_obj
def brief_show(env: Environment, project_name: str | None) -> None:
    """Print the project brief."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    path = env.paths.brief_file(project)
    text = read_text_lenient(path)
    if text is None:
        if path.exists():
            raise ConfigError(f"can't read {path}")
        raise ConfigError(
            f"project {project!r} has no brief yet; run `jail brief edit -P {project}`"
        )
    click.echo(text, nl=False)


@brief_group.command(name="edit")
@common.project_option
@click.pass_obj
def brief_edit(env: Environment, project_name: str | None) -> None:
    """Open the project brief in $EDITOR, creating it from a template if needed."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    path = env.paths.brief_file(project)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(brief_template(project), encoding="utf-8")
    click.edit(filename=str(path))
    click.echo(str(path))


@brief_group.command(name="path")
@common.project_option
@click.pass_obj
def brief_path(env: Environment, project_name: str | None) -> None:
    """Print the project brief path."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    click.echo(str(env.paths.brief_file(project)))


@click.group(name="note")
def note_group() -> None:
    """Add or list project notes that every agent sees in its context bundle."""


@note_group.command(name="add")
@click.argument("text", nargs=-1, required=True)
@common.project_option
@click.pass_obj
def note_add(env: Environment, text: tuple[str, ...], project_name: str | None) -> None:
    """Add a note to the project's context."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    path = add_note(env.paths, project, " ".join(text))
    click.echo(f"added note {path.stem}")


@note_group.command(name="list")
@common.project_option
@click.option("-n", "--limit", default=20, show_default=True, type=click.IntRange(1, 200))
@click.pass_obj
def note_list(env: Environment, project_name: str | None, limit: int) -> None:
    """List recent project notes, newest first."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    notes = recent_notes(env.paths, project, limit=limit)
    if not notes:
        click.echo(f"no notes in project {project}")
        return
    for stamp, _, text in notes:
        first = text.strip().splitlines()[0] if text.strip() else ""
        click.echo(f"{stamp}  {first}")


@note_group.command(name="path")
@common.project_option
@click.pass_obj
def note_path(env: Environment, project_name: str | None) -> None:
    """Print the project notes directory."""
    config = common.load(env)
    project, _ = common.resolve_project(env, config, project_name)
    click.echo(str(env.paths.notes_dir(project)))


COMMANDS: tuple[click.Command, ...] = (brief_group, note_group)
