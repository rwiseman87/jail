from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from jail.agents import REGISTRY
from jail.agents.claude import to_claude
from jail.agents.pi import PI_MCP_SCHEMA, agent_dir, import_pi_mcp, to_pi
from jail.fsutil import UnsafePathError
from jail.mcp import Definition, McpError, UnmanagedMcpError, dump_definition, parse_definition
from jail.paths import Paths

PI, CLAUDE = REGISTRY["pi"], REGISTRY["claude"]

DEFINITION: dict[str, Any] = {
    "mcpServers": {
        "fetch": {
            "type": "stdio",
            "command": "uvx",
            "args": ["mcp-server-fetch"],
            "env": {"TOKEN": "${FETCH_TOKEN}"},
            "timeout": 30,
        },
        "docs": {
            "type": "http",
            "url": "https://example.com/mcp",
            "headers": {"Authorization": "Bearer ${DOCS_TOKEN}"},
            "oauth": {"clientId": "abc", "scopes": "read write"},
            "pi": {"exposure": "direct"},
            "claude": {"alwaysLoad": True},
        },
        "legacy": {"type": "sse", "url": "https://example.com/sse", "agents": ["claude"]},
        "off": {"type": "stdio", "command": "uvx", "enabled": False},
    }
}


def _definition(data: dict[str, Any] = DEFINITION) -> Definition:
    return parse_definition(json.dumps(data), "test")


def test_one_definition_converts_for_each_agent() -> None:
    definition = _definition()
    fetch: dict[str, Any] = {
        "type": "stdio",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
        "env": {"TOKEN": "${FETCH_TOKEN}"},
    }
    docs = {
        "type": "http",
        "url": "https://example.com/mcp",
        "headers": {"Authorization": "Bearer ${DOCS_TOKEN}"},
    }
    assert to_pi(definition) == {
        "$schema": PI_MCP_SCHEMA,
        "mcpServers": {
            "fetch": {**fetch, "timeout": 30},  # seconds
            "docs": {
                **docs,
                "oauth": {"clientId": "abc", "scope": "read write"},
                "exposure": "direct",
            },
        },
    }
    assert to_claude(definition) == {
        "mcpServers": {
            "fetch": {**fetch, "timeout": 30000},  # milliseconds
            "docs": {
                **docs,
                "oauth": {"clientId": "abc", "scopes": "read write"},
                "alwaysLoad": True,
            },
            "legacy": {"type": "sse", "url": "https://example.com/sse"},
        }
    }
    assert parse_definition(dump_definition(definition), "again") == definition


@pytest.mark.parametrize(
    ("server", "message"),
    [
        ({"type": "stdio"}, "needs command"),
        ({"type": "stdio", "command": "c", "url": "https://x"}, "not url"),
        ({"type": "stdio", "command": "c", "args": ["${A}"]}, "only in env and headers"),
        ({"type": "stdio", "command": "c", "env": {"A": "$B"}}, "for variables"),
        ({"type": "sse", "url": "https://x"}, "pi does not support sse"),
    ],
)
def test_invalid_servers(server: dict[str, Any], message: str) -> None:
    with pytest.raises(McpError, match=message):
        _definition({"mcpServers": {"s": server}})


def test_import_pi_mcp() -> None:
    pi_file = {
        "autoEnableCodemode": False,
        "mcpServers": {
            "docs": {
                "url": "https://x/mcp",
                "headers": {"A": "Bearer $TOKEN"},
                "exposure": "direct",
            },
            "gh": {"type": "streamable-http", "url": "https://gh/mcp", "auth": {"provider": "gh"}},
            "cmd": {"command": "uvx", "env": {"K": "!pass show k"}},
            "a.b": {"url": "https://x/mcp"},
        },
    }
    definition, problems = import_pi_mcp(json.dumps(pi_file), "pi.json")
    # A !command cannot be expressed; a dotted name is not a server name.
    assert [p.split(":")[0] for p in problems] == ["cmd", "a.b"]
    assert json.loads(dump_definition(definition)) == {
        "mcpServers": {
            "docs": {
                "type": "http",
                "url": "https://x/mcp",
                "headers": {"A": "Bearer ${TOKEN}"},
                "pi": {"exposure": "direct"},
            },
            "gh": {
                "type": "http",
                "url": "https://gh/mcp",
                "agents": ["pi"],  # pi-provider sign-in has no Claude Code equivalent
                "pi": {"auth": {"provider": "gh"}},
            },
        },
        "pi": {"autoEnableCodemode": False},
    }


def test_generated_pi_file_is_never_overwritten_after_outside_edits(tmp_path: Path) -> None:
    paths = Paths(home=tmp_path)
    target = agent_dir(paths, "p") / "mcp.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"mcpServers": {}}')
    with pytest.raises(UnmanagedMcpError, match="jail mcp import"):
        PI.write_mcp(paths, "p", None)

    target.unlink()
    definition = _definition()
    PI.write_mcp(paths, "p", definition)
    assert json.loads(target.read_text()) == to_pi(definition)
    PI.write_mcp(paths, "p", definition.without_server("fetch"))  # its own output: fine
    target.write_text('{"mcpServers": {"added-by-pi": {"command": "x"}}}')
    with pytest.raises(McpError, match="changed outside jail"):
        PI.write_mcp(paths, "p", definition)
    assert "added-by-pi" in target.read_text()


def test_mcp_files_are_never_written_through_a_link_out_of_the_home(tmp_path: Path) -> None:
    paths = Paths(home=tmp_path / "jail")
    outside = tmp_path / "other-project"
    outside.mkdir()
    # What an agent can do in its sandbox: point its dirs at host paths.
    (paths.project_home("p") / ".pi").mkdir(parents=True)
    (paths.project_home("p") / ".pi/agent").symlink_to(outside)
    (paths.project_home("p") / ".jail").symlink_to(outside)
    for spec in (PI, CLAUDE):
        with pytest.raises(UnsafePathError, match="remove the symlink"):
            spec.write_mcp(paths, "p", _definition())
    assert not any(outside.iterdir())
