from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import tomlkit

from jail.config import (
    ClaudeSettings,
    ConfigError,
    Mount,
    PiSettings,
    add_mount,
    add_project,
    load_config,
    set_agent_settings,
    validate_document,
    write_document,
)

TEMPLATE = (files("jail") / "config.template.toml").read_text(encoding="utf-8")
TEMPLATE_COMMENT = "# Model servers, for every project and both agents"


def test_template_and_per_agent_pass_env() -> None:
    config = validate_document(tomlkit.parse(TEMPLATE))
    assert (config.default_project, config.default_agent) == ("default", "pi")
    project = config.project("default").model_copy(
        update={"pi": PiSettings(pass_env=["PI_KEY"]), "claude": ClaudeSettings(pass_env=["C"])}
    )
    assert project.pass_env_for("pi") == ["PI_KEY"]
    assert project.pass_env_for(None) == ["PI_KEY", "C"]
    # The starter endpoint: pi starts on it, Claude Code uses its own sign-in.
    assert config.endpoints["custom"].key == "UNSLOTH_API_KEY"
    default = config.project("default")
    assert (default.endpoint_for("pi"), default.endpoint_for("claude")) == ("custom", "account")
    with pytest.raises(ConfigError, match="known: default"):
        config.project("work")


@pytest.mark.parametrize(
    ("project", "message"),
    [
        ({"pass_env": ["HOME"]}, "reserved"),
        ({"claude": {"pass_env": ["JAIL_X"]}}, "reserved"),
        ({"mounts": [{"path": "/x", "mode": "rwx"}]}, "mode"),
        ({"claude": {"endpoint": "../x"}}, "endpoint"),
        ({"pi": {"endpoint": "lab"}}, "no endpoint 'lab'"),
    ],
)
def test_invalid_configs(project: dict[str, Any], message: str) -> None:
    doc = tomlkit.parse(tomlkit.dumps({"version": 2, "projects": {"default": project}}))
    with pytest.raises(ConfigError, match=message):
        validate_document(doc)


def test_edits_keep_comments_and_refuse_invalid_results(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(TEMPLATE)
    doc = tomlkit.parse(path.read_text())
    add_mount(doc, "default", Mount(path="/x/y", mode="ro"))
    add_project(doc, "work")
    set_agent_settings(doc, "work", "claude", ClaudeSettings(endpoint="custom", pass_env=["B"]))
    set_agent_settings(doc, "work", "pi", PiSettings())  # all defaults: no table written
    write_document(path, doc)
    config = load_config(path)
    assert config.project("default").mounts == [Mount(path="/x/y", mode="ro")]
    assert config.project("work").claude == ClaudeSettings(endpoint="custom", pass_env=["B"])
    assert TEMPLATE_COMMENT in path.read_text()
    assert "[projects.work.pi]" not in path.read_text()

    before = path.read_text()
    doc["default_project"] = "missing"
    with pytest.raises(ConfigError, match="default_project 'missing'"):
        write_document(path, doc)
    assert path.read_text() == before
