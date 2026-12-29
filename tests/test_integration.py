"""End-to-end checks against a real Docker Desktop daemon.

Run with: uv run pytest -m docker

No test runs the git CLI. The "repo" used here is a plain directory with a
`.git/` folder, enough to check that jail never touches it.

One fake server on the host plays every remote: one jail endpoint that gives
pi an OpenAI-style API and Claude Code an Anthropic Messages API, providers in
pi's own models.json, and a streamable-HTTP MCP server that both agents get
from the shared MCP definition.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest

from jail.docker import remove_volume, uv_volume_name

pytestmark = pytest.mark.docker

JAIL = str(Path(sys.executable).parent / "jail")
SCRATCH_ROOT = Path(__file__).resolve().parents[1] / ".jail-scratch"
PROBE_KEY = "fake-probe-key"
KEY_VAR = "FAKE_PROVIDER_KEY"
MODEL_ID = "test/model-1"
UNLOADED_ID = "test/unloaded-1"
# Forwarded to Claude Code runs; the generated endpoint settings blank it, so it
# must never reach the server.
LEAKED_KEY = "leaked-anthropic-key"
SKILL_NAME = "jail-probe-skill"


def _text_of(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


def _scripted_reply(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Turn the last user prompt into one tool call, then finish with text.

    Prompts: "RUN: <command>" asks for bash, "WRITE: <path>" asks for write.
    """
    if any(message.get("role") == "tool" for message in messages):
        return {"content": "done"}
    prompt = next((_text_of(m) for m in reversed(messages) if m.get("role") == "user"), "")
    for line in prompt.splitlines():
        if line.startswith("RUN: "):
            return {"tool": "bash", "args": {"command": line.removeprefix("RUN: ")}}
        if line.startswith("WRITE: "):
            path = line.removeprefix("WRITE: ")
            return {"tool": "write", "args": {"path": path, "content": "echo planted\n"}}
    return {"content": "ok"}


def _blocks(message: dict[str, Any]) -> list[dict[str, Any]]:
    content = message.get("content")
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return [{"type": "text", "text": str(content or "")}]


def _anthropic_reply(request: dict[str, Any]) -> dict[str, Any]:
    """Claude Code's version of `_scripted_reply`: "RUN: <command>" asks for Bash.

    Only requests that offer the Bash tool get a tool call; Claude Code's side
    requests (titles and the like) get plain text.
    """
    messages = request.get("messages", [])
    blocks = [block for message in messages for block in _blocks(message)]
    if any(block.get("type") == "tool_result" for block in blocks):
        return {"content": "done"}
    tools = {tool.get("name") for tool in request.get("tools", []) if isinstance(tool, dict)}
    users = [m for m in messages if m.get("role") == "user"]
    prompt = "\n".join(str(b.get("text", "")) for b in _blocks(users[-1])) if users else ""
    for line in prompt.splitlines():
        if line.startswith("RUN: ") and "Bash" in tools:
            command = line.removeprefix("RUN: ")
            return {"tool": "Bash", "args": {"command": command, "description": "run it"}}
    return {"content": "ok"}


def _sse(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps({'type': event, **data})}\n\n".encode()


