"""Launch commands: one per agent (`jail pi`, `jail claude`), `jail run` and `jail shell`.

`exec_docker` and `_preflight` are looked up in this module at call time, so
tests replace them here.
"""

from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

import click

from jail.agents import REGISTRY, specs
from jail.agents.base import AgentSpec, LaunchContext
from jail.cli import common
from jail.cli.manage import run_wizard
from jail.config import (
    ACCOUNT_ENDPOINT,
    AGENTS,
    Config,
    ConfigError,
    Endpoint,
    Mount,
    Project,
    is_reserved_env,
)
from jail.context import write_context
from jail.docker import (
    DockerError,
    RunPlan,
    build_run_argv,
    container_logs,
    container_name,
    docker_available,
    exec_docker,
    new_name_suffix,
    remove_container,
    uv_volume_name,
)
from jail.hostenv import MissingEnvError, resolve_pass_env
from jail.interactive import (
    NEW_PROJECT,
    Prompter,
    choose_project,
    choose_session,
    choose_start_mount,
)
from jail.locks import ProjectLockError, project_lock
from jail.mcp import Definition, UnmanagedMcpError, load_project_definition, without_unset
from jail.mounts import (
    MountError,
    ResolvedMount,
    is_covered,
    parse_mount_option,
    plan_start,
    resolve_mount,
    resolve_mounts,
)
from jail.ops.image import image_status
from jail.ops.mcp import import_definition
from jail.ops.projects import add_project_mount, create_project_state
from jail.ops.sessions import bind_session_name, named_session, session_by_id
from jail.paths import Environment
from jail.runs import RunRecord, new_run_id, save_run, write_run_log
from jail.sessions import SessionError, SessionInfo, now_iso, validate_name

# `jail run` and bare `jail`: the config's default_agent.
DEFAULT_AGENT: Literal["default"] = "default"


def _preflight(env: Environment, config: Config) -> None:
    if not docker_available():
        raise DockerError("cannot reach the Docker daemon; is Docker Desktop running?")
    _, problems = image_status(env, config)
    if problems:
        raise DockerError(f"{config.image}: {'; '.join(problems)}; run `jail build`")


def _choose_project_interactively(env: Environment, prompter: Prompter) -> str:
    """Pick (or create) a project, creating the config first if there is none."""
    if not env.paths.config_file.exists():
        if not prompter.confirm(f"No jail config at {env.paths.config_file}. Create one?", True):
            raise click.Abort()
        common.init_config(env)
    config = common.load(env)
    choice = choose_project(prompter, config)
    return run_wizard(env, prompter) if choice == NEW_PROJECT else choice


def _plan_mounts(
    env: Environment,
    name: str,
    project: Project,
    extra_mounts: Sequence[str],
    start: Path,
    prompter: Prompter | None,
    explicit: bool,
) -> tuple[list[ResolvedMount], Path, str | None]:
    """Mounts and start dir for a run. Interactive runs ask about an unmounted start dir.

    explicit: start came from --workdir, so it is never swapped for another dir.
    """
    start = Path(os.path.realpath(start))  # --workdir may be relative
    configured = resolve_mounts(
        [*project.mounts, *(parse_mount_option(value) for value in extra_mounts)],
        env.host_home,
        env.paths.home,
    )
    mode: Literal["rw", "ro"] = "rw"
    if prompter is not None and not is_covered(start, configured):
        first = configured[0].path if configured else None
        try:
            resolve_mount(Mount(path=str(start)), env.host_home, env.paths.home)
            answer = choose_start_mount(prompter, start, first)
        except MountError as exc:
            if first is None or explicit:
                raise
            prompter.note(f"{start} can't be mounted ({exc}); starting in {first}")
            answer = "skip"
        if answer == "skip" and first is not None:
            start = first
        elif answer == "ro":
            mode = "ro"
        elif answer == "add":
            mount = add_project_mount(env, name, str(start))
            configured.append(resolve_mount(mount, env.host_home, env.paths.home))
    return plan_start(configured, start, env.host_home, env.paths.home, mode)


