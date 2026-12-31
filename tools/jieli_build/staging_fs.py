"""Only writable, project-local paths may receive generated SDK files."""

import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .errors import BuildError

STAGING_STATE_VERSION = 3


def require_local(path: Path) -> None:
    """Do not follow symlinks or Windows junctions when writing or cleaning."""
    absolute = path.absolute()
    if absolute.resolve() != absolute:
        raise BuildError(f"Refusing to write through a staging link: {path}")


def write_staged_text(path: Path, content: str) -> None:
    require_local(path)
    path.write_text(content, encoding="utf-8")


def write_staged_bytes(path: Path, content: bytes) -> None:
    require_local(path)
    path.write_bytes(content)


def _rename_tree(source: Path, target: Path) -> None:
    """Allow short-lived Windows file handles to close after linking."""
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8, None):
        try:
            source.rename(target)
            return
        except OSError as exc:
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
            require_local(source)
            require_local(target)


@contextmanager
def staging_candidate(destination: Path):
    """Publish only after staging, Make and postbuild succeed on the new tree."""
    require_local(destination)
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    candidate = Path(tempfile.mkdtemp(dir=parent, prefix=".jl-"))
    previous = candidate.with_suffix(".previous")
    try:
        yield candidate
        if destination.exists():
            _rename_tree(destination, previous)
        try:
            _rename_tree(candidate, destination)
        except OSError:
            if previous.exists():
                _rename_tree(previous, destination)
            raise
        if previous.exists():
            shutil.rmtree(previous)
    finally:
        if candidate.exists():
            shutil.rmtree(candidate)
