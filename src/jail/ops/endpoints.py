"""Endpoints: the model servers every project can use."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from jail.config import (
    Agent,
    ConfigError,
    Endpoint,
    format_validation_error,
    load_config,
    read_document,
    remove_endpoint,
    set_endpoint,
    write_document,
)
from jail.paths import Environment


def save_endpoint(
    env: Environment,
    name: str,
    url: str,
    key: str | None = None,
    model: str | None = None,
    agents: Sequence[Agent] = (),
    replace: bool = False,
    context_window: int | None = None,
) -> Endpoint:
    """Add an endpoint, or with replace overwrite one of the same name.

    A replaced endpoint keeps its [endpoints.NAME.pi] and [endpoints.NAME.claude]
    settings: neither the CLI nor the console can set them, so dropping them
    would lose what was written with `jail config edit`.

    Args:
        env: The host environment.
        name: The endpoint's name.
        url: The server URL, without /v1.
        key: The name of the host variable that holds the key, never the key.
        model: A model id; without it the agents use whatever the server has loaded.
        agents: The agents that may use it (empty: every agent).
        replace: Overwrite an endpoint of the same name.
        context_window: The context window in tokens the server runs its model with.
    """
    data: dict[str, Any] = {
        "url": url,
        "key": key,
        "model": model,
        "context_window": context_window,
    }
    if agents:
        data["agents"] = list(agents)
    existing = load_config(env.paths.config_file).endpoints.get(name)
    if existing is not None and replace:
        data.update(pi=existing.pi, claude=existing.claude)
    try:
        endpoint = Endpoint.model_validate({k: v for k, v in data.items() if v is not None})
    except ValidationError as exc:
        raise ConfigError(format_validation_error(exc)) from None
    doc = read_document(env.paths.config_file)
    set_endpoint(doc, name, endpoint, replace)
    write_document(env.paths.config_file, doc)
    return endpoint


def delete_endpoint(env: Environment, name: str) -> None:
    """Remove an endpoint. Projects that use it must switch to another first."""
    doc = read_document(env.paths.config_file)
    remove_endpoint(doc, name)
    write_document(env.paths.config_file, doc)