class _FakeInference(BaseHTTPRequestHandler):
    """Minimal OpenAI-style, Anthropic-style and MCP server.

    GET /v1/models requires the probe key. POST /v1/chat/completions replies
    from `_scripted_reply`, POST /v1/messages from `_anthropic_reply`, and
    POST /mcp answers MCP's initialize and tools/list. Requests are recorded
    for assertions.
    """

    chat_requests: ClassVar[list[dict[str, Any]]] = []
    messages_requests: ClassVar[list[dict[str, Any]]] = []
    mcp_clients: ClassVar[list[str]] = []

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.end_headers()

    def _send_json(self, data: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        path = self.path.split("?")[0]
        if path == "/v1/messages/count_tokens":
            self._send_json({"input_tokens": 1})
        elif path == "/v1/messages":
            self._messages(request)
        elif path == "/mcp":
            self._mcp(request)
        else:
            self._chat_completions(request)

    def _mcp(self, request: dict[str, Any]) -> None:
        method = request.get("method")
        if "id" not in request:  # a notification, such as notifications/initialized
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            params = request.get("params", {})
            type(self).mcp_clients.append(str(params.get("clientInfo", {}).get("name", "")))
            result: dict[str, Any] = {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "jail-fake", "version": "1.0.0"},
            }
        elif method == "tools/list":
            result = {"tools": []}
        else:
            self._send_json({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32601}})
            return
        self._send_json({"jsonrpc": "2.0", "id": request["id"], "result": result})

    def _messages(self, request: dict[str, Any]) -> None:
        headers = {k.lower(): v for k, v in self.headers.items()}
        type(self).messages_requests.append({"headers": headers, "body": request})
        reply = _anthropic_reply(request)
        model = request.get("model", MODEL_ID)
        usage = {"input_tokens": 1, "output_tokens": 1}
        if "tool" in reply:
            block: dict[str, Any] = {
                "type": "tool_use",
                "id": f"toolu_{len(type(self).messages_requests)}",
                "name": reply["tool"],
                "input": reply["args"],
            }
            stop = "tool_use"
        else:
            block = {"type": "text", "text": reply["content"]}
            stop = "end_turn"
        message = {
            "id": f"msg_{len(type(self).messages_requests)}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [block],
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": usage,
        }
        if not request.get("stream"):
            self._send_json(message)
            return
        if block["type"] == "tool_use":
            start = {**block, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        else:
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(
            _sse("message_start", {"message": {**message, "content": [], "stop_reason": None}})
            + _sse("content_block_start", {"index": 0, "content_block": start})
            + _sse("content_block_delta", {"index": 0, "delta": delta})
            + _sse("content_block_stop", {"index": 0})
            + _sse(
                "message_delta",
                {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage},
            )
            + _sse("message_stop", {})
        )

    def do_GET(self) -> None:
        if self.path == "/mcp":  # no server-to-client SSE stream
            self.send_response(405)
            self.end_headers()
            return
        if self.path == "/v1/models":
            if self.headers.get("Authorization") != f"Bearer {PROBE_KEY}":
                self.send_response(401)
                self.end_headers()
                return
            # Unsloth Studio style: downloaded models are listed, `loaded` marks
            # the ones in memory.
            listing = [{"id": MODEL_ID, "loaded": True}, {"id": UNLOADED_ID, "loaded": False}]
            body = json.dumps({"object": "list", "data": listing}).encode()
        else:
            body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _chat_completions(self, request: dict[str, Any]) -> None:
        type(self).chat_requests.append(request)
        reply = _scripted_reply(request.get("messages", []))
        if "tool" in reply:
            message: dict[str, Any] = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call_{len(type(self).chat_requests)}",
                        "type": "function",
                        "function": {"name": reply["tool"], "arguments": json.dumps(reply["args"])},
                    }
                ],
            }
            finish = "tool_calls"
        else:
            message = {"role": "assistant", "content": reply["content"]}
            finish = "stop"
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        base = {"id": "chatcmpl-1", "created": 0, "model": request.get("model", MODEL_ID)}

        if not request.get("stream"):
            body = json.dumps(
                {
                    **base,
                    "object": "chat.completion",
                    "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                    "usage": usage,
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        delta = dict(message)
        if "tool_calls" in delta:
            delta["tool_calls"] = [{"index": 0, **call} for call in message["tool_calls"]]
        chunks: list[dict[str, Any]] = [
            {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
        ]
        if (request.get("stream_options") or {}).get("include_usage"):
            chunks.append({"choices": [], "usage": usage})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in chunks:
            payload = {**base, "object": "chat.completion.chunk", **chunk}
            self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, format: str, *args: object) -> None:
        pass


@dataclass(frozen=True)
class Sandbox:
    env: dict[str, str]
    jail_home: Path
    rw: Path
    ro: Path
    repo: Path
    port: int


def _jail(sandbox: Sandbox, *args: str, stdin: str = "", cwd: Path | None = None) -> str:
    result = subprocess.run(
        [JAIL, *args],
        input=stdin,
        capture_output=True,
        text=True,
        env=sandbox.env,
        cwd=cwd or sandbox.rw,
        check=False,
        timeout=900,
    )
    assert result.returncode == 0, f"jail {args} failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


def _tool_results(requests: list[dict[str, Any]]) -> list[str]:
    return [
        _text_of(message)
        for request in requests
        for message in request.get("messages", [])
        if message.get("role") == "tool"
    ]


def _git_tree(repo: Path) -> dict[str, bytes]:
    git_dir = repo / ".git"
    return {str(p.relative_to(git_dir)): p.read_bytes() for p in git_dir.rglob("*") if p.is_file()}


@pytest.fixture(scope="session")
def sandbox(request: pytest.FixtureRequest) -> Iterator[Sandbox]:
    # Not under pytest's basetemp: pytest deletes and recreates that dir each
    # session, and Docker Desktop's file-sharing cache then reports new bind
    # sources under it as missing. SCRATCH_ROOT is never deleted, and each run
    # uses a unique child.
    SCRATCH_ROOT.mkdir(exist_ok=True)
    root = Path(os.path.realpath(SCRATCH_ROOT)) / f"integration-{secrets.token_hex(4)}"
    jail_home = root / "jail-home"
    rw, ro = root / "work", root / "readonly"
    repo = rw / "repo"
    for path in (jail_home, ro, repo / ".git"):
        path.mkdir(parents=True)
    (repo / ".git" / "config").write_text("[core]\n")
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeInference)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def clean_up() -> None:
        server.shutdown()
        remove_volume(uv_volume_name(jail_home, "default"))
        shutil.rmtree(root)

    # A finalizer, not code after `yield`: it also runs when setup or the build fails.
    request.addfinalizer(clean_up)

    (jail_home / "config.toml").write_text(
        f"""
version = 2
image = "jail:integration"
default_project = "default"

# One endpoint for both agents. No model: both use the one the server has loaded.
[endpoints.auto]
url = "http://host.docker.internal:{port}"
key = "{KEY_VAR}"

[endpoints.auto.pi]
compat = {{ thinkingFormat = "qwen-chat-template" }}

[projects.default]
mounts = [{{ path = "{rw}" }}, {{ path = "{ro}", mode = "ro" }}]
# For the providers in pi's own models.json.
pass_env = ["{KEY_VAR}"]
env = {{ CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = "1" }}

[projects.default.pi]
endpoint = "auto"

[projects.default.claude]
endpoint = "auto"
pass_env = ["ANTHROPIC_API_KEY"]
"""
    )
    # The shared MCP definition, for every project and both agents.
    mcp_server = {"type": "http", "url": f"http://host.docker.internal:{port}/mcp"}
    (jail_home / "mcp.json").write_text(json.dumps({"mcpServers": {"fake": mcp_server}}))
    # The shared skills dir, for every project and both agents.
    skill = jail_home / "skills" / SKILL_NAME
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {SKILL_NAME}\ndescription: Probe skill that jail's tests look for.\n---\n"
        "Say probe.\n"
    )
    # The project's models.json is a plain pi file that jail must never rewrite.
    models_json = jail_home / "projects/default/home/.pi/agent/models.json"
    models_json.parent.mkdir(parents=True)
    models_json.write_text(
        json.dumps(
            {
                "providers": {
                    "fake": {
                        "baseUrl": f"http://host.docker.internal:{port}/v1",
                        "api": "openai-completions",
                        "apiKey": f"${KEY_VAR}",
                        "compat": {"thinkingFormat": "qwen-chat-template"},
                        "models": [{"id": MODEL_ID, "reasoning": True}],
                    },
                    # No models list: jail's extension discovers the loaded ones, and
                    # the override applies to the discovered id.
                    "auto-plain": {
                        "baseUrl": f"http://host.docker.internal:{port}/v1",
                        "api": "openai-completions",
                        "apiKey": f"${KEY_VAR}",
                        "modelOverrides": {MODEL_ID: {"reasoning": False}},
                    },
                }
            },
            indent=2,
        )
        + "\n"
    )
    env = {
        **os.environ,
        "JAIL_HOME": str(jail_home),
        KEY_VAR: PROBE_KEY,
        "ANTHROPIC_API_KEY": LEAKED_KEY,
    }
    env.pop("JAIL_PROJECT", None)
    box = Sandbox(env=env, jail_home=jail_home, rw=rw, ro=ro, repo=repo, port=port)
    _jail(box, "build")
    yield box


