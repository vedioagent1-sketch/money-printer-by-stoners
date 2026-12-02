"""Owned documentary scratch on the job filesystem."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import tempfile
import time

PREFIX = '.v2-scratch-'
LEASE = '.factory-render-lease-v1'
RESERVE = 2 * 1024**3


@contextmanager
def allocate(folder):
    folder = Path(folder).resolve(strict=True)
    if shutil.disk_usage(folder).free < RESERVE:
        raise RuntimeError('documentary scratch admission needs 2 GiB free on the output filesystem')
    with tempfile.TemporaryDirectory(prefix=PREFIX, dir=folder) as path:
        path = Path(path)
        with (path / LEASE).open('xb') as lease:
            if os.name == 'posix':
                import fcntl
                fcntl.flock(lease, fcntl.LOCK_EX)
                # Preserve lease while the encoder outlives an interrupted parent.
                yield path, {'pass_fds': (lease.fileno(),)}
            else:
                yield path, {}


def reclaimable(folder, *, minimum_age=86400):
    """Inventory only. Report owned, unlocked scratch created by this version."""
    if os.name != 'posix':
        return []
    import fcntl

    folder = Path(folder).resolve(strict=True)
    cutoff = time.time() - minimum_age
    candidates = []
    for path in folder.glob(f'{PREFIX}*'):
        if path.is_symlink() or not path.is_dir():
            continue
        try:
            stat = path.stat()
            if stat.st_uid != os.getuid() or stat.st_mode & 0o077 or stat.st_mtime > cutoff:
                continue
            with os.fdopen(os.open(path / LEASE, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as lease:
                if os.fstat(lease.fileno()).st_uid != os.getuid():
                    continue
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                candidates.append(path)
        except OSError:
            continue
    return sorted(candidates)
