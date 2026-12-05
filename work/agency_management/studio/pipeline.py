"""Load pipeline.json and decide what a video needs next (a pure function, easy to test)."""
import json
from pathlib import Path

from sections.base import SECTIONS

RESOURCES = {'cpu', 'browser', 'phone', 'ai', 'net', 'pictures'}   # net = downloading/picking pictures: one at a time,
# beside a render; pictures = drawing a video's art (Codex, the browser while Codex is at its limit): one video at a time
FINISHED = {'done', 'skipped'}


def load(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    out = {}
    for kind, stages in data.items():
        if kind.startswith('_'):
            continue
        seen = set()
        for s in stages:
            if not s.get('id') or not s.get('step'):
                raise ValueError(f'{path}: every {kind} stage needs "id" and "step"')
            if s['id'] in seen:
                raise ValueError(f'{path}: duplicate stage "{s["id"]}" in {kind}')
            seen.add(s['id'])
            bad = set(s.get('needs', [])) - RESOURCES
            if bad:
                raise ValueError(f'{path}: stage {s["id"]} needs unknown resources {sorted(bad)}')
            if s.get('section') is not None and s['section'] not in SECTIONS:
                raise ValueError(f'{path}: stage {s["id"]} names an unknown section')
            if ':' not in s['step']:
                raise ValueError(f'{path}: stage {s["id"]} step must be "module:function"')
        out[kind] = stages
    return out


def timeout_s(stage, fmt):
    t = stage.get('timeout_min', 60)
    if isinstance(t, dict):
        t = t.get(fmt) or max(t.values())
    return float(t) * 60


def next_step(st):
    """('done', None) | ('failed', stage) | ('run', stage) for the first unfinished stage."""
    for s in st['pipeline']:
        cur = st['stages'].get(s['id'], {'status': 'pending'})
        if cur['status'] in FINISHED:
            continue
        if cur['status'] == 'failed':
            return 'failed', s
        return 'run', s
    return 'done', None


def summary(st):
    mark = {'done': 'v', 'skipped': '-', 'failed': 'X', 'running': '>', 'waiting': '~', 'pending': '.'}
    return ' '.join(f"{s['id']}{mark.get(st['stages'].get(s['id'], {}).get('status', 'pending'), '?')}" for s in st['pipeline'])