def _load_mcp_definition(
    env: Environment, name: str, prompter: Prompter | None, dry_run: bool
) -> Definition | None:
    """The shared MCP servers plus the project's own, offering to import an agent's
    unmanaged MCP file into the project's first."""
    definition = load_project_definition(env.paths, name)
    if dry_run:
        return definition
    for spec in specs():
        problem = spec.mcp_problem(env.paths, name, definition)
        if problem is None:
            continue
        source = spec.mcp_file(env.paths, name)
        # Anything but a file jail never wrote stops the launch now, before any question.
        if not isinstance(problem, UnmanagedMcpError) or source is None:
            raise problem
        question = (
            f"{source} is not managed by jail yet. Import its servers into this project's "
            "MCP definition, so every agent gets them?"
        )
        if prompter is None or not prompter.confirm(question, True):
            raise problem
        imported, target = import_definition(env, spec, source, replace=False, project=name)
        click.echo(f"imported {imported} MCP server(s) into {target}")
        definition = load_project_definition(env.paths, name)
    return definition


def _launch(
    env: Environment,
    *,
    project_name: str | None,
    extra_mounts: Sequence[str],
    workdir: Path | None,
    dry_run: bool,
    agent: AgentSpec | Literal["default"] | None,
    agent_args: Sequence[str],
    prompter: Prompter | None,
    endpoint: str | None = None,
    session_name: str | None = None,
    new_session: bool = False,
    run_id: str | None = None,
    resume_id: str | None = None,
    continue_session: bool = False,
) -> None:
    """Start the sandbox running an agent, or bash when agent is None (`jail shell`)."""
    if prompter is not None and project_name is None and env.project_override is None:
        project_name = _choose_project_interactively(env, prompter)
    config = common.load(env)
    name, project = common.resolve_project(env, project_name, config)
    spec = REGISTRY[config.default_agent] if agent == DEFAULT_AGENT else agent
    definition = _load_mcp_definition(env, name, prompter, dry_run)
    if definition is not None:
        definition, skipped = without_unset(definition, env.host_env)
        for server_name, missing in skipped.items():
            click.echo(
                f"jail: leaving out MCP server {server_name}: {', '.join(missing)} not set",
                err=True,
            )
    mounts, start_dir, notice = _plan_mounts(
        env, name, project, extra_mounts, workdir or env.cwd, prompter, workdir is not None
    )
    run_agent = spec.name if spec is not None else None
    if run_agent is not None and endpoint is not None:
        problem = config.endpoint_problem(run_agent, endpoint)
        if problem is not None:
            raise ConfigError(f"--endpoint: {problem}")
    # Each agent's endpoints are written on every launch, so `jail shell` sees them too.
    run_endpoint = ACCOUNT_ENDPOINT
    endpoint_files: list[tuple[AgentSpec, dict[str, Endpoint], str]] = []
    endpoint_keys: set[str] = set()
    left_out: dict[str, str | None] = {}
    for each in specs():
        runs = run_agent is None or each.name == run_agent
        override = endpoint if each.name == run_agent else None
        selected = override or project.endpoint_for(each.name)
        offered, unset = common.agent_endpoints(config, each, selected, env.host_env)
        if each.name == run_agent:
            run_endpoint = selected
            if selected in unset:
                key = config.endpoints[selected].key
                raise MissingEnvError(
                    f"unset host environment variables (endpoint {selected}): {key}"
                )
        if runs:
            endpoint_keys |= {e.key for e in offered.values() if e.key}
            left_out |= {n: config.endpoints[n].key for n in unset}
        endpoint_files.append((each, offered, selected))
    for left, key in left_out.items():
        click.echo(f"jail: leaving out endpoint {left}: {key} not set", err=True)
    session_flags = [
        flag
        for flag, given in (
            ("--session", session_name is not None),
            ("--new-session", new_session),
            ("--resume", resume_id is not None),
            ("--continue", continue_session),
        )
        if given
    ]
    if len(session_flags) > 1:
        raise SessionError(f"{' and '.join(session_flags)} cannot be used together")
    if session_flags and spec is None:
        raise SessionError(f"{session_flags[0]} is only for an agent run")
    # With --session: the session the name points to, or None to bind it after the run.
    named: SessionInfo | None = None
    before_ids: set[str] = set()
    if session_name is not None and spec is not None:
        validate_name(session_name)
        named = named_session(env, name, session_name, spec.name)
        before_ids = {s.id for s in spec.sessions(env.paths, name)}
    if spec is None:
        command: tuple[str, ...] = ("bash",)
    else:
        context = LaunchContext(env, name, project, definition, run_endpoint)
        if named is not None:
            session_args: tuple[str, ...] = spec.resume_session_args(context, named)
        elif resume_id is not None:
            resumed = session_by_id(env, name, spec.name, resume_id)
            session_args = spec.resume_session_args(context, resumed)
        elif continue_session:
            session_args = spec.session_args("continue")
        else:
            ask_session = (
                prompter is not None
                and session_name is None
                and not new_session
                and not agent_args
                and spec.has_sessions(env.paths, name, start_dir)
            )
            session_args = (
                spec.session_args(choose_session(prompter)) if ask_session and prompter else ()
            )
        command = spec.command(context, [*session_args, *agent_args])
    pass_values = resolve_pass_env(project.pass_env_for(run_agent), env.host_env)
    # The keys this run's endpoints and MCP servers reference, forwarded by name
    # like pass_env. `jail shell` gets every agent's, so both can be started by hand.
    agents = AGENTS if run_agent is None else (run_agent,)
    extra_vars = set(endpoint_keys)
    if definition is not None:
        extra_vars |= {v for a in agents for v in definition.env_vars_for(a)}
    extra_names = sorted(v for v in extra_vars - set(pass_values) if not is_reserved_env(v))
    run_id = run_id or new_run_id()
    plan = RunPlan(
        image=config.image,
        project=name,
        agent=run_agent,
        project_home=env.paths.project_home(name),
        uv_volume=uv_volume_name(env.paths.home, name),
        mounts=tuple(mounts),
        workdir=start_dir,
        uid=env.uid,
        gid=env.gid,
        resources=project.resources,
        network_mode=config.network.mode,
        env_names=(*pass_values, *extra_names),
        env_literals=tuple(project.env.items()),
        tty=sys.stdin.isatty() and sys.stdout.isatty(),
        command=command,
        name_suffix=new_name_suffix(),
        run_id=run_id,
        skills_dir=env.paths.skills_dir,
        context_file=env.paths.context_file(name),
    )
    argv = build_run_argv(plan)
    if notice:
        click.echo(f"jail: {notice}", err=True)
    if dry_run:
        click.echo(shlex.join(argv))
        return
    _preflight(env, config)
    create_project_state(env, name)
    container = container_name(plan)
    record = RunRecord(
        id=run_id,
        started_at=now_iso(),
        project=name,
        agent=run_agent or "shell",
        endpoint=run_endpoint if run_agent is not None else None,
        session=session_name,
        workdir=str(start_dir),
        mounts=[{"path": str(m.path), "mode": "ro" if m.readonly else "rw"} for m in mounts],
        env_names=[*pass_values, *extra_names],
        image=config.image,
        container=container,
        command=list(command),
    )
    try:
        with project_lock(env.paths.project_dir(name), name):
            # Every agent's MCP file on every launch, so `jail shell` sees them too.
            for each in specs():
                each.write_mcp(env.paths, name, definition)
            for each, offered, selected in endpoint_files:
                each.write_endpoints(env.paths, name, offered, selected)
            write_context(env.paths, name)
            save_run(env.paths.home, record)
            # 130 (interrupted) unless exec_docker returns.
            exit_code, result = 130, None
            try:
                result = exec_docker(argv, {**env.host_env, **pass_values})
                exit_code = 0 if result is None else int(result)
            finally:
                record.finished_at = now_iso()
                record.exit_code = exit_code
                if isinstance(result, int):
                    captured = container_logs(container)
                    if captured:
                        write_run_log(env.paths.home, run_id, captured)
                    remove_container(container)
                if session_name is not None and spec is not None and named is None:
                    new = [s for s in spec.sessions(env.paths, name) if s.id not in before_ids]
                    if new:
                        bind_session_name(env, name, session_name, new[0])
                save_run(env.paths.home, record)
    except ProjectLockError as exc:
        raise DockerError(str(exc)) from None
    if exit_code != 0:
        raise SystemExit(exit_code)


