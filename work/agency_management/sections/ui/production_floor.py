"""Read-only, owner-session-scoped artwork and render events for the Factory Floor."""
from __future__ import annotations

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any
import json
import re
from urllib.parse import urlencode

from . import context, floor_insights, releases, reports
from .http import HttpError
from .shared import jload

ART = re.compile(r'(?:sheet|[A-Za-z][A-Za-z0-9_-]{0,31})', re.ASCII)
JOB = re.compile(r'L\d{8}(?:_\d+)?', re.ASCII)
PHASES = {'start', 'shots', 'joining', 'soundtrack', 'muxing', 'complete'}


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_inbox(folder: Path) -> Path | None:
    try:
        target = (folder / 'art' / 'inbox').resolve(strict=True)
        if target.is_dir() and target.is_relative_to(folder.resolve()):
            return target
    except (ValueError, OSError, RuntimeError):
        pass
    return None


def _ref_folder(job: object) -> Path:
    if not isinstance(job, str) or not job or len(job) > 90:
        raise HttpError(422, 'invalid video ID')
    if '/' not in job:
        if not JOB.fullmatch(job):
            raise HttpError(422, 'invalid video ID')
        ws = context.current()
        matches = []
        for base in (ws.daily, ws.extra):
            for f in base.glob(f'????-??-??/{job}'):
                try:
                    matches.append(releases.resolve(releases.ref_of(f))[0])
                except HttpError:
                    continue
        if not matches:
            raise HttpError(404, 'video not found')
        if len(matches) != 1:
            raise HttpError(422, 'video ID is ambiguous; use its full reference')
        folder = matches[0]
    else:
        folder, _ = releases.resolve(job)
    if not JOB.fullmatch(folder.name):
        raise HttpError(404, 'comic video not found')
    return folder


def _recent() -> tuple[Path | None, dict[str, Any]]:
    jobs = [(f, s) for f, s in reports.studio_states() if JOB.fullmatch(f.name) and isinstance(s, dict)]
    jobs.sort(key=lambda row: (row[1].get('status') == 'running', str(row[1].get('updated') or ''), row[0].name),
              reverse=True)
    for folder, state in jobs:
        if not _dict(state.get('stages')).get('art') and not (folder / 'art_plan.json').is_file():
            continue
        try:
            return _ref_folder(releases.ref_of(folder)), state
        except HttpError:
            continue
    return None, {}


def _files(folder: Path) -> list[tuple[int, str, str]]:
    inbox = _safe_inbox(folder)
    if inbox is None:
        return []
    rec = _dict(_dict(jload(folder / 'art_receipts.json')).get('pictures'))
    items = []
    for f in inbox.glob('*.png'):
        if not ART.fullmatch(f.stem) or f.is_symlink():
            continue
        try:
            st = f.stat()
            if not f.is_file() or not 32 < st.st_size <= 32 << 20:
                continue
            # A known failed receipt is not a completed artefact. Older jobs may have already-saved art without receipts.
            if f.stem in rec and not _dict(rec.get(f.stem)).get('ok'):
                continue
            # The browser receives a URL and revision only, never an absolute source path or browser receipt.
            rev = f'{st.st_mtime_ns:x}-{st.st_size:x}'
            items.append((st.st_mtime_ns, f.stem, rev))
        except OSError:
            continue
    return sorted(items)


