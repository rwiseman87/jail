"""Build docker argv for build/run, check the image, and hand off to docker.

Nothing here knows about particular agents: their commands, image files and
version labels come from `jail.agents`.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Literal

from jail.config import Agent, Resources
from jail.mounts import ResolvedMount
from jail.paths import CONTAINER_HOME, CONTEXT_TARGET, SKILLS_TARGET

DOCKER = "docker"
# uv state (managed Pythons, cache, tools) lives on a per-project named volume:
# the project home is case-insensitive APFS, which breaks Python archives.
UV_VOLUME_TARGET = "/opt/uv"
TERMINAL_ENV = ("TERM", "COLORTERM")
TMPFS_OPTIONS = "/tmp:rw,exec,nosuid,nodev,size=1g"  # noqa: S108 - container tmpfs

LABEL_PROJECT = "jail.project"
LABEL_UID = "jail.uid"
LABEL_GID = "jail.gid"
LABEL_AGENT = "jail.agent"
LABEL_CONTEXT_HASH = "jail.context-hash"


class DockerError(Exception):
    """Docker is unavailable, the image is missing or stale, or a docker command failed."""


@dataclass(frozen=True)
class RunPlan:
    """Everything needed to build a `docker run` argv. Contains no secret values."""

    image: str
    project: str
    agent: Agent | None  # None for `jail shell` and doctor probes
    project_home: Path
    uv_volume: str
    mounts: tuple[ResolvedMount, ...]
    workdir: Path
    uid: int
    gid: int
    resources: Resources
    network_mode: Literal["open"]
    env_names: tuple[str, ...]
    env_literals: tuple[tuple[str, str], ...]
    tty: bool
    command: tuple[str, ...]
    name_suffix: str
    # The shared skills dir, mounted read-only at SKILLS_TARGET; None for doctor probes.
    skills_dir: Path | None
    # Identifier shared with the local run record and the container's jail.run label.
    run_id: str = ""
    # True for real runs: keep the container after exit long enough to capture its logs.
    recorded: bool = False
    # The project's context bundle, mounted read-only at CONTEXT_TARGET; None for probes.
    context_file: Path | None = None


def new_name_suffix() -> str:
    return secrets.token_hex(3)


def container_name(plan: RunPlan) -> str:
    return f"jail-{plan.project}-{plan.name_suffix}"


def uv_volume_name(jail_home: Path, project: str) -> str:
    """Per-project uv volume, namespaced by JAIL_HOME so separate setups never share one."""
    digest = hashlib.sha256(str(jail_home).encode()).hexdigest()[:8]
    return f"jail-{digest}-{project}-uv"


def network_args(mode: Literal["open"]) -> list[str]:
    """Network flags for the given mode. Open egress; host loopback via the alias."""
    match mode:
        case "open":
            return ["--add-host", "host.docker.internal:host-gateway"]


def bind_mount_arg(source: Path, target: Path | str, readonly: bool) -> str:
    arg = f"type=bind,src={source},dst={target}"
    return f"{arg},readonly" if readonly else arg


def build_run_argv(plan: RunPlan) -> list[str]:
    """`docker run` argv. Env values for `env_names` come from the docker process env."""
    argv = [DOCKER, "run"]
    if not plan.recorded:
        argv.append("--rm")
    argv += ["--init", "--interactive"]
    if plan.tty:
        argv.append("--tty")
    argv += [
        "--name", container_name(plan),
        "--label", f"{LABEL_PROJECT}={plan.project}",
        "--label", f"{LABEL_AGENT}={plan.agent or 'shell'}",
        *(["--label", f"jail.run={plan.run_id}"] if plan.recorded else []),
        # Hostnames may not contain "_"; container and volume names may.
        "--hostname", "jail-" + plan.project.replace("_", "-"),
        "--user", f"{plan.uid}:{plan.gid}",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges=true",
        "--read-only",
        "--tmpfs", TMPFS_OPTIONS,
        "--pids-limit", str(plan.resources.pids),
        "--memory", plan.resources.memory,
        "--cpus", f"{plan.resources.cpus:g}",
        *network_args(plan.network_mode),
        "--mount", bind_mount_arg(plan.project_home, CONTAINER_HOME, readonly=False),
        "--mount", f"type=volume,src={plan.uv_volume},dst={UV_VOLUME_TARGET}",
    ]  # fmt: skip
    if plan.skills_dir is not None:
        # Read-only: an agent must not change skills that every project loads.
        argv += ["--mount", bind_mount_arg(plan.skills_dir, SKILLS_TARGET, readonly=True)]
    if plan.context_file is not None:
        # Read-only: an agent must not change the brief and notes later runs read.
        argv += ["--mount", bind_mount_arg(plan.context_file, CONTEXT_TARGET, readonly=True)]
    for mount in plan.mounts:
        argv += ["--mount", bind_mount_arg(mount.path, mount.path, mount.readonly)]
    argv += ["--workdir", str(plan.workdir), "--env", f"HOME={CONTAINER_HOME}"]
    for name in (*TERMINAL_ENV, *plan.env_names):
        argv += ["--env", name]
    for name, value in plan.env_literals:
        argv += ["--env", f"{name}={value}"]
    argv += [plan.image, *plan.command]
    return argv


def http_status_command(url: str) -> tuple[str, ...]:
    """Container command that prints the HTTP status for url (000 if unreachable)."""
    return ("curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "10", url)


def image_context() -> Traversable:
    return files("jail") / "image"


def read_image_files(names: Sequence[str]) -> dict[str, bytes]:
    """The named files from the image build context."""
    context = image_context()
    return {name: (context / name).read_bytes() for name in names}


def context_hash(
    image_files: Mapping[str, bytes], extra_packages: Sequence[str], uid: int, gid: int
) -> str:
    """Fingerprint of everything that changes the built image."""
    digest = hashlib.sha256()
    for name in sorted(image_files):
        digest.update(name.encode() + b"\0" + image_files[name] + b"\0")
    digest.update(" ".join(extra_packages).encode())
    digest.update(f"\0{uid}:{gid}".encode())
    return digest.hexdigest()[:16]


def build_build_argv(
    *,
    tag: str,
    context_dir: Path,
    uid: int,
    gid: int,
    extra_packages: Sequence[str],
    labels: Mapping[str, str],
    fingerprint: str,
    no_cache: bool,
    pull: bool,
) -> list[str]:
    """`docker build` argv. labels holds extra image labels, such as agent versions."""
    argv = [
        DOCKER, "build", "--tag", tag,
        "--build-arg", f"UID={uid}",
        "--build-arg", f"GID={gid}",
        "--build-arg", f"EXTRA_PACKAGES={' '.join(extra_packages)}",
        "--label", f"{LABEL_UID}={uid}",
        "--label", f"{LABEL_GID}={gid}",
    ]  # fmt: skip
    for key, value in labels.items():
        argv += ["--label", f"{key}={value}"]
    argv += ["--label", f"{LABEL_CONTEXT_HASH}={fingerprint}"]
    if no_cache:
        argv.append("--no-cache")
    if pull:
        argv.append("--pull")
    argv.append(str(context_dir))
    return argv


def docker_available() -> bool:
    try:
        result = subprocess.run(
            [DOCKER, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except FileNotFoundError, subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def image_labels(image: str) -> dict[str, str] | None:
    """Labels of a local image, or None if it does not exist."""
    result = subprocess.run(
        [DOCKER, "image", "inspect", "--format", "{{json .Config.Labels}}", image],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    labels = json.loads(result.stdout or "null") or {}
    return {str(key): str(value) for key, value in labels.items()}


def image_problems(
    labels: Mapping[str, str] | None, fingerprint: str, uid: int, gid: int
) -> list[str]:
    if labels is None:
        return ["image not found"]
    problems: list[str] = []
    built_for = f"{labels.get(LABEL_UID)}:{labels.get(LABEL_GID)}"
    if built_for != f"{uid}:{gid}":
        problems.append(f"image was built for uid:gid {built_for}, you are {uid}:{gid}")
    if labels.get(LABEL_CONTEXT_HASH) != fingerprint:
        problems.append("image is older than the Dockerfile, lockfile or extra_packages")
    return problems


def remove_volume(name: str) -> bool:
    """Remove a named volume if it exists. Returns False if docker is missing or refused."""
    try:
        result = subprocess.run(
            [DOCKER, "volume", "rm", "--force", name], capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return False
    return result.returncode == 0


def run_captured(
    argv: Sequence[str], env: Mapping[str, str], timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv), env=dict(env), capture_output=True, text=True, check=False, timeout=timeout
    )


def kill_container(name: str) -> bool:
    """Kill a container whose docker CLI is gone (a --rm container is then removed too)."""
    try:
        result = subprocess.run(
            [DOCKER, "kill", name], capture_output=True, text=True, check=False, timeout=30
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def exec_docker(argv: Sequence[str], env: Mapping[str, str]) -> int:
    """Run docker attached to this terminal and return its exit code.

    Docker keeps the container after exit so jail can capture its logs; the
    caller removes it afterwards. Jail stays in front to record the outcome.
    """
    try:
        return subprocess.run(list(argv), env=dict(env), check=False).returncode
    except KeyboardInterrupt:
        return 130


def list_containers() -> list[dict[str, str]]:
    """Running containers that jail started, from their Docker labels."""
    result = subprocess.run(
        [
            DOCKER,
            "ps",
            "--filter",
            "label=jail.project",
            "--format",
            "{{json .}}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise DockerError(result.stderr.strip() or "docker ps failed")
    containers: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            containers.append({str(k): str(v) for k, v in item.items()})
    return containers


def container_logs(name: str) -> str:
    """Combined stdout/stderr of a container; empty if it cannot be read."""
    result = subprocess.run(
        [DOCKER, "logs", name],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return ""
    return result.stdout + result.stderr


def remove_container(name: str) -> bool:
    """Force-remove a container by name. False if docker is unavailable."""
    try:
        result = subprocess.run(
            [DOCKER, "rm", "--force", name],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except FileNotFoundError, subprocess.TimeoutExpired:
        return False
    return result.returncode == 0
