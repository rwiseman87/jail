"""Claude Code: endpoint settings, sessions, MCP conversion, doctor checks.

For a run on one of jail's endpoints, jail generates a Claude Code settings
file from it in the project home's `~/.jail/` and passes it with
`claude --settings`; `account` runs use Claude Code's own sign-in instead.
Claude Code gets its MCP servers from a file passed with `--mcp-config`. jail
regenerates both on every launch.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jail.agents.base import AgentError, AgentSpec, Check, DoctorContext, LaunchContext
from jail.config import ACCOUNT_ENDPOINT, Endpoint
from jail.fsutil import write_or_remove
from jail.mcp import Definition, render, write_flag_file
from jail.paths import CONTEXT_TARGET, Paths
from jail.sessions import SessionError, SessionInfo, new_session_id

CLAUDE_LOCK = "claude-code.json"
# Baked into the image (see Dockerfile): discovers the model, then runs claude.
LAUNCHER = "jail-claude"
# Every model setting Claude Code uses, so background tasks and subagents also
# go to the one model a local server has loaded. The launcher sets them all
# when the settings set none; a pinned model sets them all here.
MODEL_VARS = (
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
)
# Claude Code uses these before an apiKeyHelper or the account sign-in.
OVERRIDING_KEYS = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
ACCOUNT_KEY_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
CREDENTIALS_FILE = ".credentials.json"
# Claude Code truncates longer transcript dir names and appends a hash.
MAX_PROJECT_DIR_NAME = 200


def claude_dir(paths: Paths, project: str) -> Path:
    """Claude Code's config dir in the project home."""
    return paths.project_home(project) / ".claude"


def mcp_file(paths: Paths, project: str) -> Path:
    """Claude Code's MCP config, generated on every launch."""
    return paths.generated_dir(project) / "claude-mcp.json"


def settings_file(paths: Paths, project: str) -> Path:
    """The settings for this run's endpoint, generated on every launch."""
    return paths.generated_dir(project) / "claude-endpoint.json"


# --- endpoints ---------------------------------------------------------------


def to_claude_settings(endpoint: Endpoint) -> dict[str, Any]:
    """Claude Code settings that point it at an endpoint's Anthropic Messages API."""
    env = {
        "ANTHROPIC_BASE_URL": endpoint.base,
        # Blank, so a forwarded Anthropic key never reaches the endpoint:
        # Claude Code prefers ANTHROPIC_API_KEY over apiKeyHelper.
        "ANTHROPIC_API_KEY": "",
        # Servers other than Anthropic's refuse requests with beta headers they don't know.
        "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
    }
    if endpoint.model is not None:
        env.update(dict.fromkeys(MODEL_VARS, endpoint.model))
    extra = dict(endpoint.claude)
    env.update(extra.pop("env", {}))
    # Settings files can't reference variables, so the helper prints the forwarded
    # key. A keyless server still needs some key, or Claude Code asks for a sign-in.
    helper = f"printenv {endpoint.key}" if endpoint.key else "echo none"
    return {"env": env, "apiKeyHelper": helper, **extra}


# --- sessions ----------------------------------------------------------------


def transcript_dir_name(cwd: Path) -> str:
    """Claude Code's transcript dir name for cwd: non-alphanumerics become '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def has_claude_sessions(config_dir: Path, start_dir: Path) -> bool:
    """True if Claude Code has saved transcripts for start_dir."""
    name = transcript_dir_name(start_dir)
    if len(name) > MAX_PROJECT_DIR_NAME:
        return False
    transcripts = config_dir / "projects" / name
    return transcripts.is_dir() and any(transcripts.glob("*.jsonl"))


def _claude_cwd(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8") as handle:
            for _, line in zip(range(30), handle, strict=False):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("cwd"), str):
                    return str(entry["cwd"])
    except OSError:
        return None
    return None


def list_claude_sessions(config_dir: Path) -> list[SessionInfo]:
    root = config_dir / "projects"
    if not root.is_dir():
        return []
    sessions: list[SessionInfo] = []
    for path in root.rglob("*.jsonl"):
        try:
            stat = path.stat()
        except OSError:
            continue
        sessions.append(
            SessionInfo(
                agent="claude",
                id=path.stem,
                path=path,
                cwd=_claude_cwd(path),
                updated=stat.st_mtime,
                size=stat.st_size,
            )
        )
    return sorted(sessions, key=lambda s: s.updated, reverse=True)


def fork_claude_session(session: SessionInfo) -> SessionInfo:
    if not session.path.exists():
        raise SessionError(f"session {session.id} no longer exists")
    new_id = new_session_id()
    target = session.path.parent / f"{new_id}.jsonl"
    text = session.path.read_text(encoding="utf-8").replace(session.id, new_id)
    lines: list[str] = []
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            lines.append(line)
            continue
        if isinstance(entry, dict) and "sessionId" in entry:
            entry["sessionId"] = new_id
        lines.append(json.dumps(entry, separators=(",", ":")))
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    stat = target.stat()
    return SessionInfo(
        agent="claude",
        id=new_id,
        path=target,
        cwd=session.cwd,
        updated=stat.st_mtime,
        size=stat.st_size,
    )


# --- MCP ---------------------------------------------------------------------


def to_claude(definition: Definition) -> dict[str, Any]:
    """Claude Code's --mcp-config: `type` always set; timeout in milliseconds."""
    servers: dict[str, Any] = {}
    for name, server in definition.servers_for("claude").items():
        entry: dict[str, Any] = {"type": server.type}
        if server.type == "stdio":
            entry["command"] = server.command
            entry["args"] = server.args
            if server.env:
                entry["env"] = server.env
        else:
            entry["url"] = server.url
            if server.headers:
                entry["headers"] = server.headers
            if server.oauth is not None:
                entry["oauth"] = server.oauth.entry("scopes")
        if server.timeout is not None:
            entry["timeout"] = server.timeout * 1000
        servers[name] = {**entry, **server.claude}
    return {"mcpServers": servers}