def _run_options[F: Callable[..., Any]](func: F) -> F:
    func = click.option("--dry-run", is_flag=True, help="Print the docker command and exit.")(func)
    func = click.option(
        "--workdir",
        type=click.Path(path_type=Path),
        help="Start here instead of the current dir. Mounted read/write if no mount covers it.",
    )(func)
    func = click.option(
        "--mount",
        "extra_mounts",
        multiple=True,
        metavar="PATH[:ro]",
        help="Extra host dir for this run only (repeatable).",
    )(func)
    return common.project_option(func)


def _run_id_option[F: Callable[..., Any]](func: F) -> F:
    return click.option("--run-id", hidden=True, help="Use this id for the run record.")(func)


def _agent_options[F: Callable[..., Any]](func: F) -> F:
    """--endpoint and the session options, which only agent runs take."""
    func = click.option(
        "--resume",
        "resume_id",
        metavar="ID",
        help="Resume the saved session with this id (see `jail session list`), without asking.",
    )(func)
    func = click.option(
        "--continue",
        "continue_session",
        is_flag=True,
        help="Continue the most recent session in the start dir, without asking.",
    )(func)
    func = click.option(
        "--new-session",
        is_flag=True,
        help="Start a new session without asking, even if this directory has saved ones.",
    )(func)
    func = click.option(
        "--session",
        "session_name",
        metavar="NAME",
        help="Resume the named session, or create one and bind the name after the run.",
    )(func)
    return click.option(
        "--endpoint",
        metavar="NAME",
        help="Endpoint for this run: a name under [endpoints], or 'account' for the "
        "agent's own sign-in (default: the project's endpoint for the agent).",
    )(func)


