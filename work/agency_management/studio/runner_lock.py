"""Hold one coordinator lock per studio directory for the runner lifetime."""
import errno
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def exclusive_runner(studio_dir: Path) -> Iterator[None]:
    # Keep the guard file in place. Closing the descriptor releases the lock even after a crash.
    with (studio_dir / 'runner.guard').open('a+b') as guard:
        try:
            if os.name == 'nt':
                import msvcrt
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise SystemExit('another studio runner owns this data directory') from exc
            raise
        yield