# --- the agent ---------------------------------------------------------------


class ClaudeAgent(AgentSpec):
    name = "claude"
    label = "Claude Code"
    image_files = (CLAUDE_LOCK, LAUNCHER)
    host_config_paths = (".claude", ".claude.json")
    shared_skills_link = ".claude/skills"
    own_skill_dirs = (".claude/skills",)

    def read_version(self, image_files: Mapping[str, bytes]) -> str:
        try:
            return str(json.loads(image_files[CLAUDE_LOCK])["version"])
        except KeyError, ValueError, TypeError:
            raise AgentError(f"image/{CLAUDE_LOCK} does not pin a Claude Code version") from None

    def has_sessions(self, paths: Paths, project: str, start_dir: Path) -> bool:
        return has_claude_sessions(claude_dir(paths, project), start_dir)

    def sessions(self, paths: Paths, project: str) -> list[SessionInfo]:
        return list_claude_sessions(claude_dir(paths, project))

    def resume_session_args(self, ctx: LaunchContext, session: SessionInfo) -> tuple[str, ...]:
        return ("--resume", session.id)

    def fork_session(self, paths: Paths, project: str, session: SessionInfo) -> SessionInfo:
        return fork_claude_session(session)

    def mcp_config(self, definition: Definition) -> dict[str, Any]:
        return to_claude(definition)

    def write_mcp(
        self, paths: Paths, project: str, definition: Definition | None, force: bool = False
    ) -> None:
        data = to_claude(definition or Definition())
        write_flag_file(mcp_file(paths, project), data, paths.project_home(project))

    def write_endpoints(
        self, paths: Paths, project: str, endpoints: Mapping[str, Endpoint], selected: str
    ) -> None:
        endpoint = endpoints.get(selected)
        text = None if endpoint is None else render(to_claude_settings(endpoint))
        write_or_remove(settings_file(paths, project), text, paths.project_home(project))

    def command(self, ctx: LaunchContext, args: Sequence[str]) -> tuple[str, ...]:
        # The launcher takes claude's own arguments; it reads --settings to
        # discover the endpoint's model, then runs claude with them unchanged.
        # The read-only brief and notes. Claude Code records the system prompt on a
        # session's first request, so a resumed session keeps the bundle it started with.
        argv = [LAUNCHER, "--append-system-prompt-file", CONTEXT_TARGET]
        if ctx.endpoint != ACCOUNT_ENDPOINT:
            argv += [
                "--settings",
                ctx.container_path(settings_file(ctx.env.paths, ctx.project_name)),
            ]
        if to_claude(ctx.definition or Definition())["mcpServers"]:
            # One argument: --mcp-config takes every following word as another config
            # file, which would swallow the user's prompt.
            path = ctx.container_path(mcp_file(ctx.env.paths, ctx.project_name))
            argv.append(f"--mcp-config={path}")
        return (*argv, *args)

    def doctor(self, ctx: DoctorContext) -> list[Check]:
        paths, project = ctx.env.paths, ctx.project_name
        results: list[Check] = []
        account_keys: list[str] = []  # keys the account sign-in uses on purpose
        if ctx.endpoint == ACCOUNT_ENDPOINT:
            signed_in = (claude_dir(paths, project) / CREDENTIALS_FILE).is_file()
            key_vars = [v for v in ACCOUNT_KEY_VARS if v in ctx.forwarded]
            if signed_in or key_vars:
                how = "signed in" if signed_in else f"key from {', '.join(key_vars)}"
                results.append(("OK", f"claude: Claude Code account ({how})"))
                account_keys = [] if signed_in else key_vars
            else:
                results.append(
                    ("WARN", "claude: not signed in; run /login in `jail claude` (paste the code)")
                )
        for var in OVERRIDING_KEYS:
            if var in ctx.forwarded and var not in account_keys:
                results.append(
                    (
                        "WARN",
                        f"claude: {var} is forwarded to Claude Code and overrides its sign-in "
                        "and endpoint keys; move it to [projects.NAME.pi] pass_env if pi needs it",
                    )
                )
        return results
