"""`jail doctor`: generic checks, then each agent's own (`AgentSpec.doctor`)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import click

from jail.agents import REGISTRY, image_file_names, specs
from jail.agents.base import (
    Check,
    DoctorContext,
    ModelLister,
    is_host_local,
    served_models,
    served_models_check,
)
from jail.catalog import hidden_skills, unshared_skills
from jail.cli import common
from jail.config import Config, Project
from jail.docker import (
    RunPlan,
    build_run_argv,
    container_name,
    context_hash,
    docker_available,
    http_status_command,
    image_labels,
    image_problems,
    kill_container,
    new_name_suffix,
    read_image_files,
    run_captured,
    uv_volume_name,
)
from jail.mcp import McpError, load_project_definition, without_unset
from jail.mounts import MountError, outside_shared_roots, resolve_mount
from jail.paths import Environment

PROBE_TIMEOUT_SECONDS = 60
# Lists models with the key from the variable named in $1 (if set): the value
# reaches the container by name and curl on stdin, never a command line.
LIST_MODELS_SCRIPT = (
    'key=$(printenv "$1" 2>/dev/null || true); '
    'if [ -z "$key" ]; then exec curl -fsS --max-time 10 "$2"; fi; '
    'printf "Authorization: Bearer %s\\n" "$key" | curl -fsS --max-time 10 -H @- "$2"'
)


def _in_sandbox(
    env: Environment,
    config: Config,
    project_name: str,
    project: Project,
    command: tuple[str, ...],
    env_names: tuple[str, ...] = (),
) -> subprocess.CompletedProcess[str]:
    """Run a command in a throwaway container of the project, with no mounts."""
    plan = RunPlan(
        image=config.image,
        project=project_name,
        agent=None,
        project_home=env.paths.project_home(project_name),
        uv_volume=uv_volume_name(env.paths.home, project_name),
        mounts=(),
        workdir=Path("/tmp"),  # noqa: S108
        uid=env.uid,
        gid=env.gid,
        resources=project.resources,
        network_mode=config.network.mode,
        env_names=env_names,
        env_literals=(),
        tty=False,
        command=command,
        name_suffix=new_name_suffix(),
        skills_dir=None,
    )
    argv = build_run_argv(plan)
    try:
        return run_captured(argv, env.host_env, PROBE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        # Killing the docker CLI does not stop its container.
        if not kill_container(container_name(plan)):
            click.echo(f"warning: could not stop container {container_name(plan)}", err=True)
        return subprocess.CompletedProcess(argv, 124, "", "timed out")


def _probe_reachability(
    env: Environment, config: Config, project_name: str, project: Project, url: str
) -> str:
    """HTTP status for url as seen from a sandbox container ("000" if unreachable)."""
    result = _in_sandbox(env, config, project_name, project, http_status_command(url))
    return result.stdout.strip() or "000"


def _list_models(
    env: Environment,
    config: Config,
    project_name: str,
    project: Project,
    url: str,
    key_var: str | None,
) -> list[str] | None:
    """The models an OpenAI-style /models URL serves, as seen from the sandbox."""
    command = ("sh", "-c", LIST_MODELS_SCRIPT, "sh", key_var or "", url)
    env_names = (key_var,) if key_var else ()
    result = _in_sandbox(env, config, project_name, project, command, env_names)
    if result.returncode != 0:
        return None
    try:
        return served_models(json.loads(result.stdout))
    except ValueError:
        return None


def _check_image(env: Environment, config: Config) -> tuple[list[Check], bool]:
    fingerprint = context_hash(
        read_image_files(image_file_names()), config.image_build.extra_packages, env.uid, env.gid
    )
    labels = image_labels(config.image)
    problems = image_problems(labels, fingerprint, env.uid, env.gid)
    if problems or labels is None:
        return [("FAIL", f"image {config.image}: {'; '.join(problems)}")], False
    versions = ", ".join(f"{spec.label} {labels.get(spec.version_label)}" for spec in specs())
    return [("OK", f"image {config.image}, {versions}")], True


def _check_mounts(env: Environment, project: Project) -> list[Check]:
    results: list[Check] = []
    for mount in project.mounts:
        try:
            item = resolve_mount(mount, env.host_home, env.paths.home)
        except MountError as exc:
            results.append(("FAIL", f"mount {mount.path}: {exc}"))
            continue
        if outside_shared_roots(item):
            results.append(("WARN", f"mount {item.path} is outside Docker Desktop's shared dirs"))
        else:
            mode = "ro" if item.readonly else "rw"
            results.append(("OK", f"mount {mode} {item.path}"))
    if not project.mounts:
        results.append(("OK", "no configured mounts; `jail run` mounts the current dir"))
    return results


def _check_pass_env(env: Environment, project: Project) -> list[Check]:
    results: list[Check] = []
    lists = [("pass_env", project.pass_env)]
    lists += [(f"{spec.name}.pass_env", project.agent_pass_env(spec.name)) for spec in specs()]
    for label, names in lists:
        for var in names:
            if env.host_env.get(var):
                results.append(("OK", f"{label} {var} is set"))
            else:
                results.append(("FAIL", f"{label} {var} is not set"))
    return results


def _check_endpoints(
    env: Environment, config: Config, project: Project, lister: ModelLister | None
) -> list[Check]:
    """Every endpoint: what it serves, as seen from the sandbox, with its key."""
    results: list[Check] = []
    for endpoint_name, endpoint in config.endpoints.items():
        users = [s.label for s in specs() if project.endpoint_for(s.name) == endpoint_name]
        label = f"endpoint {endpoint_name}" + (f" ({', '.join(users)})" if users else "")
        if is_host_local(endpoint.base):
            results.append(
                (
                    "FAIL",
                    f"{label}: {endpoint.url} points at the container itself; "
                    "use host.docker.internal for servers on this Mac",
                )
            )
            continue
        if endpoint.key is not None and not env.host_env.get(endpoint.key):
            # Only an endpoint an agent starts on stops a launch; pi leaves out the rest.
            if users:
                results.append(("FAIL", f"{label}: {endpoint.key} is not set"))
            else:
                note = f"{label}: {endpoint.key} not set; launches leave it out"
                results.append(("WARN", note))
            continue
        url = f"{endpoint.base}/v1/models"
        results.append(served_models_check(label, url, endpoint.key, lister))
    return results


def _check_mcp(env: Environment, name: str) -> list[Check]:
    try:
        definition = load_project_definition(env.paths, name)
    except McpError as exc:
        return [("FAIL", str(exc))]
    results: list[Check] = []
    for spec in specs():
        problem = spec.mcp_problem(env.paths, name, definition)
        if problem is not None:
            results.append(("FAIL", str(problem)))
    if definition is None:
        if not results:
            results.append(("OK", "no MCP servers (`jail mcp add` to add one)"))
        return results
    _, skipped = without_unset(definition, env.host_env)
    for server_name, missing in skipped.items():
        unset = ", ".join(missing)
        results.append(("WARN", f"mcp {server_name}: {unset} not set; launches leave it out"))
    for spec in specs():
        servers = definition.servers_for(spec.name)
        results.append(("OK", f"mcp: {len(servers)} server(s) for {spec.label}"))
    return results


def _check_skills(env: Environment, name: str) -> list[Check]:
    results: list[Check] = []
    for spec in specs():
        if spec.shared_skills_link is None:
            continue
        link = env.paths.project_home(name) / spec.shared_skills_link
        if link.exists() and not link.is_symlink():
            results.append(
                (
                    "WARN",
                    f"{link} is a directory, not the link to ~/.agents/skills; "
                    f"{spec.label} does not see the shared skills",
                )
            )
    shared = env.paths.skills_dir
    for skill, agent in unshared_skills(env.paths, name):
        label = REGISTRY[agent].label
        results.append(("WARN", f"skill {skill} loads in {label} only; move it to {shared}"))
    home_skills = env.paths.shared_skills_dir(name)
    for skill in hidden_skills(env.paths, name):
        results.append(
            ("WARN", f"skill {skill} in {home_skills} is hidden by {shared}; move it there")
        )
    return results


@click.command()
@common.project_option
@click.pass_obj
def doctor(env: Environment, project_name: str | None) -> None:
    """Check Docker, the image, mounts, keys, endpoints, each agent's config, MCP and skills."""
    config = common.load(env)
    name, project = common.resolve_project(env, config, project_name)
    results: list[Check] = [("OK", f"config {env.paths.config_file}, project {name}")]

    daemon = docker_available()
    results.append(("OK", "docker daemon reachable") if daemon else ("FAIL", "docker daemon"))
    image_ok = False
    if daemon:
        image_results, image_ok = _check_image(env, config)
        results.extend(image_results)
    results.extend(_check_mounts(env, project))
    results.extend(_check_pass_env(env, project))

    def probe(url: str) -> str:
        return _probe_reachability(env, config, name, project, url)

    def list_models(url: str, key_var: str | None) -> list[str] | None:
        return _list_models(env, config, name, project, url, key_var)

    sandbox_usable = daemon and image_ok
    if sandbox_usable:
        # The probes mount the project home, which a project added by hand lacks.
        common.create_project_state(env, name)
    for spec in specs():
        # What a launch forwards: pass_env, plus the keys of the agent's endpoints.
        selected = project.endpoint_for(spec.name)
        offered, unset = common.agent_endpoints(config, spec, selected, env.host_env)
        keys = [config.endpoints[n].key for n in [*offered, *unset]]
        context = DoctorContext(
            env=env,
            project_name=name,
            project=project,
            forwarded=[*project.pass_env_for(spec.name), *(k for k in keys if k)],
            probe=probe if sandbox_usable else None,
            list_models=list_models if sandbox_usable else None,
            endpoint=selected,
            endpoints=config.endpoints,
        )
        results.extend(spec.doctor(context))
    results.extend(_check_endpoints(env, config, project, list_models if sandbox_usable else None))
    results.extend(_check_mcp(env, name))
    results.extend(_check_skills(env, name))

    for status, message in results:
        click.echo(f"[{status:<4}] {message}")
    if any(status == "FAIL" for status, _ in results):
        sys.exit(1)


COMMANDS: tuple[click.Command, ...] = (doctor,)
