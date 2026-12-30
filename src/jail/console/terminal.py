"""Server-owned PTYs for the console's embedded terminal.

Each terminal is a `jail` CLI process attached to a pseudoterminal. Output is
kept in a bounded replay buffer, so a browser can reconnect without losing
what happened while it was away. Input and resize travel over the HTTP API.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import os
import pty
import secrets
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jail.config import ConfigError, load_config
from jail.locks import project_in_use
from jail.mounts import MountError, resolve_mount
from jail.ops.sessions import session_by_id
from jail.paths import Environment
from jail.runs import new_run_id
from jail.sessions import SessionError, validate_name

BUFFER_LIMIT = 2 * 1024 * 1024
READ_SIZE = 65536
TARGETS = ("pi", "claude", "shell", "default")


class TerminalError(Exception):
    """A terminal request is invalid or cannot be started."""


@dataclass(frozen=True)
class Output:
    data: bytes
    offset: int
    reset: bool
    alive: bool
    start: int = 0


class OutputBuffer:
    """Bounded replay buffer: a reader resumes from its offset and waits for more.

    cond also guards the owner's state, so a reader wakes when the process ends.
    """

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self._chunks: deque[tuple[int, bytes]] = deque()
        self._start = 0
        self._end = 0

    def append(self, data: bytes) -> None:
        with self.cond:
            self._chunks.append((self._end, data))
            self._end += len(data)
            while self._end - self._start > BUFFER_LIMIT and self._chunks:
                start, chunk = self._chunks.popleft()
                self._start = start + len(chunk)
            self.cond.notify_all()

    def read(self, offset: int, alive: Callable[[], bool], timeout: float) -> Output:
        """What follows offset, waiting up to timeout for more while alive() holds."""
        with self.cond:
            target = max(offset, self._start)
            reset = offset < self._start
            if self._end == target and alive():
                self.cond.wait(timeout)
            parts: list[bytes] = []
            next_offset = target
            for start, chunk in self._chunks:
                chunk_end = start + len(chunk)
                if chunk_end <= target:
                    continue
                begin = target - start if target > start else 0
                parts.append(chunk[begin:])
                next_offset = chunk_end
            return Output(b"".join(parts), next_offset, reset, alive(), target)


def child_env(env: Environment) -> dict[str, str]:
    """The environment for a `jail` child process: the host's, with jail's home and HOME."""
    return {**env.host_env, "JAIL_HOME": str(env.paths.home), "HOME": str(env.host_home)}


def jail_argv(*args: str) -> list[str]:
    """The argv that runs the `jail` CLI, with args, in a child process.

    Python's -P (not jail's -P project flag) keeps the working directory off
    sys.path. Children start in project mounts the sandbox can write, and a
    jail.py or click.py planted there would otherwise run on the host.
    """
    return [sys.executable, "-P", "-m", "jail", *args]


class Terminal:
    def __init__(
        self,
        *,
        terminal_id: str,
        env: Environment,
        project: str,
        target: str,
        title: str,
        workdir: str,
        argv: list[str],
        run_id: str,
        cols: int,
        rows: int,
    ) -> None:
        self.id = terminal_id
        self.project = project
        self.target = target
        self.title = title
        self.workdir = workdir
        self.run_id = run_id
        self.created_at = time.time()
        self.cols = cols
        self.rows = rows
        self.state = "starting"
        self.exit_code: int | None = None
        self._buffer = OutputBuffer()
        self._cond = self._buffer.cond
        self._write_lock = threading.Lock()
        self._master: int | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._closed = False

        master, slave = pty.openpty()
        self._set_winsize(master, rows, cols)

        def controlling_terminal() -> None:
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        try:
            process = subprocess.Popen(
                argv,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=workdir,
                env={**child_env(env), "TERM": "xterm-256color", "COLORTERM": "truecolor"},
                close_fds=True,
                preexec_fn=controlling_terminal,
            )
        except OSError as exc:
            os.close(master)
            os.close(slave)
            raise TerminalError(f"could not start jail: {exc}") from None
        os.close(slave)
        self._master = master
        self._process = process
        self.state = "running"
        self._reader = threading.Thread(
            target=self._read_loop, name=f"term-{terminal_id}", daemon=True
        )
        self._reader.start()

    @staticmethod
    def _set_winsize(fd: int, rows: int, cols: int) -> None:
        with contextlib.suppress(OSError):
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def info(self) -> dict[str, Any]:
        with self._cond:
            state = self.state
            exit_code = self.exit_code
        return {
            "id": self.id,
            "project": self.project,
            "target": self.target,
            "title": self.title,
            "workdir": self.workdir,
            "run_id": self.run_id,
            "created_at": self.created_at,
            "state": state,
            "exit_code": exit_code,
            "cols": self.cols,
            "rows": self.rows,
        }

    def _alive(self) -> bool:
        return self.state in {"starting", "running"}

    def _read_loop(self) -> None:
        master = self._master
        process = self._process
        if master is None or process is None:
            return
        while not self._closed:
            try:
                ready, _, _ = select.select([master], [], [], 0.2)
            except OSError, ValueError:
                break
            if ready:
                try:
                    data = os.read(master, READ_SIZE)
                except OSError:
                    break
                if not data:
                    break
                self._buffer.append(data)
        code = process.wait()
        with self._cond:
            self.exit_code = code
            self.state = "exited" if code == 0 else "failed"
            self._cond.notify_all()
        with self._write_lock:
            with contextlib.suppress(OSError):
                os.close(master)
            self._master = None

    def output(self, offset: int, timeout: float = 15.0) -> Output:
        return self._buffer.read(offset, self._alive, timeout)

    def write(self, data: bytes) -> None:
        if not data:
            return
        with self._write_lock:
            master = self._master
            if master is None or self._closed or not self._alive():
                return
            view = memoryview(data)
            while view:
                try:
                    wrote = os.write(master, view)
                except OSError:
                    return
                view = view[wrote:]

    def resize(self, cols: int, rows: int) -> None:
        cols = max(20, min(500, cols))
        rows = max(5, min(300, rows))
        with self._write_lock:
            self.cols = cols
            self.rows = rows
            if self._master is not None:
                self._set_winsize(self._master, rows, cols)

    def close(self) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            self.state = "exited" if self.exit_code == 0 else self.state
            self._closed = True
            return
        # Ctrl+C gives the agent and docker CLI the same interrupt a terminal would.
        self.write(b"\x03")
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and process.poll() is None:
            time.sleep(0.05)
        if process.poll() is None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, sig)
                except ProcessLookupError:
                    break
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline and process.poll() is None:
                    time.sleep(0.05)
                if process.poll() is not None:
                    break
        # The reader closes the master when it sees this. Closing it here could give
        # its fd number to a new connection while the reader still selects on it.
        self._closed = True


class TerminalManager:
    def __init__(self, env: Environment) -> None:
        self.env = env
        self._lock = threading.Lock()
        self._terminals: dict[str, Terminal] = {}

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            terminals = list(self._terminals.values())
        return [terminal.info() for terminal in sorted(terminals, key=lambda t: t.created_at)]

    def get(self, terminal_id: str) -> Terminal:
        with self._lock:
            terminal = self._terminals.get(terminal_id)
        if terminal is None:
            raise TerminalError(f"no terminal {terminal_id!r}")
        return terminal

    def _plan(self, data: dict[str, Any]) -> dict[str, Any]:
        env = self.env
        config = load_config(env.paths.config_file)
        project_name = data.get("project")
        if not isinstance(project_name, str) or not project_name:
            raise TerminalError("project is required")
        try:
            project = config.project(project_name)
        except ConfigError as exc:
            raise TerminalError(str(exc)) from None
        target = data.get("target")
        if target not in TARGETS:
            raise TerminalError("target must be pi, claude, shell or default")
        if not project.mounts:
            raise TerminalError(
                f"project {project_name!r} has no persistent mounts; add a mount before launching"
            )
        raw_workdir = data.get("workdir")
        selected = None
        for mount in project.mounts:
            try:
                resolved = resolve_mount(mount, env.host_home, env.paths.home)
            except MountError as exc:
                raise TerminalError(str(exc)) from None
            if isinstance(raw_workdir, str) and raw_workdir:
                if str(resolved.path) == raw_workdir:
                    selected = resolved
            elif selected is None:
                selected = resolved
        if selected is None:
            raise TerminalError("choose one of the project's configured mounts")
        if not selected.path.is_dir():
            raise TerminalError(f"{selected.path} is not an existing directory")

        agent = (
            config.default_agent if target == "default" else (None if target == "shell" else target)
        )
        endpoint_raw = data.get("endpoint")
        endpoint = (
            endpoint_raw.strip() if isinstance(endpoint_raw, str) and endpoint_raw.strip() else None
        )
        if target == "shell" and endpoint is not None:
            raise TerminalError("endpoint is only for agent runs")
        if endpoint is not None and agent is not None:
            problem = config.endpoint_problem(agent, endpoint)
            if problem is not None:
                raise TerminalError(problem)

        session_id_raw = data.get("session_id")
        session_id = session_id_raw.strip() if isinstance(session_id_raw, str) else None
        session_name = data.get("session")
        if session_name is not None and not isinstance(session_name, str):
            raise TerminalError("session must be text")
        chosen_session = None
        if session_id:
            if agent is None:
                raise TerminalError("sessions are only for agent runs")
            try:
                chosen_session = session_by_id(env, project_name, agent, session_id)
            except SessionError as exc:
                raise TerminalError(str(exc)) from None
            session_mode = "id"
        else:
            session_mode = data.get("session_mode") or "new"
            if session_mode not in {"new", "continue", "named"}:
                raise TerminalError("session_mode must be new, continue or named")
            if session_mode == "named":
                if not isinstance(session_name, str) or not session_name:
                    raise TerminalError("session name is required")
                validate_name(session_name)
            if target == "shell" and session_mode != "new":
                raise TerminalError("sessions are only for agent runs")

        run_id = new_run_id()
        command = "run" if target == "default" else target
        argv = jail_argv(
            command, "-P", project_name, "--workdir", str(selected.path), "--run-id", run_id
        )
        if endpoint is not None:
            argv += ["--endpoint", endpoint]
        if target != "shell":
            if session_id:
                argv += ["--resume", session_id]
            elif session_mode == "named":
                argv += ["--session", str(session_name)]
            elif session_mode == "new":
                argv.append("--new-session")
            elif session_mode == "continue":
                argv.append("--continue")
        label = target if target != "default" else config.default_agent
        title = f"{project_name} · {label}"
        if session_mode == "named":
            title += f" · {session_name}"
        elif chosen_session is not None:
            title += f" · {chosen_session.id[:8]}"
        return {
            "project": project_name,
            "target": target,
            "title": title,
            "workdir": str(selected.path),
            "argv": argv,
            "run_id": run_id,
        }

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        plan = self._plan(data)
        cols = data.get("cols", 120)
        rows = data.get("rows", 32)
        if not isinstance(cols, int) or not isinstance(rows, int):
            cols, rows = 120, 32
        # The same lock every jail run holds, so a run started from a shell counts too.
        if project_in_use(self.env.paths.project_dir(plan["project"])):
            raise TerminalError(
                f"project {plan['project']!r} is already in use by another jail run; "
                "close it before opening another"
            )
        terminal_id = "term-" + secrets.token_hex(4)
        terminal = Terminal(
            terminal_id=terminal_id,
            env=self.env,
            project=plan["project"],
            target=plan["target"],
            title=plan["title"],
            workdir=plan["workdir"],
            argv=plan["argv"],
            run_id=plan["run_id"],
            cols=cols,
            rows=rows,
        )
        with self._lock:
            self._terminals[terminal_id] = terminal
        return terminal.info()

    def close(self, terminal_id: str) -> dict[str, Any]:
        terminal = self.get(terminal_id)
        terminal.close()
        with self._lock:
            self._terminals.pop(terminal_id, None)
        return terminal.info()

    def close_all(self) -> None:
        with self._lock:
            terminals = list(self._terminals.values())
        for terminal in terminals:
            terminal.close()


def decode_input(value: object) -> bytes:
    if not isinstance(value, str):
        raise TerminalError("input must be base64 text")
    try:
        return base64.b64decode(value, validate=True)
    except ValueError:
        raise TerminalError("input is not valid base64") from None


def encode_output(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")
