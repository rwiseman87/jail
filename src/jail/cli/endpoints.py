"""`jail endpoint`: the model servers every project's agents can use."""

from __future__ import annotations

from typing import Any

import click
from pydantic import ValidationError

from jail.agents import specs
from jail.cli import common
from jail.config import (
    ACCOUNT_ENDPOINT,
    AGENTS,
    Agent,
    ConfigError,
    Endpoint,
    format_validation_error,
    read_document,
    remove_endpoint,
    set_agent_endpoint,
    set_endpoint,
    write_document,
)
from jail.paths import Environment


@click.group(name="endpoint")
def endpoint_group() -> None:
    """Manage endpoints: model servers for every project and both agents.

    pi gets an endpoint as a provider (<url>/v1), Claude Code as its API endpoint
    (<url>). Each project picks the endpoint each agent uses by default (`jail
    endpoint use`); `--endpoint NAME` on `jail pi`, `jail claude` or `jail run`
    overrides it for one run. "account" means the agent's own sign-in.
    """


@endpoint_group.command(name="list")
@common.project_option
@click.pass_obj
def endpoint_list(env: Environment, project_name: str | None) -> None:
    """List endpoints, and which agents of the project use each by default."""
    config = common.load(env)
    name, project = common.resolve_project(env, config, project_name)

    def users(endpoint_name: str) -> str:
        agents = [s.name for s in specs() if project.endpoint_for(s.name) == endpoint_name]
        return f"  (default for {', '.join(agents)} in {name})" if agents else ""

    click.echo(f"{ACCOUNT_ENDPOINT}  each agent's own sign-in{users(ACCOUNT_ENDPOINT)}")
    for endpoint_name, endpoint in config.endpoints.items():
        key = endpoint.key or "no key"
        model = endpoint.model or "loaded model"
        agents = ", ".join(endpoint.agents)
        line = f"{endpoint_name}  {endpoint.url}  {key}  {model}  [{agents}]"
        click.echo(line + users(endpoint_name))


@endpoint_group.command(name="add")
@click.argument("endpoint_name", metavar="NAME")
@click.option(
    "--url", required=True, help="Server URL without /v1, e.g. http://host.docker.internal:8888."
)
@click.option(
    "--key",
    "key_var",
    metavar="VAR",
    help="The host variable that holds the key: its name, not the key.",
)
@click.option("--model", help="Model id to use (default: whatever the server has loaded).")
@click.option("--only", type=click.Choice(AGENTS), help="Only for one agent.")
@click.option("--replace", is_flag=True, help="Overwrite an endpoint with the same name.")
@click.pass_obj
def endpoint_add(
    env: Environment,
    endpoint_name: str,
    url: str,
    key_var: str | None,
    model: str | None,
    only: Agent | None,
    replace: bool,
) -> None:
    """Add an endpoint that every project can use.

    Settings only one agent has go in [endpoints.NAME.pi] or
    [endpoints.NAME.claude] in the config (`jail config edit`).
    """
    data: dict[str, Any] = {"url": url, "key": key_var, "model": model}
    if only is not None:
        data["agents"] = [only]
    try:
        endpoint = Endpoint.model_validate({k: v for k, v in data.items() if v is not None})
    except ValidationError as exc:
        raise ConfigError(format_validation_error(exc)) from None
    doc = read_document(env.paths.config_file)
    set_endpoint(doc, endpoint_name, endpoint, replace)
    write_document(env.paths.config_file, doc)
    click.echo(f"added endpoint {endpoint_name} ({', '.join(endpoint.agents)})")
    click.echo(f"  make it a project's default with `jail endpoint use {endpoint_name}`")


@endpoint_group.command(name="use")
@click.argument("endpoint_name", metavar="NAME")
@click.option(
    "--agent",
    type=click.Choice(AGENTS),
    help="Only for this agent (default: every agent the endpoint is for).",
)
@common.project_option
@click.pass_obj
def endpoint_use(
    env: Environment, endpoint_name: str, agent: Agent | None, project_name: str | None
) -> None:
    """Make NAME the project's default endpoint ('account': the agent's own sign-in)."""
    config = common.load(env)
    name, _ = common.resolve_project(env, config, project_name)
    endpoint = config.endpoints.get(endpoint_name)
    agents = [agent] if agent else (endpoint.agents if endpoint else list(AGENTS))
    doc = read_document(env.paths.config_file)
    for each in agents:
        set_agent_endpoint(doc, name, each, endpoint_name)
    write_document(env.paths.config_file, doc)
    click.echo(f"project {name}: default endpoint for {', '.join(agents)} is now {endpoint_name}")


@endpoint_group.command(name="remove")
@click.argument("endpoint_name", metavar="NAME")
@click.pass_obj
def endpoint_remove(env: Environment, endpoint_name: str) -> None:
    """Remove an endpoint. Projects that use it must switch first (`jail endpoint use`)."""
    doc = read_document(env.paths.config_file)
    remove_endpoint(doc, endpoint_name)
    write_document(env.paths.config_file, doc)
    click.echo(f"removed endpoint {endpoint_name}")


COMMANDS: tuple[click.Command, ...] = (endpoint_group,)
