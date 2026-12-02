"""Append-only journal of the owner's dashboard actions (master architecture §11, Phase 6 builds the view).

One JSON line per action in ``<data root>/_studio/dashboard_audit.jsonl``: time, action, job, platform, outcome,
the video fingerprint when there is one, and a cleaned reason. The decision files themselves (approval.json,
release.json, platforms.json, PUBLISHING_STOPPED) stay authoritative; this journal only records who asked for what.
Text that looks like a key, token or password is removed before anything is written.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
from typing import Any

from . import context as ctx

FILE = 'dashboard_audit.jsonl'
_lock = threading.Lock()
SECRET = re.compile(r'(?i)(key|token|secret|password|passwd|cookie|session)\s*[:=]\s*\S+|[A-Za-z0-9_\-]{32,}')


def clean(text: object, limit: int = 300) -> str:
    return SECRET.sub('[removed]', ' '.join(str(text or '').split()))[:limit]


def record(action: str, *, job: str = '', platform: str = '', outcome: str = 'ok', reason: object = '',
           fingerprint: str = '', **extra: Any) -> None:
    entry = {'at': dt.datetime.now().isoformat(timespec='seconds'), 'action': action, 'job': job, 'platform': platform,
             'outcome': outcome, 'reason': clean(reason), 'fingerprint': fingerprint[:16],
             **{k: clean(v, 120) for k, v in extra.items()}}
    path = ctx.current().studio_dir / FILE
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')


def read(limit: int = 200, action: str = '') -> list[dict[str, Any]]:
    path = ctx.current().studio_dir / FILE
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and (not action or entry.get('action') == action):
            out.append(entry)
            if len(out) >= limit:
                break
    return out
