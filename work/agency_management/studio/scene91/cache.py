"""Immutable same-filesystem scene cache, with lease fencing and revalidation."""
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
import uuid

from .schema import validate


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def key_for(scene, mode, engine, handles=()):
    if scene.get('profile') == 'cinematic-v1':        # Phase 9.2 profile has its own validator
        from .cinematic import validate as validate_cinematic
        validate_cinematic(scene)
    else:
        validate(scene)
    return hashlib.sha256(canonical([scene, mode, engine, handles])).hexdigest()


def sync_dir(path):
    if sys.platform == 'win32':
        return                      # Windows cannot open/fsync a directory with os.O_DIRECTORY
    fd=os.open(path,os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def file_lock(handle, *, blocking=True):
    """Lock a stable file until scope exit, including when the protected operation raises."""
    if sys.platform != 'win32':
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    else:
        import msvcrt
        # Byte-range locks need a stable offset; append mode must not leave the cursor at EOF.
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b'\0')
            handle.flush()
        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if not blocking:
                    raise BlockingIOError(exc.errno, 'file lock is held') from exc
                time.sleep(.05)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


class Cache:
    def __init__(self, root, now=time.time):
        self.root=Path(root)
        self.root.mkdir(parents=True,exist_ok=True)
        self.now=now

    @contextmanager
    def lock(self,key):
        if not re.fullmatch(r'(?:worker|[a-f0-9]{64})',key):
            raise ValueError('invalid lock key')
        with (self.root/f'{key}.lock').open('a+b') as handle, file_lock(handle):
            yield

    def _lease(self,key):
        path=self.root/f'{key}.lease'
        return json.loads(path.read_bytes()) if path.exists() else {}

    def _write_lease(self,key,record):
        tmp=self.root/f'.{key}.lease-{uuid.uuid4().hex}'
        with tmp.open('xb') as f:
            f.write(canonical(record))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,self.root/f'{key}.lease')
        sync_dir(self.root)

    def reserve(self,key,ttl=120):
        with self.lock(key):
            old=self._lease(key)
            if old.get('expires',0)>self.now():
                raise RuntimeError('scene lease active')
            # no live lease: staging left by a crashed or fenced writer is never adopted, so it is swept here
            for orphan in self.root.glob(f'{key}.stage-*'):
                shutil.rmtree(orphan)
            token=uuid.uuid4().hex
            self._write_lease(key,{'token':token,'expires':self.now()+ttl})
            staging=self.root/f'{key}.stage-{token}'
            staging.mkdir()
            return token,staging

    def _owned(self,key,token):
        record=self._lease(key)
        if record.get('token')!=token or record.get('expires',0)<=self.now():
            raise RuntimeError('stale scene writer')

    def heartbeat(self,key,token,ttl=120):
        with self.lock(key):
            self._owned(key,token)
            self._write_lease(key,{'token':token,'expires':self.now()+ttl})

    def cancel(self,key,token):
        with self.lock(key):
            if self._lease(key).get('token')==token:
                (self.root/f'{key}.lease').unlink()
                sync_dir(self.root)
            stage=self.root/f'{key}.stage-{token}'
            if stage.exists():
                shutil.rmtree(stage)

    def adopt(self,key,check_rights,verify):
        with self.lock(key):
            return self._adopt(key,check_rights,verify)

    def _adopt(self,key,check_rights,verify):
        entry=self.root/key
        if not entry.exists():
            return None
        check_rights()
        clip=entry/'scene.mp4'
        try:
            data=json.loads((entry/'manifest.json').read_bytes())
            if data['key']!=key or data['sha256']!=digest(clip):
                raise ValueError('cache fingerprint mismatch')
            verify(clip)
        except (ValueError,OSError,KeyError,TypeError):
            os.rename(entry,self.root/f'{key}.invalid-{uuid.uuid4().hex}')
            sync_dir(self.root)
            return None
        return clip

    def publish(self,key,token,check_rights,verify):
        with self.lock(key):
            self._owned(key,token)
            prior=self._adopt(key,check_rights,verify)
            if prior is not None:
                return prior
            check_rights()
            stage=self.root/f'{key}.stage-{token}'
            clip=stage/'scene.mp4'
            verify(clip)
            with clip.open('r+b') as stream:
                os.fsync(stream.fileno())
            with (stage/'manifest.json').open('xb') as stream:
                stream.write(canonical({'key':key,'sha256':digest(clip)}))
                stream.flush()
                os.fsync(stream.fileno())
            sync_dir(stage)
            os.rename(stage,self.root/key)
            sync_dir(self.root)
            (self.root/f'{key}.lease').unlink()
            sync_dir(self.root)
            return self.root/key/'scene.mp4'
