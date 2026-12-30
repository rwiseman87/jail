from __future__ import annotations

from pathlib import Path

from jail.config import Resources
from jail.docker import (
    LABEL_CONTEXT_HASH,
    LABEL_GID,
    LABEL_UID,
    RunPlan,
    build_run_argv,
    context_hash,
    image_problems,
)
from jail.mounts import ResolvedMount

PLAN = RunPlan(
    image="jail:latest",
    project="default",
    agent="pi",
    project_home=Path("/state/projects/default/home"),
    uv_volume="jail-0123abcd-default-uv",
    mounts=(
        ResolvedMount(path=Path("/Users/me/code"), readonly=False),
        ResolvedMount(path=Path("/Users/me/notes"), readonly=True),
    ),
    workdir=Path("/Users/me/code"),
    uid=501,
    gid=20,
    resources=Resources(),
    network_mode="open",
    env_names=("UNSLOTH_API_KEY",),
    env_literals=(("GIT_AUTHOR_NAME", "Me"),),
    tty=False,
    command=("pi", "--version"),
    name_suffix="abc123",
    skills_dir=Path("/state/skills"),
    context_file=Path("/state/projects/default/context.md"),
)


def test_run_argv_golden() -> None:
    """The hardening flags, the mounts, and keys passed by name only."""
    assert build_run_argv(PLAN) == [
        "docker", "run", "--rm", "--init", "--interactive",
        "--name", "jail-default-abc123",
        "--label", "jail.project=default",
        "--label", "jail.agent=pi",
        "--hostname", "jail-default",
        "--user", "501:20",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges=true",
        "--read-only",
        "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=1g",
        "--pids-limit", "512",
        "--memory", "8g",
        "--cpus", "4",
        "--add-host", "host.docker.internal:host-gateway",
        "--mount", "type=bind,src=/state/projects/default/home,dst=/home/jail",
        "--mount", "type=volume,src=jail-0123abcd-default-uv,dst=/opt/uv",
        "--mount", "type=bind,src=/state/skills,dst=/home/jail/.agents/skills,readonly",
        "--mount",
        "type=bind,src=/state/projects/default/context.md,dst=/home/jail/.jail/context.md,readonly",
        "--mount", "type=bind,src=/Users/me/code,dst=/Users/me/code",
        "--mount", "type=bind,src=/Users/me/notes,dst=/Users/me/notes,readonly",
        "--workdir", "/Users/me/code",
        "--env", "HOME=/home/jail",
        "--env", "TERM",
        "--env", "COLORTERM",
        "--env", "UNSLOTH_API_KEY",
        "--env", "GIT_AUTHOR_NAME=Me",
        "jail:latest", "pi", "--version",
    ]  # fmt: skip


def test_stale_images_are_detected() -> None:
    files = {"Dockerfile": b"FROM x", "package-lock.json": b"{}"}
    fingerprint = context_hash(files, [], 501, 20)
    assert fingerprint != context_hash({**files, "Dockerfile": b"FROM y"}, [], 501, 20)
    assert fingerprint != context_hash(files, ["make"], 501, 20)
    good = {LABEL_UID: "501", LABEL_GID: "20", LABEL_CONTEXT_HASH: fingerprint}
    assert image_problems(good, fingerprint, 501, 20) == []
    assert image_problems(None, fingerprint, 501, 20) == ["image not found"]
    assert len(image_problems({**good, LABEL_UID: "1000"}, "other", 501, 20)) == 2
