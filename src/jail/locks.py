"""Per-project run locks.

A project home is a shared bind mount holding an agent's mutable session,
settings and trust files. Only one sandbox should use it at a time.
"""

from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from jail.fsutil import ensure_private_dir


class ProjectLockError(Exception):
    """Another run already holds the project's lock."""


class ProjectLock:
    """Exclusive, non-blocking lock for a project, released when the process exits."""

    def __init__(self, project_dir: Path, project: str) -> None:
        self.path = project_dir / ".lock"
        self.project = project
        self._handle: IO[str] | None = None

    def acquire(self) -> None:
        ensure_private_dir(self.path.parent)
        handle = self.path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            raise ProjectLockError(
                f"project {self.project!r} is already in use by another jail run; "
                "wait for it to finish or use another project"
            ) from None
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def project_in_use(project_dir: Path) -> bool:
    """True if a jail run holds the project's lock right now."""
    lock = ProjectLock(project_dir, project_dir.name)
    try:
        lock.acquire()
    except ProjectLockError:
        return True
    lock.release()
    return False


@contextmanager
def project_lock(project_dir: Path, project: str) -> Iterator[None]:
    lock = ProjectLock(project_dir, project)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
