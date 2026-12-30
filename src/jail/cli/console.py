"""`jail console`: serve the local operator console on loopback."""

from __future__ import annotations

import click

from jail.paths import Environment


@click.command(name="console")
@click.option("--port", default=8765, show_default=True, type=click.IntRange(0, 65535))
@click.option("--no-open", is_flag=True, help="Print the URL without opening a browser.")
@click.pass_obj
def console(env: Environment, port: int, no_open: bool) -> None:
    """Serve the local web console for projects, runs and an embedded terminal."""
    from jail.console.server import serve

    serve(env, port=port, open_browser=not no_open)


COMMANDS: tuple[click.Command, ...] = (console,)
