"""The agent registry and each agent's own files: discovery, endpoints, sessions."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from jail.agents import REGISTRY, image_file_names, specs
from jail.agents.base import AgentSpec, DoctorContext, LaunchContext, served_models
from jail.agents.claude import MANAGED_SETTINGS, MODEL_VARS, settings_file, to_claude_settings
from jail.agents.pi import agent_dir, endpoints_file, read_providers, to_pi_endpoints
from jail.catalog import skills_in, unshared_skills
from jail.cli import cli
from jail.config import ACCOUNT_ENDPOINT, AGENTS, AgentSettings, Endpoint, Project
from jail.docker import read_image_files
from jail.mcp import MCP_TRANSPORTS, Definition, Server
from jail.mounts import SENSITIVE_HOME_PATHS
from jail.paths import Environment, Paths

PI, CLAUDE = REGISTRY["pi"], REGISTRY["claude"]


def _env(tmp_path: Path) -> Environment:
    return Environment(
        paths=Paths(home=tmp_path),
        project_override=None,
        host_home=tmp_path,
        cwd=tmp_path,
        uid=501,
        gid=20,
        host_env={"UNSLOTH_API_KEY": "k"},
    )


@pytest.mark.parametrize("spec", [pytest.param(s, id=s.name) for s in specs()])
def test_agent_is_registered_everywhere(spec: AgentSpec, tmp_path: Path) -> None:
    """Adding an agent: this names any static registration point that was missed."""
    assert list(REGISTRY) == list(AGENTS)
    field = Project.model_fields.get(spec.name)
    assert field is not None and isinstance(field.annotation, type)
    assert issubclass(field.annotation, AgentSettings), "add a settings field to config.Project"
    assert spec.name in MCP_TRANSPORTS, "add the agent to mcp.MCP_TRANSPORTS"
    assert spec.name in Server.model_fields, "add a passthrough field to mcp.Server"
    assert set(spec.host_config_paths) <= set(SENSITIVE_HOME_PATHS), "denylist its host config"
    assert spec.name in cli.commands
    files = read_image_files(image_file_names())
    assert spec.read_version(files), "its lock file must pin a version"
    binary = spec.command(LaunchContext(_env(tmp_path), "p", Project(), None), [])[0]
    assert f"/usr/local/bin/{binary}" in files["Dockerfile"].decode(), "install it on the PATH"


def test_served_models_are_the_loaded_ones() -> None:
    def ids(data: object) -> list[str]:
        return served_models({"data": data})

    # Unsloth Studio flags the models in memory: only those count.
    assert ids([{"id": "a", "loaded": False}, {"id": "b", "loaded": True}]) == ["b"]
    # Servers that flag nothing: everything they list.
    assert ids([{"id": "a"}, {"id": "b"}, {"id": 3}, "junk"]) == ["a", "b"]
    assert served_models(None) == []


def test_one_endpoint_converts_for_each_agent(tmp_path: Path) -> None:
    paths = Paths(home=tmp_path)
    endpoint = Endpoint(
        url="http://host.docker.internal:8888/",
        key="UNSLOTH_API_KEY",
        pi={"compat": {"thinkingFormat": "qwen-chat-template"}},
        claude={"env": {"EXTRA": "1"}},
    )
    PI.write_endpoints(paths, "p", {"custom": endpoint}, "custom")
    CLAUDE.write_endpoints(paths, "p", {"custom": endpoint}, "custom")
    assert json.loads(endpoints_file(paths, "p").read_text()) == {
        "preferred": "custom",
        "providers": {
            "custom": {
                "baseUrl": "http://host.docker.internal:8888/v1",
                "api": "openai-completions",
                "apiKey": "$UNSLOTH_API_KEY",
                "compat": {"thinkingFormat": "qwen-chat-template"},
            }
        },
    }
    assert json.loads(settings_file(paths, "p").read_text()) == {
        "env": {
            "ANTHROPIC_BASE_URL": "http://host.docker.internal:8888",
            "ANTHROPIC_API_KEY": "",
            "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
            "EXTRA": "1",
        },
        "apiKeyHelper": "printenv UNSLOTH_API_KEY",
    }
    # A pinned model is every model Claude Code uses; the account sign-in needs no file.
    pinned = endpoint.model_copy(update={"model": "m"})
    assert set(to_claude_settings(pinned)["env"][var] for var in MODEL_VARS) == {"m"}
    CLAUDE.write_endpoints(paths, "p", {"custom": endpoint}, ACCOUNT_ENDPOINT)
    assert not settings_file(paths, "p").exists()


def test_context_window_reaches_both_agents() -> None:
    endpoint = Endpoint(url="http://lab:1", context_window=65536)
    assert to_pi_endpoints({"lab": endpoint}, "lab")["providers"]["lab"]["contextWindow"] == 65536
    assert to_claude_settings(endpoint)["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "65536"
    # The settings only one agent has still win.
    tuned = endpoint.model_copy(
        update={
            "pi": {"contextWindow": 32768},
            "claude": {"env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "32768"}},
        }
    )
    assert to_pi_endpoints({"lab": tuned}, "lab")["providers"]["lab"]["contextWindow"] == 32768
    assert to_claude_settings(tuned)["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "32768"


def test_jail_claude_sets_the_same_model_vars() -> None:
    script = read_image_files(["jail-claude"])["jail-claude"].decode()
    block = re.search(r"readonly MODEL_VARS=\(\n(.*?)\n\)", script, re.DOTALL)
    assert block is not None
    assert tuple(block.group(1).split()) == MODEL_VARS


def test_claude_code_managed_settings_are_in_the_image() -> None:
    # Claude Code refuses to start on a managed settings file that isn't valid JSON.
    raw = read_image_files([MANAGED_SETTINGS])[MANAGED_SETTINGS]
    assert json.loads(raw) == {
        "env": {
            "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
        }
    }
    # Listed, so changing it marks the image stale until `jail build`.
    assert MANAGED_SETTINGS in CLAUDE.image_files


def test_doctor_only_warns_when_it_cannot_send_the_key(tmp_path: Path) -> None:
    env = _env(tmp_path)
    models = agent_dir(env.paths, "p") / "models.json"
    models.parent.mkdir(parents=True)
    base = "http://host.docker.internal:8888/v1"
    provider = {"baseUrl": base, "api": "openai-completions", "apiKey": "literal-key"}
    models.write_text(json.dumps({"providers": {"own": provider}}))
    ctx = DoctorContext(env, "p", Project(), [], None, lambda url, key_var: None)
    checks = PI.doctor(ctx)
    assert any(s == "WARN" and "doctor can't send this key" in m for s, m in checks), checks


def test_pinned_models_turn_discovery_off(tmp_path: Path) -> None:
    models = tmp_path / "models.json"
    base = "http://host.docker.internal:8888/v1"
    models.write_text(
        json.dumps(
            {"providers": {"x": {"baseUrl": base, "api": "openai-completions", "models": []}}}
        )
    )
    assert not read_providers(models)[0].discovers


def test_claude_command_layers_the_endpoint_and_mcp_config(tmp_path: Path) -> None:
    env = _env(tmp_path)
    definition = Definition.model_validate(
        {"mcpServers": {"fetch": {"type": "stdio", "command": "uvx"}}}
    )
    context = LaunchContext(env, "p", Project(), definition, "custom")
    # --mcp-config is one argument, so Claude Code can't take the prompt as a config file.
    assert CLAUDE.command(context, ["explain this repo"]) == (
        "jail-claude",
        "--append-system-prompt-file", "/home/jail/.jail/context.md",
        "--settings", "/home/jail/.jail/claude-endpoint.json",
        "--mcp-config=/home/jail/.jail/claude-mcp.json",
        "explain this repo",
    )  # fmt: skip
    assert CLAUDE.command(LaunchContext(env, "p", Project(), None), []) == (
        "jail-claude",
        "--append-system-prompt-file",
        "/home/jail/.jail/context.md",
    )


def test_sessions_are_found_per_agent(tmp_path: Path) -> None:
    paths = Paths(home=tmp_path)
    repo = Path("/Users/me/my.repo")
    pi_sessions = agent_dir(paths, "p") / "sessions" / "--Users-me-my-repo--"
    pi_sessions.mkdir(parents=True)
    (pi_sessions / "s.jsonl").write_text(json.dumps({"type": "session", "cwd": str(repo)}) + "\n")
    claude_sessions = paths.project_home("p") / ".claude/projects/-Users-me-my-repo"
    assert PI.has_sessions(paths, "p", repo) and not CLAUDE.has_sessions(paths, "p", repo)
    claude_sessions.mkdir(parents=True)
    (claude_sessions / "s.jsonl").write_text(json.dumps({"cwd": str(repo)}) + "\n")
    assert CLAUDE.has_sessions(paths, "p", repo)
    assert not PI.has_sessions(paths, "p", Path("/Users/me/other"))


def test_a_transcript_that_is_not_utf8_never_breaks_session_listing(tmp_path: Path) -> None:
    # The sandbox writes these files, and every launch and console refresh lists them.
    paths = Paths(home=tmp_path)
    repo = Path("/Users/me/my.repo")
    claude_sessions = paths.project_home("p") / ".claude/projects/-Users-me-my-repo"
    claude_sessions.mkdir(parents=True)
    (claude_sessions / "good.jsonl").write_text(json.dumps({"cwd": str(repo)}) + "\n")
    (claude_sessions / "bad.jsonl").write_bytes(b"\xff\xfe\n")
    assert CLAUDE.has_sessions(paths, "p", repo)
    assert {s.id for s in CLAUDE.sessions(paths, "p")} == {"good", "bad"}


def test_skills_that_miss_the_shared_dir(tmp_path: Path) -> None:
    paths = Paths(home=tmp_path)
    home = paths.project_home("p")
    # Left in the home's own ~/.agents/skills: the shared mount hides it.
    (home / ".agents/skills/old").mkdir(parents=True)
    (home / ".agents/skills/old/SKILL.md").write_text("---\nname: old\n---\n")
    (home / ".claude").mkdir()
    (home / ".claude/skills").symlink_to(Path("../.agents/skills"))
    (home / ".pi/agent/skills/mine").mkdir(parents=True)
    (home / ".pi/agent/skills/mine/SKILL.md").write_text("---\nname: mine\n---\n")
    assert skills_in(paths.shared_skills_dir("p")) == ["old"]
    # The Claude Code link to the shared dir is not an agent-only dir.
    assert unshared_skills(paths, "p") == [("mine", "pi")]
