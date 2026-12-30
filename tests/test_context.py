from __future__ import annotations

from pathlib import Path
from typing import Any

from click.testing import Result

from jail.context import context_bundle
from jail.paths import Paths


def _ok(result: Result) -> str:
    assert result.exit_code == 0, result.output
    return result.output


def test_brief_and_notes_are_rendered_into_the_context_bundle(
    run_cli: Any, jail_home: Path, launched: list[list[str]]
) -> None:
    _ok(run_cli("init"))
    project_dir = jail_home / "projects" / "default"
    (project_dir / "brief.md").write_text("# Brief\n\nShip the parser.\n", encoding="utf-8")
    _ok(run_cli("note", "add", "tests", "use", "pytest"))
    _ok(run_cli("note", "add", "migration", "target", "is", "Postgres"))

    listing = _ok(run_cli("note", "list"))
    assert "Postgres" in listing and "pytest" in listing
    assert _ok(run_cli("note", "path")) == f"{project_dir / 'notes'}\n"
    assert _ok(run_cli("brief", "show")) == "# Brief\n\nShip the parser.\n"

    # No context file is written for a dry run.
    _ok(run_cli("run", "--dry-run"))
    context = project_dir / "context.md"
    assert not context.exists()

    _ok(run_cli("run"))
    assert len(launched) == 1
    text = context.read_text(encoding="utf-8")
    assert "# Project context: default" in text
    assert "Ship the parser." in text
    assert "tests use pytest" in text and "migration target is Postgres" in text
    # Outside the writable home; the home holds only the empty file it is mounted over.
    mount_point = project_dir / "home" / ".jail" / "context.md"
    assert mount_point.is_file() and mount_point.read_text() == ""


def test_empty_note_is_a_clean_error(run_cli: Any) -> None:
    _ok(run_cli("init"))
    result = run_cli("note", "add", "   ")
    assert result.exit_code == 1
    assert "note text is empty" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_unreadable_brief_and_notes_never_stop_a_launch(
    run_cli: Any, jail_home: Path, launched: list[list[str]]
) -> None:
    _ok(run_cli("init"))
    project_dir = jail_home / "projects" / "default"
    (project_dir / "brief.md").write_bytes(b"caf\xe9 brief\n")
    notes = project_dir / "notes"
    notes.mkdir()
    (notes / "x.md").write_bytes(b"\xff\xfe binary")
    (notes / "y.md").mkdir()  # a dir named like a note can't be read

    _ok(run_cli("run"))
    assert len(launched) == 1
    text = (project_dir / "context.md").read_text(encoding="utf-8")
    assert "caf\ufffd brief" in text and "binary" in text
    assert "caf\ufffd brief" in _ok(run_cli("brief", "show"))
    assert "binary" in _ok(run_cli("note", "list"))


def test_brief_edit_creates_a_template_and_missing_brief_is_an_error(
    run_cli: Any, jail_home: Path
) -> None:
    _ok(run_cli("init"))
    assert run_cli("brief", "show").exit_code == 1
    output = _ok(run_cli("brief", "edit"))
    path = jail_home / "projects" / "default" / "brief.md"
    assert str(path) in output
    assert path.exists() and "Project brief" in path.read_text()
    assert _ok(run_cli("brief", "path")).strip() == str(path)


def test_context_bundle_limits_notes_and_handles_empty_projects(
    run_cli: Any, jail_home: Path
) -> None:
    _ok(run_cli("init"))
    for index in range(3):
        _ok(run_cli("note", "add", f"note-{index}"))
    bundle = context_bundle(
        __import__("jail.paths", fromlist=["Paths"]).Paths(home=jail_home),
        "default",
        max_notes=2,
    )
    assert "note-2" in bundle and "note-1" in bundle and "note-0" not in bundle
    empty = context_bundle(
        __import__("jail.paths", fromlist=["Paths"]).Paths(home=jail_home), "default"
    )
    assert "No project brief yet" in empty


def test_global_brief_and_notes_start_every_projects_bundle(
    run_cli: Any, jail_home: Path, launched: list[list[str]]
) -> None:
    _ok(run_cli("init"))
    (jail_home / "brief.md").write_text("Always use uv.\n", encoding="utf-8")
    _ok(run_cli("note", "add", "--global", "prefer", "small", "commits"))
    _ok(run_cli("note", "add", "project", "only", "note"))

    assert "small commits" in _ok(run_cli("note", "list", "-g"))
    assert "small commits" not in _ok(run_cli("note", "list"))
    assert _ok(run_cli("note", "path", "--global")).strip() == str(jail_home / "notes")
    assert _ok(run_cli("brief", "show", "--global")) == "Always use uv.\n"
    assert _ok(run_cli("brief", "path", "-g")).strip() == str(jail_home / "brief.md")

    _ok(run_cli("run"))
    text = (jail_home / "projects/default/context.md").read_text(encoding="utf-8")
    order = ["## Global brief", "Always use uv.", "## Global notes", "prefer small commits",
             "## Project brief", "## Project notes", "project only note"]  # fmt: skip
    positions = [text.index(part) for part in order]
    assert positions == sorted(positions), text


def test_global_context_is_left_out_while_empty_and_flags_conflict(
    run_cli: Any, jail_home: Path
) -> None:
    _ok(run_cli("init"))
    bundle = context_bundle(Paths(home=jail_home), "default")
    assert "Global" not in bundle and "No project brief yet" in bundle

    both = run_cli("note", "list", "--global", "-P", "default")
    assert both.exit_code == 2 and "not both" in both.output
    missing = run_cli("brief", "show", "--global")
    assert missing.exit_code == 1 and "jail brief edit --global" in missing.output
    assert "no notes in the global context" in _ok(run_cli("note", "list", "--global"))

    output = _ok(run_cli("brief", "edit", "--global"))
    assert str(jail_home / "brief.md") in output
    assert "Global brief" in (jail_home / "brief.md").read_text()
    assert "Global" not in context_bundle(Paths(home=jail_home), "default")


def test_global_writes_keep_the_jail_home_private(
    run_cli: Any, jail_home: Path
) -> None:
    jail_home.chmod(0o755)
    _ok(run_cli("note", "add", "--global", "first", "note"))
    assert jail_home.stat().st_mode & 0o777 == 0o700