@pytest.fixture
def chat_requests() -> list[dict[str, Any]]:
    _FakeInference.chat_requests.clear()
    return _FakeInference.chat_requests


@pytest.fixture
def messages_requests() -> list[dict[str, Any]]:
    _FakeInference.messages_requests.clear()
    return _FakeInference.messages_requests


def test_pi_version(sandbox: Sandbox) -> None:
    assert "1.12.0" in _jail(sandbox, "run", "--", "--version")


def test_sandbox_hardening_and_mounts(sandbox: Sandbox) -> None:
    script = f"""
echo "uid=$(id -u):$(id -g)"
grep -E '^(CapEff|NoNewPrivs):' /proc/self/status | tr -d '\\t'
touch /usr/x 2>/dev/null && echo usr=writable || echo usr=readonly
touch /x 2>/dev/null && echo root=writable || echo root=readonly
printf '#!/bin/sh\\necho tmp=exec-ok\\n' > /tmp/t.sh && chmod +x /tmp/t.sh && /tmp/t.sh
echo hi > {sandbox.rw}/written-by-sandbox && echo rw=ok
touch {sandbox.ro}/x 2>/dev/null && echo ro=writable || echo ro=readonly
command -v npm >/dev/null && echo npm=present || echo npm=absent
echo "missing_libs=$(ldd /usr/local/bin/node | grep -c 'not found')"
echo "claude_missing_libs=$(ldd /usr/local/bin/claude | grep -c 'not found')"
touch /usr/local/bin/claude 2>/dev/null && echo claude=writable || echo claude=readonly
readlink ~/.claude/skills
touch ~/.agents/skills/x 2>/dev/null && echo skills=writable || echo skills=readonly
curl -fsS http://host.docker.internal:{sandbox.port}/ >/dev/null && echo host=ok || echo host=no
echo "cwd=$(pwd)"
"""
    output = _jail(sandbox, "shell", stdin=script, cwd=sandbox.repo)
    lines = set(output.split())
    expected = {
        f"uid={os.getuid()}:{os.getgid()}",
        "CapEff:0000000000000000",
        "NoNewPrivs:1",
        "usr=readonly",
        "root=readonly",
        "tmp=exec-ok",
        "rw=ok",
        "ro=readonly",
        "npm=absent",
        "missing_libs=0",
        "claude_missing_libs=0",
        "claude=readonly",
        "../.agents/skills",
        "skills=readonly",
        "host=ok",
        f"cwd={sandbox.repo}",
    }
    assert expected <= lines, f"missing: {expected - lines}\n{output}"
    assert (sandbox.rw / "written-by-sandbox").stat().st_uid == os.getuid()


