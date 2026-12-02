"""Filesystem locations supplied to one section invocation."""
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    daily: Path
    extra: Path
    reserve: Path
    tiktok: Path
    log: Path

    @property
    def jobs(self) -> Path:
        return self.tiktok / 'jobs'

    @property
    def posted(self) -> Path:
        return self.tiktok / 'posted.json'

    @property
    def activity(self) -> Path:
        return self.daily.parent / '_studio' / 'writer_activity.json'


_scoped_paths: ContextVar[Paths | None] = ContextVar('section_paths', default=None)


def paths_for(default: Paths) -> Paths:
    return _scoped_paths.get() or default


@contextmanager
def using_paths(paths: Paths) -> Iterator[None]:
    token = _scoped_paths.set(paths)
    try:
        yield
    finally:
        _scoped_paths.reset(token)
