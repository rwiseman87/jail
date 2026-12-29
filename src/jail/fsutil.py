"""Small filesystem helpers shared by config and models.json writers."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class UnsafePathError(Exception):
    """A path jail writes to or copies from is led outside its dir by a symlink."""


def resolves_within(path: Path, root: Path) -> bool:
    """True if path, with symlinks resolved, is root or inside it."""
    real_root = os.path.realpath(root)
    return os.path.commonpath([os.path.realpath(path), real_root]) == real_root


def require_within(path: Path, root: Path) -> None:
    """Refuse a path that a symlink leads outside root.

    The sandbox can replace any dir in its home with a symlink, so jail checks
    paths in a project home before writing to or copying from them on the host.
    """
    if not resolves_within(path, root):
        real = os.path.realpath(path)
        raise UnsafePathError(f"{path} leads outside {root} (to {real}); remove the symlink")


def require_not_dir(path: Path) -> None:
    """Refuse a file jail generates in a project home that the sandbox replaced with a dir."""
    if path.is_dir() and not path.is_symlink():
        raise UnsafePathError(f"{path} is a directory, not the file jail generates; remove it")


def atomic_write_text(path: Path, text: str, mode: int = 0o600, within: Path | None = None) -> None:
    """Write text to path via a temp file in the same dir plus os.replace.

    With within (a project home), first refuse a path whose dir a symlink leads
    outside within, or that is a directory.
    """
    if within is not None:
        require_within(path.parent, within)
        require_not_dir(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        tmp_path.chmod(mode)
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def write_or_remove(path: Path, text: str | None, within: Path) -> None:
    """Write a generated file in a project home, or remove it when text is None."""
    require_within(path.parent, within)
    require_not_dir(path)
    if text is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write_text(path, text, within=within)


def write_if_changed(path: Path, text: str, mode: int = 0o600) -> bool:
    """Atomically write text unless the file already has exactly that content."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except FileNotFoundError:
        pass
    atomic_write_text(path, text, mode)
    return True


def ensure_private_dir(path: Path) -> None:
    """Create path (and parents) and restrict it to the owner."""
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