def agent_command(
    name: str, agent: AgentSpec | Literal["default"], help_text: str
) -> click.Command:
    """A command that starts agent: the run options, --endpoint, sessions and its arguments."""

    def launch_agent(env: Environment, /, agent_args: tuple[str, ...], **options: Any) -> None:
        prompter = common.interactive_prompter()
        _launch(env, agent=agent, agent_args=agent_args, prompter=prompter, **options)

    callback: Callable[..., Any] = click.pass_obj(launch_agent)
    callback = click.argument("agent_args", nargs=-1, type=click.UNPROCESSED)(callback)
    callback = _agent_options(callback)
    callback = _run_id_option(callback)
    callback = _run_options(callback)
    return click.command(name=name, help=help_text)(callback)


run = agent_command(
    "run",
    DEFAULT_AGENT,
    "Start the default agent (default_agent in the config) in the sandbox.\n\n"
    "Same as `jail pi` or `jail claude`. Pass agent flags after `--`, e.g. `jail run -- -c`.",
)


@click.command()
@_run_options
@_run_id_option
@click.pass_obj
def shell(
    env: Environment,
    project_name: str | None,
    extra_mounts: tuple[str, ...],
    workdir: Path | None,
    dry_run: bool,
    run_id: str | None,
) -> None:
    """Open bash in the same sandbox the agents get (no prompts)."""
    _launch(
        env,
        project_name=project_name,
        extra_mounts=extra_mounts,
        workdir=workdir,
        dry_run=dry_run,
        agent=None,
        agent_args=(),
        prompter=None,
        run_id=run_id,
    )


def _agent_help(spec: AgentSpec) -> str:
    return (
        f"Start {spec.label} in the sandbox. Pass its flags after `--`, e.g. "
        f"`jail {spec.name} -- -c`.\n\n"
        "In a terminal, asks for the project (Enter = default), how to handle an unmounted "
        "start dir, and whether to resume a session. -P skips the project question; flags "
        "after `--` skip the session question."
    )


def commands() -> tuple[click.Command, ...]:
    return (run, shell, *(agent_command(spec.name, spec, _agent_help(spec)) for spec in specs()))