def _progress(folder: Path, stages: dict[str, Any]) -> dict[str, Any]:
    stage = _dict(stages.get('render'))
    status = stage.get('status')
    rec = _dict(jload(folder / 'reports' / 'render_progress.json'))
    phase, done, total, shot, chapter, layout, artwork_key = (None,) * 7
    if rec.get('started') and rec.get('started') == stage.get('started') and rec.get('phase') in PHASES:
        phase = rec['phase']
        m, n = rec.get('done'), rec.get('total')
        if type(m) is int and type(n) is int and 0 <= m <= n <= 20000 and n:
            done, total = m, n
        sh = rec.get('shot')
        if type(sh) is int and total and 0 < sh <= total:
            shot = sh
        raw = rec.get('chapter')
        chapter = raw if isinstance(raw, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,32}', raw) else None
        layout = rec.get('layout') if rec.get('layout') in ('long', 'short') else None
        art = rec.get('artwork_key')
        artwork_key = art if isinstance(art, str) and ART.fullmatch(art) else None
    if status == 'done':
        phase = 'complete'
    elif status == 'failed':
        phase = 'blocked'
    return {'active': status == 'running', 'phase': phase, 'done': done, 'total': total,
            'shot': shot, 'chapter': chapter, 'layout': layout, 'artwork_key': artwork_key}


STAGE_NAMES = {'research': 'Research', 'script': 'Script', 'art': 'Artwork', 'animate': 'Animation', 'voice': 'Narration',
               'render': 'Render', 'review': 'Quality review', 'shorts': 'Shorts', 'package': 'Package', 'upload': 'Publishing'}
REPORT_LINE = re.compile(r'^- (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)[^:]*: (.+)$')
PATHS = re.compile(r'(?:[A-Za-z]:)?(?:/[\w.@~-]+){2,}/?')


def _clean(text: object, limit: int = 240) -> str:
    """One readable line for the browser: no local paths, no runaway length."""
    out = PATHS.sub('…', ' '.join(str(text or '').split()))
    return out if len(out) <= limit else out[:limit - 1].rstrip() + '…'


def _who(by: str) -> str:
    low = by.lower()
    if 'claude' in low:
        return 'claude'
    if low.startswith('owner'):
        return 'owner'
    if low.startswith('operator'):
        return 'operator'
    return 'factory_fix' if 'factory' in low else 'owner'


def _timeline(folder: Path, limit: int = 40) -> list[dict[str, str]]:
    """What happened to this video, newest first, in plain words: problems the factory caught (a stage stopped or was
    held), repairs it made on its own, fixes Claude deployed, and the owner's stops and re-runs (owner, 4 Dec 2026:
    the dashboard must show this without asking)."""
    items: list[dict[str, str]] = []

    def add(at: object, who: str, text: str) -> None:
        if isinstance(at, str) and re.match(r'\d{4}-\d\d-\d\dT\d\d:\d\d', at) and text:
            items.append({'at': at[:19], 'who': who, 'text': _clean(text)})

    try:
        lines = (folder / 'interventions.jsonl').read_text(encoding='utf-8').splitlines()[-400:]
    except OSError:
        lines = []
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        by, kind = str(rec.get('by') or ''), str(rec.get('kind') or '')
        who = 'factory_check' if kind == 'self_fix_failed' else _who(by)
        if 'what' in rec:
            text = str(rec['what'])
        elif kind == 'retry':
            text = 'Stopped stage given fresh tries'
        else:
            text = str(rec.get('detail') or kind)
        if who == 'owner':
            text = text.replace(' from My channel', '')
        add(rec.get('at'), who, text[:1].upper() + text[1:])
    reworded = _dict(jload(folder / 'art' / 'reworded.json'))
    for key, rec in reworded.items():
        rec = _dict(rec)
        if ART.fullmatch(str(key)):
            why = str(rec.get('why') or 'it failed').rstrip('.')
            add(rec.get('at'), 'factory_fix', f'Picture {key} failed ({why}). The factory reworded its prompt and drew it '
                                              'again on its own.')
    for stage, name in STAGE_NAMES.items():
        try:
            text = (folder / 'reports' / f'{stage}.md').read_text(encoding='utf-8')
        except OSError:
            continue
        for line in text.splitlines():
            m = REPORT_LINE.match(line)
            if m and 'stopped by the owner' not in m.group(2):
                msg = m.group(2).replace('HELD: ', '').strip().rstrip(':')
                add(m.group(1), 'factory_check', f'{name} stopped: {msg}')
    items.sort(key=lambda x: x['at'], reverse=True)
    return items[:limit]


