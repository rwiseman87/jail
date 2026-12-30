"""Long-running console jobs: `jail doctor` and `jail build`, streamed to the browser."""

from __future__ import annotations

import os
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from jail.console.terminal import Output, OutputBuffer, child_env, jail_argv
from jail.paths import Environment

KINDS = ("doctor", "build")


class JobError(Exception):
    """A job request is invalid."""


@dataclass
class Job:
    id: str
    kind: str
    project: str | None
    created_at: float
    state: str = "running"
    exit_code: int | None = None
    _buffer: OutputBuffer = field(default_factory=OutputBuffer, init=False, repr=False)

    def info(self) -> dict[str, Any]:
        with self._buffer.cond:
            state, code = self.state, self.exit_code
        return {
            "id": self.id,
            "kind": self.kind,
            "project": self.project,
            "created_at": self.created_at,
            "state": state,
            "exit_code": code,
        }

    def output(self, offset: int, timeout: float = 15.0) -> Output:
        return self._buffer.read(offset, lambda: self.state == "running", timeout)


class JobManager:
    def __init__(self, env: Environment) -> None:
        self.env = env
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = list(self._jobs.values())
        return [job.info() for job in sorted(jobs, key=lambda item: item.created_at, reverse=True)]

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise JobError(f"no job {job_id!r}")
        return job

    def start(self, data: dict[str, Any]) -> dict[str, Any]:
        kind = data.get("kind")
        if kind not in KINDS:
            raise JobError("kind must be doctor or build")
        project = data.get("project") if isinstance(data.get("project"), str) else None
        argv = jail_argv(kind)
        if kind == "doctor" and project:
            argv += ["-P", project]
        if kind == "build":
            # The same options as `jail build`.
            for key, flag in (("no_cache", "--no-cache"), ("pull", "--pull")):
                value = data.get(key, False)
                if not isinstance(value, bool):
                    raise JobError(f"{key} must be true or false")
                if value:
                    argv.append(flag)
        job = Job(
            id="job-" + secrets.token_hex(4),
            kind=kind,
            project=project,
            created_at=time.time(),
        )
        try:
            process = subprocess.Popen(
                argv,
                cwd=str(self.env.cwd),
                # Unbuffered: writing to a pipe, the child holds output until its buffer fills.
                env={**child_env(self.env), "PYTHONUNBUFFERED": "1"},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as exc:
            raise JobError(f"could not start {kind}: {exc}") from None

        def read() -> None:
            if process.stdout is None:
                return
            while True:
                # os.read returns what has arrived; stdout.read waits for all 4096 bytes.
                data = os.read(process.stdout.fileno(), 4096)
                if not data:
                    break
                job._buffer.append(data)
            code = process.wait()
            with job._buffer.cond:
                job.exit_code = code
                job.state = "exited" if code == 0 else "failed"
                job._buffer.cond.notify_all()

        threading.Thread(target=read, name=f"job-{job.id}", daemon=True).start()
        with self._lock:
            self._jobs[job.id] = job
        return job.info()
