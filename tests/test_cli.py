from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import tomlkit
from helpers import SECRET, CliRunnerFn, after_image, last_argv, ok

from jail.config import load_config
from jail.docker import uv_volume_name
from jail.locks import project_lock

EXTENSION = "/opt/jail/pi-discover-models.ts"
PI_CONTEXT = ["--append-system-prompt", "/home/jail/.jail/context.md"]
CLAUDE_CONTEXT = ["--append-system-prompt-file", "/home/jail/.jail/context.md"]


def _forwarded(argv: list[str]) -> set[str]:
    return {argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--env"}


def _edit_config(jail_home: Path, change: Callable[[Any], None]) -> None:
    path = jail_home / "config.toml"
    doc = tomlkit.parse(path.read_text())
    change(doc)
    path.write_text(tomlkit.dumps(doc))


def test_init_writes_the_config_and_the_skills_link(run_cli: CliRunnerFn, jail_home: Path) -> None:
    ok(run_cli("init"))
    home = jail_home / "projects/default/home"
    assert home.stat().st_mode & 0o777 == 0o700
    assert (home / ".claude/skills").readlink() == Path("../.agents/skills")
    assert "already exists" in run_cli("init").output


def test_run_mounts_only_what_it_should(
    run_cli: CliRunnerFn, host_home: Path, jail_home: Path
) -> None:
    repo = host_home / "code" / "repo-a"
    ok(run_cli("init"))
    output = ok(run_cli("run", "--dry-run"))
    argv = last_argv(output)
    assert f"type=bind,src={repo},dst={repo}" in argv
    skills = f"type=bind,src={jail_home}/skills,dst=/home/jail/.agents/skills,readonly"
    assert skills in argv, "one skills dir for every project, read-only"
    assert "UNSLOTH_API_KEY" in argv and SECRET not in output, "keys pass by name only"
    assert ".git" not in output, "jail never mounts, overlays or names .git"
    bundle = jail_home / "projects/default/context.md"
    context = f"type=bind,src={bundle},dst=/home/jail/.jail/context.md,readonly"
    assert context in argv, "the brief and notes bundle, read-only"
    assert after_image(argv) == ["pi", "--extension", EXTENSION, *PI_CONTEXT]

    ok(run_cli("mount", "add", "~/code", "--ro"))
    argv = last_argv(ok(run_cli("pi", "--dry-run", "--", "-p", "hi")))
    code = host_home / "code"
    assert f"type=bind,src={code},dst={code},readonly" in argv, "a covering mount wins"
    assert after_image(argv)[-2:] == ["-p", "hi"]

    assert "sensitive path" in run_cli("mount", "add", "~").output
    assert "cannot mount the start directory" in run_cli("run", "--dry-run", cwd=host_home).output
    missing = run_cli("run", "--dry-run", extra_env={"UNSLOTH_API_KEY": None})
    assert missing.exit_code == 1 and "UNSLOTH_API_KEY" in missing.output


def test_agents_get_their_own_keys_and_endpoints(run_cli: CliRunnerFn, jail_home: Path) -> None:
    ok(run_cli("init"))

    def change(doc: Any) -> None:
        doc["projects"]["default"]["pi"]["pass_env"] = ["ANTHROPIC_API_KEY"]
        doc["projects"]["default"]["claude"]["pass_env"] = ["CLAUDE_CODE_OAUTH_TOKEN"]

    _edit_config(jail_home, change)
    keys: dict[str, str | None] = {"ANTHROPIC_API_KEY": "a", "CLAUDE_CODE_OAUTH_TOKEN": "c"}
    pi = _forwarded(last_argv(ok(run_cli("pi", "--dry-run", extra_env=keys))))
    claude = _forwarded(last_argv(ok(run_cli("claude", "--dry-run", extra_env=keys))))
    assert "ANTHROPIC_API_KEY" in pi and "CLAUDE_CODE_OAUTH_TOKEN" not in pi
    assert "CLAUDE_CODE_OAUTH_TOKEN" in claude and "ANTHROPIC_API_KEY" not in claude

    assert "UNSLOTH_API_KEY" in pi and "UNSLOTH_API_KEY" not in claude, "only pi uses custom"
    argv = last_argv(ok(run_cli("claude", "--dry-run", "--endpoint", "custom", extra_env=keys)))
    settings = "/home/jail/.jail/claude-endpoint.json"
    assert after_image(argv) == ["jail-claude", *CLAUDE_CONTEXT, "--settings", settings]
    assert "UNSLOTH_API_KEY" in _forwarded(argv), "the endpoint's key, by name"
    assert "no endpoint 'lab'" in run_cli("claude", "--dry-run", "--endpoint", "lab").output

    _edit_config(jail_home, lambda d: d.update(default_agent="claude"))
    assert after_image(last_argv(ok(run_cli("run", "--dry-run", extra_env=keys)))) == [
        "jail-claude",
        *CLAUDE_CONTEXT,
    ]


def test_endpoint_commands(run_cli: CliRunnerFn, jail_home: Path) -> None:
    ok(run_cli("init"))
    add = ("endpoint", "add", "lab", "--key", "LAB_KEY", "--only", "claude", "--url")
    assert "leave out /v1" in run_cli(*add, "http://lab:1/v1").output
    ok(run_cli(*add, "http://lab:1"))
    ok(run_cli("endpoint", "use", "lab"))  # the agents it is for: Claude Code
    default = load_config(jail_home / "config.toml").project("default")
    assert (default.endpoint_for("pi"), default.endpoint_for("claude")) == ("custom", "lab")
    listing = ok(run_cli("endpoint", "list"))
    assert (
        "lab  http://lab:1  LAB_KEY  loaded model  default window  [claude]  (default for claude"
        in listing
    )
    assert "is not for pi" in run_cli("endpoint", "use", "lab", "--agent", "pi").output
    # --replace keeps the settings only one agent has (written with `jail config edit`).
    path = jail_home / "config.toml"
    doc = tomlkit.parse(path.read_text())
    doc["endpoints"]["lab"]["claude"] = {"env": {"API_TIMEOUT_MS": "600000"}}
    path.write_text(tomlkit.dumps(doc))
    assert run_cli(*add, "http://lab:2", "--replace", "--context-window", "0").exit_code == 2
    ok(run_cli(*add, "http://lab:2", "--replace", "--context-window", "65536"))
    lab = load_config(path).endpoints["lab"]
    assert lab.url == "http://lab:2" and lab.claude == {"env": {"API_TIMEOUT_MS": "600000"}}
    assert lab.context_window == 65536
    assert "loaded model  65536 tokens  [claude]" in ok(run_cli("endpoint", "list"))
    assert run_cli("endpoint", "remove", "lab").exit_code == 1, "still in use"
    ok(run_cli("endpoint", "use", "account", "--agent", "claude"))
    ok(run_cli("endpoint", "remove", "lab"))


def test_mcp_add_replace_keeps_agent_only_settings(run_cli: CliRunnerFn, jail_home: Path) -> None:
    definition = jail_home / "mcp.json"
    ok(run_cli("init"))
    ok(run_cli("mcp", "add", "docs", "--url", "https://x/mcp"))
    data = json.loads(definition.read_text())
    data["mcpServers"]["docs"]["claude"] = {"alwaysLoad": True}
    data["mcpServers"]["docs"]["oauth"] = {"clientId": "jail"}
    definition.write_text(json.dumps(data))
    ok(run_cli("mcp", "add", "docs", "--url", "https://y/mcp", "--replace"))
    docs = json.loads(definition.read_text())["mcpServers"]["docs"]
    assert docs["url"] == "https://y/mcp"
    assert docs["claude"] == {"alwaysLoad": True} and docs["oauth"] == {"clientId": "jail"}
    # A command server in its place drops the OAuth settings, which only url servers take.
    ok(run_cli("mcp", "add", "docs", "--replace", "--", "uvx", "docs-mcp"))
    docs = json.loads(definition.read_text())["mcpServers"]["docs"]
    assert "oauth" not in docs and docs["claude"] == {"alwaysLoad": True}


def test_mcp_add_and_remove(run_cli: CliRunnerFn, jail_home: Path) -> None:
    definition = jail_home / "mcp.json"  # shared by every project
    ok(run_cli("init"))
    ok(run_cli("mcp", "add", "fetch", "--timeout", "30", "--", "uvx", "mcp-server-fetch"))
    header = "Authorization: Bearer ${DOCS_TOKEN}"
    output = ok(run_cli("mcp", "add", "docs", "--url", "https://x/mcp", "--header", header))
    assert "forwarded at launch when set: DOCS_TOKEN" in output
    assert json.loads(definition.read_text())["mcpServers"] == {
        "fetch": {"type": "stdio", "command": "uvx", "args": ["mcp-server-fetch"], "timeout": 30},
        "docs": {"type": "http", "url": "https://x/mcp", "headers": {"Authorization": header[15:]}},
    }
    config = tomlkit.parse((jail_home / "config.toml").read_text())
    assert config["projects"]["default"]["pass_env"] == [], "config untouched"

    before = definition.read_text()
    for args in (
        ["fetch", "--", "uvx", "again"],  # duplicate name
        ["bad", "--env", "TOKEN=$TOKEN", "--", "uvx"],  # not ${NAME}
        ["old", "--url", "https://x/sse", "--transport", "sse"],  # pi has no sse
        ["docs.v2", "--url", "https://x/mcp"],  # not a server name
    ):
        assert run_cli("mcp", "add", *args).exit_code == 1, args
    assert definition.read_text() == before
    ok(run_cli("mcp", "remove", "fetch"))
    assert list(json.loads(definition.read_text())["mcpServers"]) == ["docs"]


def test_shared_mcp_servers_reach_every_project(
    run_cli: CliRunnerFn, jail_home: Path, launched: list[list[str]]
) -> None:
    ok(run_cli("init"))
    ok(run_cli("project", "create", "work"))
    header = "Authorization: Bearer ${DOCS_TOKEN}"
    ok(run_cli("mcp", "add", "docs", "--url", "https://x/mcp", "--header", header))
    ok(run_cli("mcp", "add", "fetch", "-P", "work", "--", "uvx", "mcp-server-fetch"))
    ok(run_cli("claude", "-P", "work", extra_env={"DOCS_TOKEN": "d"}))
    work_file = jail_home / "projects/work/home/.jail/claude-mcp.json"
    assert set(json.loads(work_file.read_text())["mcpServers"]) == {"docs", "fetch"}
    assert "DOCS_TOKEN" in launched[0], "a server's key is forwarded by name"
    # Without its key, the shared server is left out; the launch still happens.
    output = ok(run_cli("claude", "-P", "default"))
    assert "leaving out MCP server docs: DOCS_TOKEN not set" in output
    assert not any(arg.startswith("--mcp-config") for arg in launched[1])


def test_launch_writes_each_agents_mcp_file_and_guards_pis(
    run_cli: CliRunnerFn, jail_home: Path, launched: list[list[str]]
) -> None:
    home = jail_home / "projects/default/home"
    ok(run_cli("init"))
    ok(run_cli("mcp", "add", "fetch", "--timeout", "5", "--", "uvx", "a"))
    ok(run_cli("shell"))
    pi = json.loads((home / ".pi/agent/mcp.json").read_text())["mcpServers"]["fetch"]
    claude = json.loads((home / ".jail/claude-mcp.json").read_text())["mcpServers"]["fetch"]
    assert (pi["timeout"], claude["timeout"]) == (5, 5000)
    assert launched[0][-1] == "bash"

    pi_file = home / ".pi/agent/mcp.json"
    pi_file.write_text(pi_file.read_text().replace('"a"', '"edited"'))
    result = run_cli("pi")
    assert result.exit_code == 1 and "changed outside jail" in result.output
    assert '"edited"' in pi_file.read_text() and len(launched) == 1


def test_unmanaged_pi_mcp_json_is_imported(
    run_cli: CliRunnerFn, jail_home: Path, launched: list[list[str]]
) -> None:
    ok(run_cli("init"))
    ok(run_cli("mcp", "add", "own", "-P", "default", "--", "uvx", "own"))
    pi_file = jail_home / "projects/default/home/.pi/agent/mcp.json"
    pi_file.parent.mkdir(parents=True)
    pi_file.write_text(json.dumps({"mcpServers": {"docs": {"url": "https://x/mcp"}}}))
    result = run_cli("pi")
    assert result.exit_code == 1 and "jail mcp import" in result.output and not launched
    assert "imported 1 MCP server(s)" in ok(run_cli("mcp", "import", "-P", "default"))
    # Added to the project's own servers, not in place of them.
    own = json.loads((jail_home / "projects/default/mcp.json").read_text())
    assert set(own["mcpServers"]) == {"own", "docs"}
    ok(run_cli("pi"))
    assert len(launched) == 1


def test_mcp_import_refuses_a_link_out_of_the_home(
    run_cli: CliRunnerFn, jail_home: Path, host_home: Path
) -> None:
    ok(run_cli("init"))
    host_file = host_home / "notes" / "mcp.json"
    host_file.write_text(json.dumps({"mcpServers": {"x": {"url": "https://x/mcp"}}}))
    pi_file = jail_home / "projects/default/home/.pi/agent/mcp.json"
    pi_file.parent.mkdir(parents=True)
    pi_file.symlink_to(host_file)  # what the sandbox can do to its own file
    result = run_cli("mcp", "import", "-P", "default")
    assert result.exit_code == 1 and "remove the symlink" in result.output
    assert not (jail_home / "projects/default/mcp.json").exists()


def test_doctor_without_docker(
    run_cli: CliRunnerFn, jail_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("jail.cli.doctor.docker_available", lambda: False)
    ok(run_cli("init"))
    ok(run_cli("mcp", "add", "docs", "--url", "https://x/mcp", "--header", "K: ${DOCS}"))
    keys = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"]
    _edit_config(
        jail_home,
        lambda d: d["projects"]["default"].update(
            pass_env=["UNSLOTH_API_KEY"], claude={"pass_env": keys}
        ),
    )
    result = run_cli("doctor", extra_env=dict.fromkeys(keys, "a"))
    out = result.output
    assert result.exit_code == 1
    assert "[WARN] mcp docs: DOCS not set; launches leave it out" in out
    # The default `account` endpoint signs in with ANTHROPIC_API_KEY: not an override.
    assert "[OK  ] claude: Claude Code account (key from ANTHROPIC_API_KEY)" in out
    assert "ANTHROPIC_API_KEY is forwarded" not in out
    assert "[WARN] claude: ANTHROPIC_AUTH_TOKEN is forwarded to Claude Code" in out
    url = "http://host.docker.internal:8888/v1/models"
    assert f"[WARN] endpoint custom (pi): models at {url} not checked" in out


def test_doctor_survives_a_hung_probe(
    run_cli: CliRunnerFn, monkeypatch: pytest.MonkeyPatch
) -> None:
    killed: list[str] = []

    def hang(argv: list[str], env: object, timeout: float) -> None:
        raise subprocess.TimeoutExpired(argv, timeout)

    def kill(name: str) -> bool:
        killed.append(name)
        return True

    monkeypatch.setattr("jail.cli.doctor.docker_available", lambda: True)
    monkeypatch.setattr("jail.cli.doctor._check_image", lambda env, config: ([], True))
    monkeypatch.setattr("jail.cli.doctor.run_captured", hang)
    monkeypatch.setattr("jail.cli.doctor.kill_container", kill)
    ok(run_cli("init"))
    result = run_cli("doctor")
    assert isinstance(result.exception, SystemExit), "a check list, not a traceback"
    assert "[FAIL] endpoint custom (pi): cannot list models" in result.output
    assert killed and all(name.startswith("jail-default-") for name in killed)


def test_projects(run_cli: CliRunnerFn, jail_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    removed: list[str] = []

    def remove_volume(name: str) -> bool:
        removed.append(name)
        return True

    monkeypatch.setattr("jail.ops.projects.remove_volume", remove_volume)
    ok(run_cli("init"))
    ok(run_cli("project", "create", "work"))
    assert "  work" in ok(run_cli("project", "list"))
    # Go's module cache in the sandbox is read-only; --purge-state still deletes it.
    module = jail_home / "projects/work/home/go/pkg/mod/x"
    module.mkdir(parents=True)
    (module / "go.mod").write_text("module x\n")
    module.chmod(0o555)
    module.parent.chmod(0o555)
    assert run_cli("project", "delete", "default").exit_code == 1
    # A running sandbox has the project home mounted: never delete it under one.
    with project_lock(jail_home / "projects/work", "work"):
        refused = run_cli("project", "delete", "work", "--purge-state", "--yes")
    assert refused.exit_code == 1 and "in use" in refused.output
    assert "  work" in ok(run_cli("project", "list"))
    assert run_cli("project", "delete", "missing", "--purge-state", "--yes").exit_code == 1
    assert not (jail_home / "projects/missing").exists()
    ok(run_cli("project", "delete", "work", "--purge-state", "--yes"))
    assert not (jail_home / "projects/work").exists()
    assert removed == [uv_volume_name(jail_home, "work")]
    assert run_cli("project", "create", "Bad_Name").exit_code == 1


def test_project_settings_commands(run_cli: CliRunnerFn, jail_home: Path) -> None:
    ok(run_cli("init"))
    path = jail_home / "config.toml"
    ok(run_cli("project", "create", "work"))
    assert "default_project = work" in ok(run_cli("config", "default", "--project", "work"))
    assert "default_agent = claude" in ok(run_cli("config", "default", "--agent", "claude"))
    assert run_cli("config", "default", "--project", "missing").exit_code == 1

    ok(run_cli("project", "pass-env", "GH_TOKEN", "EXTRA"))
    ok(run_cli("project", "pass-env", "--agent", "claude", "CLAUDE_CODE_OAUTH_TOKEN"))
    work = load_config(path).project("work")
    assert work.pass_env == ["GH_TOKEN", "EXTRA"]
    assert work.agent_pass_env("claude") == ["CLAUDE_CODE_OAUTH_TOKEN"]
    assert "GH_TOKEN, EXTRA" in ok(run_cli("project", "pass-env"))
    ok(run_cli("project", "pass-env", "--clear"))
    assert load_config(path).project("work").pass_env == []
    assert "reserved" in run_cli("project", "pass-env", "JAIL_X").output

    ok(run_cli("project", "env", "set", "GIT_AUTHOR_NAME", "jail"))
    assert load_config(path).project("work").env == {"GIT_AUTHOR_NAME": "jail"}
    assert ok(run_cli("project", "env", "list")).strip() == "GIT_AUTHOR_NAME"
    ok(run_cli("project", "env", "remove", "GIT_AUTHOR_NAME"))
    assert load_config(path).project("work").env == {}
    assert run_cli("project", "env", "remove", "GIT_AUTHOR_NAME").exit_code == 1

    assert "memory=16g  cpus=4  pids=512" in ok(run_cli("project", "resources", "--memory", "16g"))
    assert run_cli("project", "resources", "--pids", "1").exit_code == 1
    assert load_config(path).project("work").resources.memory == "16g"


def test_mcp_disable_enable_and_oauth(run_cli: CliRunnerFn, jail_home: Path) -> None:
    definition = jail_home / "mcp.json"
    ok(run_cli("init"))
    ok(
        run_cli(
            "mcp", "add", "docs", "--url", "https://x/mcp", "--disabled",
            "--oauth-client-id", "jail", "--oauth-scopes", "read write",
        )
    )  # fmt: skip
    docs = json.loads(definition.read_text())["mcpServers"]["docs"]
    assert docs["enabled"] is False
    assert docs["oauth"] == {"clientId": "jail", "scopes": "read write"}
    ok(run_cli("mcp", "enable", "docs"))
    assert "enabled" not in json.loads(definition.read_text())["mcpServers"]["docs"]
    ok(run_cli("mcp", "disable", "docs"))
    assert json.loads(definition.read_text())["mcpServers"]["docs"]["enabled"] is False
    assert run_cli("mcp", "disable", "missing").exit_code == 1
    oauth_on_command = run_cli("mcp", "add", "x", "--oauth-client-id", "a", "--", "uvx", "x")
    assert oauth_on_command.exit_code == 1 and "for --url servers" in oauth_on_command.output
