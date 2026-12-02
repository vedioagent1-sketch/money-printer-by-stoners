"""What a channel has already published, for an installation that starts on an EXISTING channel.

One file, <data>/channel_history.json: one entry per video already on YouTube (and the TikTok record, posted.json).
  - the writer reads the titles and first lines, so it never repeats a topic or an opening the channel already used;
  - the posting planner (studio/slots.py) reads the times of videos still scheduled, so no posting time is booked twice.
It is never work for the engine (no job or state files are created), so nothing in it can be made or posted again.

    python channel_history.py import <old outputs folder>     # e.g. the previous installation's outputs
    python channel_history.py show

Owner, 22 Nov: the fresh install brings "only what YouTube/TikTok already have" - no old logs, jobs or fix journal.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('FACTORY_DATA') or HERE.parents[1] / 'outputs')
FMT = '%Y-%m-%d %H:%M'


def path(data: Path | None = None) -> Path:
    return Path(data or DATA) / 'channel_history.json'


def load(data: Path | None = None) -> list[dict]:
    try:
        return json.loads(path(data).read_text(encoding='utf-8')) or []
    except (OSError, ValueError):
        return []


def _first_line(script: str) -> str:
    s = re.split(r'(?<=[.!?])\s+', re.sub(r'\*', '', script or '').strip(), maxsplit=1)
    return s[0] if s and s[0] else ''


def _read(f: Path) -> dict:
    try:
        return json.loads(f.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}


def collect(src: Path) -> list[dict]:
    """Every video of an old outputs folder that YouTube has (a published.json receipt)."""
    out = []
    for pub in sorted(list(src.glob('Daily/*/*/published.json')) + list(src.glob('Extra/*/*/published.json'))):
        folder, day_dir = pub.parent, pub.parent.parent
        if not re.fullmatch(r'[SL]\d{8}(_\d+)?', folder.name):
            continue
        receipt, job = _read(pub), _read(day_dir / 'jobs' / f'{folder.name}.json')
        if not receipt.get('video_id') and not receipt.get('url'):
            continue
        out.append({'id': folder.name, 'platform': 'youtube', 'day': day_dir.name,
                    'format': job.get('format') or ('long' if folder.name.startswith('L') else 'short'),
                    'title': receipt.get('title') or job.get('title', ''), 'first_line': _first_line(job.get('script', '')),
                    'video_id': receipt.get('video_id', ''), 'publish_at': receipt.get('publish_at') or '',
                    'special': day_dir.parent.name == 'Extra'})
    return out


def import_from(src: Path, data: Path | None = None) -> dict:
    """Merge an old installation's published videos and TikTok record into this installation (by id: re-running
    never duplicates). Returns counts."""
    src, data = Path(src), Path(data or DATA)
    have = {(e['platform'], e['id']) for e in load(data)}
    new = [e for e in collect(src) if (e['platform'], e['id']) not in have]
    entries = load(data) + new
    path(data).parent.mkdir(parents=True, exist_ok=True)
    path(data).write_text(json.dumps(entries, indent=1, ensure_ascii=False), encoding='utf-8')
    tt_src, tt_dst = src / 'TikTok' / 'posted.json', data / 'TikTok' / 'posted.json'
    tiktok = 0
    if tt_src.exists():
        old, cur = json.loads(tt_src.read_text(encoding='utf-8') or '[]'), (json.loads(tt_dst.read_text(encoding='utf-8'))
                                                                             if tt_dst.exists() else [])
        ids = {p.get('id') for p in cur}
        add = [p for p in old if p.get('id') not in ids]
        tt_dst.parent.mkdir(parents=True, exist_ok=True)
        tt_dst.write_text(json.dumps(cur + add, indent=1, ensure_ascii=False), encoding='utf-8')
        tiktok = len(add)
    return {'youtube_added': len(new), 'youtube_total': len(entries), 'tiktok_added': tiktok}


# ---------------- used by the writer and the posting planner ----------------
def titles(data: Path | None = None) -> list[str]:
    return [e['title'] for e in load(data) if e.get('title')]


def openings(days: int = 14, data: Path | None = None, today: dt.date | None = None) -> list[str]:
    cut = (today or dt.date.today()) - dt.timedelta(days=days)
    out = []
    for e in load(data):
        try:
            if dt.date.fromisoformat(e['day']) >= cut and e.get('first_line'):
                out.append(e['first_line'])
        except (KeyError, ValueError):
            pass
    return out


def youtube_times(fmt: str, data: Path | None = None) -> list[tuple[str, dt.datetime]]:
    """(id, posting time) of imported daily videos of this format (special orders keep their own times)."""
    out = []
    for e in load(data):
        if e.get('platform') == 'youtube' and e.get('format') == fmt and not e.get('special') and e.get('publish_at'):
            try:
                out.append((e['id'], dt.datetime.strptime(e['publish_at'], FMT)))
            except ValueError:
                pass
    return out


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['import'] and len(a) == 2:
        print(json.dumps(import_from(Path(a[1])), indent=1))
    else:
        for e in load():
            print(f"{e['day']}  {e['id']:<14} {e['format']:<5} {e['title'][:70]}")