def test_plain_run_from_unconfigured_dir(
    sandbox: Sandbox, chat_requests: list[dict[str, Any]]
) -> None:
    elsewhere = sandbox.rw.parent / "elsewhere"
    elsewhere.mkdir(exist_ok=True)
    (elsewhere / "only-here.txt").write_text("x\n")
    output = _jail(sandbox, "shell", stdin="pwd; ls\n", cwd=elsewhere)
    assert str(elsewhere) in output.split()
    assert "only-here.txt" in output.split()
    # Discovery picked the model; pi used it for a real chat request.
    _jail(sandbox, "run", "--", "-p", "hello", cwd=elsewhere)
    assert chat_requests[0]["model"] == MODEL_ID


def test_launch_leaves_git_untouched(sandbox: Sandbox) -> None:
    before = _git_tree(sandbox.repo)
    _jail(sandbox, "pi", "--", "--version", cwd=sandbox.repo)
    _jail(sandbox, "claude", "--", "--version", cwd=sandbox.repo)
    _jail(sandbox, "shell", stdin="true\n", cwd=sandbox.repo)
    assert _git_tree(sandbox.repo) == before
    assert not (sandbox.repo / ".git" / "hooks").exists()


def test_pi_runs_tools(sandbox: Sandbox, chat_requests: list[dict[str, Any]]) -> None:
    _jail(sandbox, "pi", "--", "-p", "RUN: echo pi-tool-ok", cwd=sandbox.repo)
    assert "pi-tool-ok" in _tool_results(chat_requests)[0]


