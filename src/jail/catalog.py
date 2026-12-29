"""Find skills: the shared ones every project loads, and ones that miss out.

The shared skills dir is mounted read-only over each project home's
~/.agents/skills, which both agents load (Claude Code through a link).
"""

from __future__ import annotations

from pathlib import Path

from jail.agents import specs
from jail.config import Agent
from jail.paths import Paths


def skills_in(root: Path) -> list[str]:
    """Names of the skill dirs (each with a SKILL.md) in root."""
    if not root.is_dir():
        return []
    return [c.name for c in sorted(root.iterdir()) if c.is_dir() and (c / "SKILL.md").is_file()]


def unshared_skills(paths: Paths, project: str) -> list[tuple[str, Agent]]:
    """(skill, agent) for skills only one agent loads.

    That is any skill in an agent's own dir, unless the dir is the link to
    the shared one.
    """
    home = paths.project_home(project)
    found: list[tuple[str, Agent]] = []
    for spec in specs():
        for rel in spec.own_skill_dirs:
            if not (home / rel).is_symlink():
                found += [(name, spec.name) for name in skills_in(home / rel)]
    return found


def hidden_skills(paths: Paths, project: str) -> list[str]:
    """Skills in the project home's own ~/.agents/skills, which the shared mount hides."""
    return skills_in(paths.shared_skills_dir(project))
