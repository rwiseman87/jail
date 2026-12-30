"""jail (Just Another Isolated Linux) command-line interface."""

from __future__ import annotations

import click

from jail.cli import (
    common,
    console,
    context,
    doctor,
    endpoints,
    launch,
    manage,
    mcp,
    observability,
    sessions,
    skills,
)
from jail.paths import load_environment


@click.group(
    cls=common.JailGroup,
    invoke_without_command=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Run a coding agent (pi or Claude Code) in a hardened Docker sandbox.

    Without a command, starts the interactive launcher for the default agent
    (same as `jail run`).
    """
    ctx.obj = load_environment()
    if ctx.invoked_subcommand is None:
        ctx.invoke(launch.run)


for _command in (
    *manage.COMMANDS,
    *context.COMMANDS,
    *endpoints.COMMANDS,
    *mcp.COMMANDS,
    *skills.COMMANDS,
    *doctor.COMMANDS,
    *observability.COMMANDS,
    *console.COMMANDS,
    *sessions.COMMANDS,
    *launch.commands(),
):
    cli.add_command(_command)


def main() -> None:
    cli()