def test_claude_version(sandbox: Sandbox) -> None:
    assert "2.1.352" in _jail(sandbox, "claude", "--", "--version")


def test_claude_uses_the_endpoint_and_runs_tools(
    sandbox: Sandbox, messages_requests: list[dict[str, Any]]
) -> None:
    marker = sandbox.repo / "claude-marker"
    prompt = f"RUN: echo claude-tool-ok > {marker}"
    _jail(sandbox, "claude", "--", "-p", "--dangerously-skip-permissions", prompt, cwd=sandbox.repo)
    assert marker.read_text() == "claude-tool-ok\n"
    assert marker.stat().st_uid == os.getuid()
    assert messages_requests, "Claude Code never reached the fake endpoint"
    # The endpoint names no model: the launcher picked the loaded one for
    # every request, side requests (titles, background tasks) included.
    assert {r["body"]["model"] for r in messages_requests} == {MODEL_ID}
    for request in messages_requests:
        headers = request["headers"]
        # apiKeyHelper's key, sent as Bearer; the forwarded Anthropic key never leaves.
        assert headers.get("authorization") == f"Bearer {PROBE_KEY}"
        assert LEAKED_KEY not in json.dumps(headers)


def test_both_agents_get_the_shared_mcp_server(
    sandbox: Sandbox,
    chat_requests: list[dict[str, Any]],
    messages_requests: list[dict[str, Any]],
) -> None:
    _FakeInference.mcp_clients.clear()
    _jail(sandbox, "pi", "--", "-p", "hello", cwd=sandbox.repo)
    after_pi = len(_FakeInference.mcp_clients)
    _jail(sandbox, "claude", "--", "-p", "hello", cwd=sandbox.repo)
    assert after_pi >= 1, "pi did not connect to the MCP server from the definition"
    assert len(_FakeInference.mcp_clients) > after_pi, "Claude Code did not connect either"
    home = sandbox.jail_home / "projects/default/home"
    pi_entry = json.loads((home / ".pi/agent/mcp.json").read_text())["mcpServers"]["fake"]
    claude_entry = json.loads((home / ".jail/claude-mcp.json").read_text())["mcpServers"]["fake"]
    assert pi_entry["type"] == claude_entry["type"] == "http"


def test_both_agents_see_the_shared_skill(
    sandbox: Sandbox,
    chat_requests: list[dict[str, Any]],
    messages_requests: list[dict[str, Any]],
) -> None:
    _jail(sandbox, "pi", "--", "-p", "hello", cwd=sandbox.repo)
    _jail(sandbox, "claude", "--", "-p", "hello", cwd=sandbox.repo)
    assert SKILL_NAME in json.dumps(chat_requests[0])
    assert any(SKILL_NAME in json.dumps(r["body"]) for r in messages_requests)


def test_uv_manages_python_without_touching_host_venv(sandbox: Sandbox) -> None:
    pyproj = sandbox.rw / "pyproj"
    (pyproj / ".venv").mkdir(parents=True)
    (pyproj / ".venv" / "host-marker").write_text("host venv\n")
    (pyproj / "pyproject.toml").write_text(
        '[project]\nname = "pyproj"\nversion = "0.1.0"\n'
        'requires-python = ">=3.12"\ndependencies = []\n'
    )
    script = """
command -v python3 >/dev/null && echo syspython=present || echo syspython=absent
echo "uv=$(uv --version | cut -d' ' -f2)"
uv sync --quiet && echo sync=ok
uv run --quiet python -c 'import sys; print("prefix=" + sys.prefix)'
"""
    output = _jail(sandbox, "shell", stdin=script, cwd=pyproj)
    lines = set(output.split())
    expected = {
        "syspython=absent",
        "uv=0.14.0",
        "sync=ok",
        f"prefix={pyproj / '.venv-jail'}",
    }
    assert expected <= lines, f"missing: {expected - lines}\n{output}"
    assert (pyproj / ".venv" / "host-marker").read_text() == "host venv\n"
    assert sorted(p.name for p in (pyproj / ".venv").iterdir()) == ["host-marker"]

    # A new container for the same project sees the managed Python on the uv volume.
    persisted = _jail(
        sandbox, "shell", stdin="uv python list --only-installed --output-format json\n"
    )
    installs = json.loads(persisted)
    assert installs, "managed Python should persist on the project's uv volume"
    assert all(item["path"].startswith("/opt/uv/python/") for item in installs)


