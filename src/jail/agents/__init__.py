"""The coding agents jail can run, keyed by name.

To add an agent, see "Add an agent" in docs/development.md.
`test_agent_is_registered_everywhere` in `tests/test_agents.py` names any
registration point that was missed.
"""

from __future__ import annotations

from collections.abc import Mapping

from jail.agents.base import AgentSpec
from jail.agents.claude import ClaudeAgent
from jail.agents.pi import PiAgent
from jail.config import AGENTS, Agent

REGISTRY: dict[Agent, AgentSpec] = {"pi": PiAgent(), "claude": ClaudeAgent()}


def specs() -> list[AgentSpec]:
    """Every agent, in AGENTS order."""
    return [REGISTRY[name] for name in AGENTS]


def image_file_names() -> tuple[str, ...]:
    """The image build context files: the Dockerfile and every agent's lock files."""
    return ("Dockerfile", *(name for spec in specs() for name in spec.image_files))


def version_labels(image_files: Mapping[str, bytes]) -> dict[str, str]:
    """Image labels recording each agent's pinned version."""
    return {spec.version_label: spec.read_version(image_files) for spec in specs()}
