"""One folder and one state.json per video: the only source of truth for what happened to it.

Replaces FAILED, render.lock, published.json-as-signal and counting lines in Factory_Log.jsonl.
Stage statuses: pending | running | waiting | done | failed | skipped.
"""
import datetime as dt
import json
import os
import time
from pathlib import Path

STATE = 'state.json'


def now_iso():
    return dt.datetime.now().isoformat(timespec='seconds')


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path, data):
    """Atomic: write a temp file, then replace. A crash never leaves half a state.json."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.tmp-{os.getpid()}')
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
    for k in range(5):      # Windows: a reader (dashboard) may hold the file for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(.2 * (k + 1))
    os.replace(tmp, path)


def append_jsonl(path, row):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'at': now_iso(), **row}, ensure_ascii=False) + '\n')


class Video:
    """A unit of work: a YouTube video, a German TikTok copy, or a day's writing ("day")."""

    def __init__(self, folder):
        self.dir = Path(folder)

    @property
    def id(self):
        return self.dir.name if self.dir.name != '_day' else 'day-' + self.dir.parent.name

    @property
    def path(self):
        return self.dir / STATE

    def load(self):
        return read_json(self.path)

    def save(self, st):
        write_json(self.path, st)

    def exists(self):
        return self.path.exists()

    def update(self, fn):
        st = self.load()
        fn(st)
        self.save(st)
        return st

    def stage(self, sid):
        return self.load()['stages'][sid]

    def set_stage(self, sid, **kw):
        def f(st):
            st['stages'].setdefault(sid, {'status': 'pending', 'attempts': 0}).update(kw)
            st['updated'] = now_iso()
        return self.update(f)

    def report(self, sid, text):
        r = self.dir / 'reports'
        r.mkdir(parents=True, exist_ok=True)
        (r / f'{sid}.md').write_text(text, encoding='utf-8')

    def __repr__(self):
        return f'Video({self.id})'


def create(folder, kind, pipeline, **info):
    """New state.json with a locked copy of the pipeline: editing pipeline.json later does not change a video mid-run."""
    v = Video(folder)
    if v.exists():
        return v
    v.dir.mkdir(parents=True, exist_ok=True)
    v.save({'id': v.id, 'kind': kind, 'status': 'pending', 'created': now_iso(), 'updated': now_iso(),
            'pipeline': pipeline, 'stages': {s['id']: {'status': 'pending', 'attempts': 0} for s in pipeline}, **info})
    return v