def _models_json(sandbox: Sandbox) -> Path:
    return sandbox.jail_home / "projects/default/home/.pi/agent/models.json"


def test_models_json_is_never_rewritten(sandbox: Sandbox) -> None:
    before = _models_json(sandbox).read_bytes()
    _jail(sandbox, "run", "--", "--version")
    _jail(sandbox, "shell", stdin="true\n")
    assert _models_json(sandbox).read_bytes() == before


def test_list_models_shows_thinking_support(sandbox: Sandbox) -> None:
    lines = _jail(sandbox, "run", "--", "--list-models").splitlines()
    header = lines[0].split()
    rows = {tuple(line.split()[:2]): line.split() for line in lines[1:] if line.strip()}
    row = rows[("fake", MODEL_ID)]
    assert row[header.index("thinking")] == "yes"


def test_pi_discovers_only_loaded_models(sandbox: Sandbox) -> None:
    lines = _jail(sandbox, "pi", "--", "--list-models").splitlines()
    header = lines[0].split()
    rows = {tuple(line.split()[:2]): line.split() for line in lines[1:] if line.strip()}
    assert ("auto", MODEL_ID) in rows, "\n".join(lines)
    assert ("auto", UNLOADED_ID) not in rows, "an unloaded model must not be offered"
    assert rows[("auto", MODEL_ID)][header.index("thinking")] == "yes"
    # models.json modelOverrides still apply to a discovered model.
    assert rows[("auto-plain", MODEL_ID)][header.index("thinking")] == "no"


def test_discovered_models_keep_the_endpoints_pi_settings(
    sandbox: Sandbox, chat_requests: list[dict[str, Any]]
) -> None:
    # The `auto` endpoint's [endpoints.auto.pi] compat applies on top of the
    # discovered models, so the thinking level reaches the server.
    args = ("-p", "--model", f"auto/{MODEL_ID}", "--thinking", "high", "hello")
    _jail(sandbox, "pi", "--", *args, cwd=sandbox.repo)
    assert chat_requests[0]["model"] == MODEL_ID
    assert chat_requests[0]["chat_template_kwargs"]["enable_thinking"] is True


@pytest.mark.parametrize(("level", "enabled"), [("high", True), ("off", False)])
def test_thinking_level_reaches_the_server(
    sandbox: Sandbox, chat_requests: list[dict[str, Any]], level: str, enabled: bool
) -> None:
    _jail(sandbox, "run", "--", "-p", "--thinking", level, "hello", cwd=sandbox.repo)
    assert chat_requests[0]["chat_template_kwargs"]["enable_thinking"] is enabled


def test_doctor_checks_endpoints_and_reachability(sandbox: Sandbox) -> None:
    output = _jail(sandbox, "doctor")
    assert f"[OK  ] pass_env {KEY_VAR} is set" in output
    url = f"http://host.docker.internal:{sandbox.port}/v1"
    assert f"[OK  ] pi provider fake: {url} reachable (HTTP 200)" in output
    # Endpoints report what they serve, asked from inside the sandbox.
    users = "pi, Claude Code"
    assert f"[OK  ] endpoint auto ({users}): discovers {MODEL_ID} from {url}/models" in output
    assert f"[OK  ] pi provider auto-plain: discovers {MODEL_ID} from {url}/models" in output
    assert UNLOADED_ID not in output
    assert "[OK  ] mcp: 1 server(s) for pi" in output
    assert "[OK  ] mcp: 1 server(s) for Claude Code" in output
    assert "[FAIL]" not in output


def test_dry_run_hides_keys(sandbox: Sandbox) -> None:
    output = _jail(sandbox, "run", "--dry-run")
    assert PROBE_KEY not in output
    assert KEY_VAR in output
