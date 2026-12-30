"""Local run records and captured logs for observability.

Records contain metadata only: never environment values, prompts or keys.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jail.fsutil import atomic_write_text


def new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{secrets.token_hex(3)}"


@dataclass
class RunRecord:
    id: str
    started_at: str
    project: str
    agent: str
    endpoint: str | None = None
    session: str | None = None
    workdir: str | None = None
    mounts: list[dict[str, str]] = field(default_factory=list)
    env_names: list[str] = field(default_factory=list)
    image: str | None = None
    container: str | None = None
    command: list[str] = field(default_factory=list)
    finished_at: str | None = None
    exit_code: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunRecord:
        known = {name for name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in known})


def runs_dir(home: Path) -> Path:
    return home / "runs"


def run_record_path(home: Path, run_id: str) -> Path:
    return runs_dir(home) / f"{run_id}.json"


def run_log_path(home: Path, run_id: str) -> Path:
    return runs_dir(home) / f"{run_id}.log"


def save_run(home: Path, record: RunRecord) -> None:
    atomic_write_text(
        run_record_path(home, record.id),
        json.dumps(asdict(record), indent=2, sort_keys=True) + "\n",
    )


def _read_record(path: Path) -> RunRecord | None:
    """The record at path, or None when it is missing or damaged."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return RunRecord.from_dict(data) if isinstance(data, dict) else None
    except OSError, ValueError, TypeError:
        return None


def load_run(home: Path, run_id: str) -> RunRecord | None:
    return _read_record(run_record_path(home, run_id))


def list_runs(home: Path) -> list[RunRecord]:
    root = runs_dir(home)
    if not root.is_dir():
        return []
    records = [r for r in map(_read_record, root.glob("*.json")) if r is not None]
    return sorted(records, key=lambda record: (record.started_at, record.id), reverse=True)


def latest_run(home: Path) -> RunRecord | None:
    records = list_runs(home)
    return records[0] if records else None


def write_run_log(home: Path, run_id: str, text: str) -> None:
    atomic_write_text(run_log_path(home, run_id), text)
