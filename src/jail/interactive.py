"""Interactive launcher: pick or create a project, then pick a session.

Prompts go through the small `Prompter` interface so the flow can be tested
with a scripted fake. `QuestionaryPrompter` is the real, arrow-key version.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import questionary

from jail.agents.base import SessionChoice
from jail.config import NAME_PATTERN, Config, ConfigError, Mount, Project
from jail.mounts import MountError, expand_path, resolve_mount, resolve_mounts
from jail.paths import Paths

NEW_PROJECT = "__new_project__"
FRESH_SETUP = "__fresh_setup__"

Choices = Sequence[tuple[str, str]]  # (value, label)
Validator = Callable[[str], str | None]  # returns an error message, or None when valid


class Prompter(Protocol):
    def select(self, message: str, choices: Choices, default: str | None = None) -> str: ...

    def text(self, message: str, validate: Validator) -> str: ...

    def path(self, message: str, validate: Validator) -> str: ...

    def confirm(self, message: str, default: bool) -> bool: ...

    def note(self, message: str) -> None: ...


def _questionary_validator(validate: Validator) -> Callable[[str], bool | str]:
    return lambda value: validate(value) or True


class QuestionaryPrompter:
    """Arrow-key prompts. Ctrl-C raises KeyboardInterrupt (`unsafe_ask`)."""

    def select(self, message: str, choices: Choices, default: str | None = None) -> str:
        options = [questionary.Choice(title=label, value=value) for value, label in choices]
        return str(questionary.select(message, choices=options, default=default).unsafe_ask())

    def text(self, message: str, validate: Validator) -> str:
        validator = _questionary_validator(validate)
        return str(questionary.text(message, validate=validator).unsafe_ask())

    def path(self, message: str, validate: Validator) -> str:
        validator = _questionary_validator(validate)
        question = questionary.path(message, validate=validator, only_directories=True)
        return str(question.unsafe_ask())

    def confirm(self, message: str, default: bool) -> bool:
        return bool(questionary.confirm(message, default=default).unsafe_ask())

    def note(self, message: str) -> None:
        questionary.print(message, style="italic")


@dataclass(frozen=True)
class NewProject:
    name: str
    mounts: list[Mount]
    # Project to copy each agent's endpoint and pass_env from; None = a fresh setup.
    settings_from: str | None


def _mount_summary(project: Project) -> str:
    if not project.mounts:
        return "no mounts"
    return ", ".join(f"{Path(m.path).name} ({m.mode})" for m in project.mounts)


def choose_project(prompter: Prompter, config: Config) -> str:
    """The chosen project name, or NEW_PROJECT. Enter picks the default project."""
    choices = [
        (
            name,
            f"{name}{' (default)' if name == config.default_project else ''}"
            f"  [{_mount_summary(project)}]",
        )
        for name, project in config.projects.items()
    ]
    choices.append((NEW_PROJECT, "Create a new project"))
    return prompter.select("Project", choices, default=config.default_project)


def _absolute(raw: str, host_home: Path, cwd: Path) -> str:
    raw = raw.strip()
    if raw == "~" or raw.startswith("~/"):
        return str(expand_path(raw, host_home))
    return str(cwd / raw) if not raw.startswith("/") else raw


def _ask_mounts(prompter: Prompter, paths: Paths, host_home: Path, cwd: Path) -> list[Mount]:
    mounts: list[Mount] = []

    def validate(raw: str) -> str | None:
        if not raw.strip():
            return None
        candidate = Mount(path=_absolute(raw, host_home, cwd))
        try:
            resolve_mounts([*mounts, candidate], host_home, paths.home)
        except MountError as exc:
            return str(exc)
        return None

    while True:
        raw = prompter.path("Directory to mount (Enter when done)", validate)
        if not raw.strip():
            return mounts
        resolved = resolve_mount(Mount(path=_absolute(raw, host_home, cwd)), host_home, paths.home)
        access = prompter.select(
            f"Access to {resolved.path}",
            [("rw", "Read/write (work dir)"), ("ro", "Read-only (reference dir)")],
            default="rw",
        )
        mode: Literal["rw", "ro"] = "ro" if access == "ro" else "rw"
        mounts.append(Mount(path=str(resolved.path), mode=mode))


def new_project_wizard(
    prompter: Prompter,
    config: Config,
    paths: Paths,
    host_home: Path,
    cwd: Path,
    name: str | None = None,
) -> NewProject:
    """Ask for everything a new project needs. Writes nothing."""

    def validate_name(value: str) -> str | None:
        if not re.fullmatch(NAME_PATTERN, value):
            return "use 1-40 lowercase letters, digits, dashes or underscores"
        if value in config.projects:
            return f"project {value!r} already exists"
        return None

    if name is None:
        name = prompter.text("Name for the new project", validate_name)
    else:
        # A name from the command line is checked before any question is asked.
        problem = validate_name(name)
        if problem is not None:
            raise ConfigError(f"project name {name!r}: {problem}")
    mounts = _ask_mounts(prompter, paths, host_home, cwd)

    source_choices = [
        (p, f"Copy each agent's endpoint and pass_env from {p}") for p in config.projects
    ]
    source_choices.append((FRESH_SETUP, "Start fresh: each agent's own sign-in, no pass_env"))
    source = prompter.select("Endpoints", source_choices, default=config.default_project)
    return NewProject(
        name=name, mounts=mounts, settings_from=None if source == FRESH_SETUP else source
    )


StartChoice = Literal["rw", "ro", "add", "skip"]


def choose_start_mount(prompter: Prompter, start: Path, first_mount: Path | None) -> StartChoice:
    """How to handle a start dir that the project does not mount. Enter: read/write."""
    choices = [
        ("rw", "Mount it read/write for this run"),
        ("ro", "Mount it read-only for this run"),
        ("add", "Add it to this project as a work dir"),
    ]
    if first_mount is not None:
        choices.append(("skip", f"Don't mount it; start in {first_mount}"))
    answer = prompter.select(f"{start} is not in this project's mounts", choices, default="rw")
    if answer == "ro":
        return "ro"
    if answer == "add":
        return "add"
    if answer == "skip":
        return "skip"
    return "rw"


def choose_session(prompter: Prompter) -> SessionChoice:
    """The session to start with. Enter starts a new session."""
    answer = prompter.select(
        "Session",
        [
            ("new", "Start a new session"),
            ("continue", "Continue the most recent session here"),
            ("resume", "Pick an earlier session"),
        ],
        default="new",
    )
    if answer == "continue":
        return "continue"
    if answer == "resume":
        return "resume"
    return "new"