def snapshot(job: str | None = None) -> dict[str, Any]:
    if job is None:
        folder, state = _recent()
        if folder is None:
            return {'job': None}
    else:
        folder = _ref_folder(job)
        state = _dict(jload(folder / 'state.json'))
    stages = _dict(state.get('stages'))
    stage, current = reports.studio_current(state)
    cur = _dict(current)
    replanning = state.get('owner_remake') is True and stage == 'script'
    files = [] if replanning else _files(folder)
    progress = _dict(jload(folder / 'reports' / 'progress.json'))
    started, reported = cur.get('started'), progress.get('at')
    stage_note = ''
    if (stage in ('research', 'script') and cur.get('status') == 'running' and progress.get('stage') == stage
            and isinstance(started, str) and isinstance(reported, str) and reported >= started
            and isinstance(progress.get('note'), str)):
        stage_note = progress['note'][:300]
    ref = releases.ref_of(folder)
    artwork = [{'key': k, 'rev': rev,
                'url': '/api/v2/production-floor/image?' + urlencode({'job': ref, 'key': k, 'rev': rev})}
               for _, k, rev in files[-48:]]
    rv = _dict(stages.get('review'))
    score = _dict(_dict(jload(folder / 'creative_qc.json')).get('score'))
    decision = score.get('decision')
    message = (f'{decision}: {score.get("total")}/100' if decision in ('PASS', 'HOLD', 'REVISE')
               and rv.get('status') in ('done', 'failed')
               and isinstance(score.get('total'), (int, float)) else '')
    return {'job': {'id': folder.name, 'ref': ref, 'title': str(state.get('title') or folder.name)[:160],
                    'status': state.get('status') or 'pending', 'stage': stage,
                    'stage_status': cur.get('status') or 'pending', 'stage_note': stage_note, 'artwork': artwork,
                    'artwork_total': len(files), 'render': _progress(folder, stages),
                    'review': {'status': rv.get('status') or 'pending', 'message': message},
                    'timeline': _timeline(folder),
                    'insights': floor_insights.build(folder, context.current().root / '_studio', state)}}


@lru_cache(maxsize=80)
def _jpeg(path: Path, revision: tuple[int, int]) -> bytes:
    from PIL import Image, ImageOps
    with Image.open(path, formats=['PNG']) as raw:
        if raw.width * raw.height > 24_000_000:
            raise ValueError('oversized picture')
        raw.load()
        img = ImageOps.exif_transpose(raw).convert('RGB')
        img.thumbnail((672, 448))
        out = BytesIO()
        img.save(out, format='JPEG', quality=83)
        return out.getvalue()


def image(job: object, key: object) -> bytes:
    if not isinstance(key, str) or not ART.fullmatch(key):
        raise HttpError(422, 'invalid picture ID')
    folder = _ref_folder(job)
    inbox = _safe_inbox(folder)
    if inbox is None:
        raise HttpError(404, 'picture not ready')
    p = inbox / (key + '.png')
    if not p.is_file():                  # set aside for a redraw: show the previous version until the new one lands
        old = sorted((folder / 'art' / 'replaced').glob(f'{key}-*-{key}.png'))
        replaced = (folder / 'art' / 'replaced').resolve() if old else None
        if old and old[-1].resolve().is_relative_to(replaced):
            inbox, p = replaced, old[-1]
    try:
        st = p.stat()
        if p.is_symlink() or not p.resolve().is_relative_to(inbox) or not 32 < st.st_size <= 32 << 20:
            raise ValueError('unsafe picture')
        return _jpeg(p, (st.st_mtime_ns, st.st_size))
    except (ValueError, OSError, RuntimeError):
        raise HttpError(404, 'picture not ready') from None
