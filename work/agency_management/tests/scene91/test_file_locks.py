"""Scene cache and restricted-worker locks: native contention and the Windows byte-lock protocol."""
import errno
import os
import sys
from types import SimpleNamespace

import pytest

from studio.scene91 import cache, run


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX flock protocol')
def test_cache_and_restricted_locks_release_after_exceptions(tmp_path):
    import fcntl
    key = 'a' * 64
    c = cache.Cache(tmp_path)
    with pytest.raises(ValueError, match='failed operation'):
        with c.lock(key):
            with (tmp_path / f'{key}.lock').open('a+b') as other:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            raise ValueError('failed operation')
    with c.lock(key):
        pass
    with run.exclusive(tmp_path):
        with pytest.raises(RuntimeError, match='another restricted'):
            with run.exclusive(tmp_path):
                pytest.fail('second owner entered')
    with run.exclusive(tmp_path):
        pass


@pytest.mark.parametrize('fail_inside', [False, True])
def test_windows_locks_use_byte_zero_and_unlock_even_after_an_exception(tmp_path, monkeypatch, fail_inside):
    calls = []
    def locking(fd, action, count):
        calls.append((action, os.lseek(fd, 0, os.SEEK_CUR), count))
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=locking))
    with monkeypatch.context() as patch:
        patch.setattr(cache.sys, 'platform', 'win32')
        with (tmp_path / 'lock').open('a+b') as handle:
            try:
                with cache.file_lock(handle):
                    handle.seek(0, os.SEEK_END)
                    if fail_inside:
                        raise ValueError('failed operation')
            except ValueError:
                assert fail_inside
    assert calls == [(1, 0, 1), (2, 0, 1)]


def test_windows_contention_retries_or_refuses_without_masking_io_errors(tmp_path, monkeypatch):
    calls = []
    def locking(fd, action, count):
        calls.append(action)
        if len(calls) == 1:
            raise OSError(errno.EACCES, 'held')
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=locking))
    with monkeypatch.context() as patch:
        patch.setattr(cache.sys, 'platform', 'win32')
        patch.setattr(cache.time, 'sleep', lambda seconds: None)
        with (tmp_path / 'lock').open('a+b') as handle, cache.file_lock(handle):
            assert calls == [1, 1]
        calls.clear()
        with pytest.raises(RuntimeError, match='another restricted'):
            with run.exclusive(tmp_path):
                pytest.fail('second owner entered')
        def broken(*args):
            raise OSError(errno.EIO, 'broken filesystem')
        sys.modules['msvcrt'].locking = broken
        with pytest.raises(OSError, match='broken filesystem'):
            with run.exclusive(tmp_path):
                pytest.fail('I/O failure was ignored')


def test_native_cache_can_publish_and_reuse_a_verified_entry(tmp_path):
    c = cache.Cache(tmp_path)
    key = 'b' * 64
    token, stage = c.reserve(key)
    (stage / 'scene.mp4').write_bytes(b'verified clip')
    rights = lambda: None
    def verify(path):
        assert path.read_bytes() == b'verified clip'
    clip = c.publish(key, token, rights, verify)
    assert c.adopt(key, rights, verify) == clip
    assert not list(tmp_path.glob('*.stage-*')) and not list(tmp_path.glob('*.lease'))


def test_restricted_lock_does_not_relabel_errors_from_the_render_body(tmp_path):
    with pytest.raises(BlockingIOError, match='render output blocked'):
        with run.exclusive(tmp_path):
            raise BlockingIOError('render output blocked')
    with run.exclusive(tmp_path):
        pass
