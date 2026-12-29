"""`jail skills`: the skills dir every project loads, read-only in the sandbox."""

from __future__ import annotations

import click

from jail.catalog import skills_in
from jail.fsutil import ensure_private_dir
from jail.paths import Environment


@click.group(name="skills")
def skills_group() -> None:
    """The skills every project loads.

    Copy a skill dir (one with a SKILL.md) into `jail skills path`. Every
    sandbox sees it read-only at ~/.agents/skills, in both agents. Skills a
    repo keeps in its own .agents/skills or .claude/skills still load too.
    """


@skills_group.command(name="path")
@click.pass_obj
def skills_path(env: Environment) -> None:
    """Print the shared skills dir (created if missing)."""
    ensure_private_dir(env.paths.skills_dir)
    click.echo(str(env.paths.skills_dir))


@skills_group.command(name="list")
@click.pass_obj
def skills_list(env: Environment) -> None:
    """List the shared skills."""
    names = skills_in(env.paths.skills_dir)
    for name in names:
        click.echo(name)
    if not names:
        click.echo(f"no skills yet; copy skill dirs into {env.paths.skills_dir}", err=True)


COMMANDS: tuple[click.Command, ...] = (skills_group,)
