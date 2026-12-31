"""The docs: links resolve, and the reference pages name every command and field."""

from __future__ import annotations

import re
from pathlib import Path

import click
import pytest
from pydantic import BaseModel

from jail.cli import cli
from jail.config import (
    AgentSettings,
    Config,
    Endpoint,
    ImageBuild,
    Mount,
    Network,
    Project,
    Resources,
)
from jail.mcp import Definition, OAuth, Server

ROOT = Path(__file__).resolve().parent.parent
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
COMMANDS_PAGE = ROOT / "docs" / "reference" / "commands.md"
CONFIG_PAGE = ROOT / "docs" / "reference" / "config.md"
DOCUMENTED_MODELS: tuple[type[BaseModel], ...] = (
    Config,
    Network,
    ImageBuild,
    Endpoint,
    Project,
    Resources,
    Mount,
    AgentSettings,
    Definition,
    Server,
    OAuth,
)

FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
CODE_SPAN = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.MULTILINE)


def _prose(page: Path) -> str:
    """The page without fenced code blocks."""
    return FENCE.sub("", page.read_text(encoding="utf-8"))


def anchors(page: Path) -> set[str]:
    """The heading anchors GitHub generates for a page."""
    seen: dict[str, int] = {}
    found: set[str] = set()
    for heading in HEADING.findall(_prose(page)):
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        found.add(slug if count == 0 else f"{slug}-{count}")
    return found


def broken_links(page: Path) -> list[str]:
    """Relative links on page whose file or heading anchor does not exist."""
    text = CODE_SPAN.sub("", _prose(page))
    broken: list[str] = []
    for target in LINK.findall(text):
        if re.match(r"^[a-z]+:", target):
            continue
        path_part, _, anchor = target.partition("#")
        linked = (page.parent / path_part).resolve() if path_part else page
        if not linked.is_file() or (anchor and anchor not in anchors(linked)):
            broken.append(target)
    return broken


def command_paths(group: click.Group, prefix: str = "jail") -> list[str]:
    """Every command under group, such as `jail project env set`."""
    paths: list[str] = []
    for name, command in sorted(group.commands.items()):
        path = f"{prefix} {name}"
        paths.append(path)
        if isinstance(command, click.Group):
            paths += command_paths(command, path)
    return paths


@pytest.mark.parametrize("page", PAGES, ids=lambda page: str(page.relative_to(ROOT)))
def test_links_resolve(page: Path) -> None:
    broken = broken_links(page)
    assert not broken, f"broken links in {page.relative_to(ROOT)}: {broken}"


def test_every_command_is_in_the_reference() -> None:
    text = COMMANDS_PAGE.read_text(encoding="utf-8")
    missing = [p for p in command_paths(cli) if not re.search(rf"`{re.escape(p)}[ `]", text)]
    assert not missing, f"add to {COMMANDS_PAGE.relative_to(ROOT)}: {missing}"


def test_every_config_field_is_in_the_reference() -> None:
    spans = CODE_SPAN.findall(CONFIG_PAGE.read_text(encoding="utf-8"))
    words = {word for span in spans for word in re.findall(r"[A-Za-z_]\w*", span)}
    missing = [
        f"{model.__name__}.{field.alias or name}"
        for model in DOCUMENTED_MODELS
        for name, field in model.model_fields.items()
        if (field.alias or name) not in words
    ]
    assert not missing, f"add to {CONFIG_PAGE.relative_to(ROOT)}: {missing}"
