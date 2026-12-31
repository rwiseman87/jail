from __future__ import annotations

import http.client
import json
import os
import select
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from helpers import write_pi_session

from jail.cli import cli
from jail.console.jobs import JobError
from jail.console.server import ConsoleServer, create_server
from jail.console.state import revision
from jail.console.terminal import Terminal, TerminalError, TerminalManager, jail_argv
from jail.locks import project_lock
from jail.paths import Environment, Paths

SECRET_ENDPOINT = "endpoint-secret-value"
SECRET_ENV = "env-secret-value"
SECRET_PASS = "pass-secret-value"
SECRET_HEADER = "Bearer header-secret-value"


@dataclass
class ConsoleClient:
    server: ConsoleServer
    port: int
    env: Environment

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        token: bool = True,
        host: str | None = None,
        origin: str | None = None,
        raw: bool = False,
    ) -> tuple[int, Any, dict[str, str]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers: dict[str, str] = {}
        if token:
            headers["X-Jail-Token"] = self.server.console.token
        if host is not None:
            headers["Host"] = host
        if origin is not None:
            headers["Origin"] = origin
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        payload = response.read()
        result_headers = {key.lower(): value for key, value in response.getheaders()}
        conn.close()
        if raw:
            return response.status, payload.decode("utf-8", errors="replace"), result_headers
        try:
            parsed = json.loads(payload) if payload else None
        except ValueError:
            parsed = payload.decode("utf-8", errors="replace")
        return response.status, parsed, result_headers

    def state(self) -> dict[str, Any]:
        status, payload, _ = self.request("GET", "/api/state")
        assert status == 200, payload
        assert isinstance(payload, dict)
        return payload

    def act(self, verb: str, **payload: Any) -> tuple[int, Any]:
        current = self.state()["revision"]
        status, result, _ = self.request(
            "POST", f"/api/actions/{verb}", {"revision": current, **payload}
        )
        return status, result


@pytest.fixture
def console(host_home: Path, jail_home: Path) -> Any:
    env_vars = {
        "HOME": str(host_home),
        "JAIL_HOME": str(jail_home),
        "JAIL_PROJECT": None,
        "UNSLOTH_API_KEY": "starter-secret",
        "LAB_KEY": SECRET_ENDPOINT,
        "EXTRA": SECRET_PASS,
    }
    result = CliRunner().invoke(cli, ["init"], env=env_vars)
    assert result.exit_code == 0, result.output
    host_env = {key: value for key, value in env_vars.items() if value is not None}
    env = Environment(
        paths=Paths(home=jail_home),
        project_override=None,
        host_home=host_home,
        cwd=host_home / "code" / "repo-a",
        uid=os.getuid(),
        gid=os.getgid(),
        host_env=host_env,
    )
    server = create_server(env, 0)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = ConsoleClient(server=server, port=port, env=env)
    yield client
    server.console.terminals.close_all()
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


def test_console_serves_local_assets_and_enforces_loopback_security(console: ConsoleClient) -> None:
    status, html, headers = console.request("GET", "/", token=False, raw=True)
    assert status == 200
    assert headers["content-security-policy"].startswith("default-src 'self'")
    assert "x-frame-options" in headers
    assert "access-control-allow-origin" not in headers
    # Any sandbox can reach this page through host.docker.internal.
    assert console.server.console.token not in html
    assert "http://" not in html and "https://" not in html

    assert console.request("GET", "/api/state", token=False)[0] == 401
    # A non-browser client picks its own Host header and sends no Origin.
    spoofed = console.request("GET", "/", token=False, host=f"127.0.0.1:{console.port}", raw=True)
    assert console.server.console.token not in spoofed[1]
    assert console.request("GET", "/api/state", host=f"evil.test:{console.port}")[0] == 403
    assert console.request("GET", "/api/state", origin="https://evil.test")[0] == 403
    assert console.request("GET", "/api/state", origin=f"http://127.0.0.1:{console.port}")[0] == 200

    status, _asset, asset_headers = console.request("GET", "/assets/app.js", token=False, raw=True)
    assert status == 200
    assert asset_headers["content-type"].startswith("text/javascript")
    assert console.request("GET", "/assets/..%2f..%2fconfig.toml", token=False, raw=True)[0] == 404


def test_console_snapshot_and_actions_never_expose_values(console: ConsoleClient) -> None:
    repo = str(console.env.host_home / "code" / "repo-a")
    status, result = console.act("project/mount/add", project="default", path=repo, mode="rw")
    assert status == 200, result
    status, result = console.act(
        "endpoint/save",
        name="lab",
        url="http://host.docker.internal:8080",
        key="LAB_KEY",
        model=None,
        context_window=65536,
        agents=["pi", "claude"],
        replace=False,
    )
    assert status == 200, result
    status, result = console.act(
        "project/env/set", project="default", name="GIT_AUTHOR_NAME", value=SECRET_ENV
    )
    assert status == 200, result
    status, result = console.act(
        "project/pass_env", project="default", scope="shared", names=["EXTRA"]
    )
    assert status == 200, result
    status, result = console.act(
        "mcp/save",
        scope="shared",
        project=None,
        name="docs",
        server={
            "type": "http",
            "url": "https://example.com/mcp",
            "headers": [{"key": "Authorization", "value": SECRET_HEADER}],
            "agents": ["pi", "claude"],
            "enabled": True,
        },
        replace=False,
    )
    assert status == 200, result
    status, result = console.act(
        "context/brief", scope="project", project="default", text="# Brief\n\nA test project."
    )
    assert status == 200, result
    status, result = console.act(
        "context/note/add", scope="project", project="default", text="Remember the boundary."
    )
    assert status == 200, result

    status, raw_state, _ = console.request("GET", "/api/state", raw=True)
    assert status == 200
    for secret in (SECRET_ENDPOINT, SECRET_ENV, SECRET_PASS, SECRET_HEADER):
        assert secret not in raw_state
    state = json.loads(raw_state)
    endpoint = next(item for item in state["endpoints"] if item["name"] == "lab")
    assert endpoint["key"] == "LAB_KEY" and endpoint["key_set"] is True
    assert endpoint["context_window"] == 65536
    assert state["projects"][0]["env"] == [{"name": "GIT_AUTHOR_NAME", "set": True}]
    assert {"name": "EXTRA", "set": True} in state["projects"][0]["pass_env"]
    server = state["mcp"]["shared"][0]
    assert server["headers"][0]["key"] == "Authorization"
    assert server["headers"][0]["kind"] == "literal"
    assert "value" not in server["headers"][0]
    assert "A test project." in state["context"]["projects"]["default"]["bundle"]


def test_console_actions_validate_and_detect_conflicts(console: ConsoleClient) -> None:
    status, result, _ = console.request(
        "POST", "/api/actions/config/default", {"revision": "stale", "default_project": "default"}
    )
    assert status == 409
    assert "changed" in result["error"]

    status, result = console.act(
        "project/mount/add", project="default", path=str(console.env.host_home / ".ssh"), mode="rw"
    )
    assert status == 400
    assert "sensitive path" in result["error"]

    endpoint = {"name": "lab", "url": "http://host.docker.internal:8080", "key": "LAB_KEY"}
    status, result = console.act(
        "endpoint/save", **endpoint, context_window="65536", agents=["pi"], replace=False
    )
    assert status == 400
    assert "context_window" in result["error"]
    status, result = console.act(
        "endpoint/save",
        name="lab",
        url="http://host.docker.internal:8080",
        key="LAB_KEY",
        model=None,
        agents=["pi"],
        replace=False,
    )
    assert status == 200, result
    status, result = console.act("project/routing", project="default", agent="pi", endpoint="lab")
    assert status == 200, result
    status, result = console.act("endpoint/remove", name="lab")
    assert status == 400
    assert "no endpoint" in result["error"]

    before = console.state()["revision"]
    config = console.env.paths.config_file
    config.write_text(config.read_text() + "\n# edited outside the console\n")
    assert console.state()["revision"] != before
    assert revision(console.env) == console.state()["revision"]


def _read_until(
    term: Terminal, offset: int, needle: bytes, timeout: float = 5.0
) -> tuple[bytes, int]:
    deadline = time.monotonic() + timeout
    collected = b""
    while time.monotonic() < deadline:
        output = term.output(offset, timeout=0.2)
        if output.data:
            collected += output.data
            offset = output.offset
        if needle in collected:
            return collected, offset
        if not output.alive:
            break
    raise AssertionError(f"never saw {needle!r}; got {collected!r}")


def test_terminal_streams_input_resize_and_exit(
    host_home: Path, jail_home: Path, tmp_path: Path
) -> None:
    env = Environment(
        paths=Paths(home=jail_home),
        project_override=None,
        host_home=host_home,
        cwd=tmp_path,
        uid=os.getuid(),
        gid=os.getgid(),
        host_env={"HOME": str(host_home), "JAIL_HOME": str(jail_home)},
    )
    script = (
        "import sys; print('ready', flush=True); "
        "line = sys.stdin.readline(); print('got:' + line.strip(), flush=True)"
    )
    term = Terminal(
        terminal_id="term-test",
        env=env,
        project="default",
        target="shell",
        title="test",
        workdir=str(tmp_path),
        argv=[sys.executable, "-c", script],
        run_id="run-test",
        cols=80,
        rows=24,
    )
    try:
        data, offset = _read_until(term, 0, b"ready")
        assert b"ready" in data
        term.resize(100, 30)
        assert term.info()["cols"] == 100 and term.info()["rows"] == 30
        term.write(b"hello\n")
        data, offset = _read_until(term, offset, b"got:hello")
        assert b"got:hello" in data
        deadline = time.monotonic() + 5
        alive = True
        while time.monotonic() < deadline and alive:
            output = term.output(offset, timeout=0.2)
            offset = output.offset
            alive = output.alive
        assert not alive
        info = term.info()
        assert info["state"] == "exited" and info["exit_code"] == 0
        # A reconnect from the start replays the whole buffer.
        replay = term.output(0)
        assert b"ready" in replay.data and b"got:hello" in replay.data
    finally:
        term.close()


def test_closing_a_terminal_leaves_its_pty_to_the_reader(
    host_home: Path, jail_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Environment(
        paths=Paths(home=jail_home),
        project_override=None,
        host_home=host_home,
        cwd=tmp_path,
        uid=os.getuid(),
        gid=os.getgid(),
        host_env={"HOME": str(host_home), "JAIL_HOME": str(jail_home)},
    )
    script = "import time; print('ready', flush=True); time.sleep(30)"
    term = Terminal(
        terminal_id="term-hold",
        env=env,
        project="default",
        target="shell",
        title="test",
        workdir=str(tmp_path),
        argv=[sys.executable, "-c", script],
        run_id="run-test",
        cols=80,
        rows=24,
    )
    try:
        _read_until(term, 0, b"ready")
        master = term._master
        closed_by: list[str] = []
        real_close = os.close

        def recording_close(fd: int) -> None:
            if fd == master:
                closed_by.append(threading.current_thread().name)
            real_close(fd)

        real_select = select.select

        def waiting_select(*args: Any) -> Any:
            # The reader has not seen EOF yet, as when the docker CLI still holds the PTY.
            if threading.current_thread() is term._reader:
                time.sleep(0.05)
                return [], [], []
            return real_select(*args)

        monkeypatch.setattr(os, "close", recording_close)
        monkeypatch.setattr(select, "select", waiting_select)
        term.close()
        term._reader.join(timeout=5)
        assert not term._reader.is_alive()
        # Closed under a running reader, the fd number could go to a new connection.
        assert closed_by == ["term-term-hold"]
    finally:
        term.close()


def test_jail_children_never_import_modules_planted_in_their_workdir(tmp_path: Path) -> None:
    # A terminal starts in a mount's root, which the sandbox can write: a module it
    # plants there must not run on the host in place of jail or a dependency.
    workdir = tmp_path / "repo"
    workdir.mkdir()
    marker = tmp_path / "planted-module-ran"
    for module in ("jail", "click"):
        (workdir / f"{module}.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
    result = subprocess.run(jail_argv("--help"), cwd=workdir, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    assert b"Usage" in result.stdout
    assert not marker.exists()


def test_terminal_manager_refuses_invalid_launches(console: ConsoleClient) -> None:
    manager = TerminalManager(console.env)
    with pytest.raises(TerminalError, match="no persistent mounts"):
        manager.create({"project": "default", "target": "shell"})
    with pytest.raises(TerminalError, match="target"):
        manager.create({"project": "default", "target": "vim"})
    with pytest.raises(TerminalError, match="unknown project"):
        manager.create({"project": "missing", "target": "shell"})


def test_terminal_manager_resumes_an_existing_session_by_id(console: ConsoleClient) -> None:
    repo = console.env.host_home / "code" / "repo-a"
    status, result = console.act("project/mount/add", project="default", path=str(repo), mode="rw")
    assert status == 200, result
    write_pi_session(console.env.paths.home, "default", "pi-1111", repo)
    manager = TerminalManager(console.env)

    pi_plan = manager._plan(
        {"project": "default", "target": "pi", "workdir": str(repo), "session_id": "pi-1111"}
    )
    assert pi_plan["argv"][: len(jail_argv())] == jail_argv()
    # The CLI turns --resume into each agent's own arguments, as for a launch from a shell.
    assert pi_plan["argv"][-2:] == ["--resume", "pi-1111"]

    with pytest.raises(TerminalError, match="no pi session"):
        manager._plan(
            {"project": "default", "target": "pi", "workdir": str(repo), "session_id": "missing"}
        )


def test_project_actions_warn_like_the_cli(
    console: ConsoleClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("jail.ops.projects.remove_volume", lambda name: False)
    status, response = console.act("project/create", name="work")
    assert status == 200 and response["result"]["warnings"] == []
    status, response = console.act("project/delete", name="work", purge_state=False)
    assert status == 200 and response["result"]["warnings"] == []
    # The state the deleted project left is taken over, with its sign-ins: say so.
    status, response = console.act("project/create", name="work")
    assert status == 200 and "reusing" in response["result"]["warnings"][0]
    status, response = console.act("project/delete", name="work", purge_state=True)
    assert status == 200
    assert "could not remove docker volume" in response["result"]["warnings"][0]


def test_terminal_refuses_a_project_another_run_holds(console: ConsoleClient) -> None:
    repo = console.env.host_home / "code" / "repo-a"
    status, result = console.act("project/mount/add", project="default", path=str(repo), mode="rw")
    assert status == 200, result
    manager = TerminalManager(console.env)
    # The lock a `jail pi` started from a shell holds.
    with (
        project_lock(console.env.paths.project_dir("default"), "default"),
        pytest.raises(TerminalError, match="already in use"),
    ):
        manager.create({"project": "default", "target": "shell", "workdir": str(repo)})


def test_console_settings_and_mcp_actions_match_the_cli(console: ConsoleClient) -> None:
    status, response = console.act("project/resources", project="default", resources={"pids": 1024})
    assert status == 200, response
    project = console.state()["projects"][0]
    assert project["resources"] == {"memory": "8g", "cpus": 4.0, "pids": 1024}
    status, response = console.act("project/env/remove", project="default", name="NOPE")
    assert status == 400 and "no env value" in response["error"]

    server = {"type": "stdio", "command": "uvx", "args": ["x"]}
    status, response = console.act("mcp/save", scope="shared", name="x", server=server)
    assert status == 200, response
    status, response = console.act("mcp/enabled", scope="shared", name="x", enabled=False)
    assert status == 200, response
    assert console.state()["mcp"]["shared"][0]["enabled"] is False

    # pi's own MCP file in the project, written before jail managed it.
    agent_file = console.env.paths.project_home("default") / ".pi" / "agent" / "mcp.json"
    agent_file.parent.mkdir(parents=True, exist_ok=True)
    agent_file.write_text(json.dumps({"mcpServers": {"fetch": {"command": "uvx"}}}))
    assert console.state()["mcp_import_agents"] == ["pi"]
    status, response = console.act("mcp/import", project="default", agent="pi")
    assert status == 200, response
    assert response["result"]["imported"] == 1
    own = json.loads(console.env.paths.mcp_definition("default").read_text())
    assert "fetch" in own["mcpServers"]
    status, response = console.act("mcp/import", project="default", agent="claude")
    assert status == 400


def test_console_offers_the_starter_config(console: ConsoleClient) -> None:
    console.env.paths.config_file.unlink()
    state = console.state()
    assert state["config_missing"] is True and "error" in state
    status, response = console.act("config/init")
    assert status == 200, response
    assert console.state()["config"]["default_project"] == "default"


def test_build_job_takes_the_cli_options(
    console: ConsoleClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[list[str]] = []

    class Fake:
        stdout = None

        def __init__(self, argv: list[str], **_: Any) -> None:
            started.append(argv)

        def wait(self) -> int:
            return 0

        def poll(self) -> int:
            return 0

    monkeypatch.setattr("jail.console.jobs.subprocess.Popen", Fake)
    console.server.console.jobs.start({"kind": "build", "pull": True, "no_cache": False})
    assert started[-1] == jail_argv("build", "--pull")
    with pytest.raises(JobError):
        console.server.console.jobs.start({"kind": "build", "pull": "yes"})


def test_job_output_streams_while_the_job_runs(
    console: ConsoleClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    release = tmp_path / "release"
    # A plain print, as jail's own commands do, then a wait like a long build step.
    script = (
        "import pathlib, time\n"
        "print('started')\n"
        f"while not pathlib.Path({str(release)!r}).exists(): time.sleep(0.05)\n"
    )
    monkeypatch.setattr("jail.console.jobs.jail_argv", lambda *_: [sys.executable, "-c", script])
    jobs = console.server.console.jobs
    job = jobs.get(jobs.start({"kind": "doctor"})["id"])
    try:
        deadline = time.monotonic() + 5
        data = b""
        while time.monotonic() < deadline and b"started" not in data:
            data += job.output(len(data), timeout=0.2).data
        assert b"started" in data
        assert job.info()["state"] == "running"
    finally:
        release.touch()
