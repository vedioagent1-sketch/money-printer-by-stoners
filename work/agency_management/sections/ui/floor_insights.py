"""What the factory did for one video, for the Factory Floor: its own code fixes, review rounds, the every-picture
check, picture allowance, repair rounds, service health and the names said from the pronunciation list.
Read-only: only files the factory already writes; never opens a browser or calls an AI."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .shared import jload

PATHS = re.compile(r'(?:[A-Za-z]:)?(?:/[\w.@~-]+){2,}/?')
REVIEW_ROUNDS = 2
BROWSER_DOWN = re.compile(r'session start failed|connection pool|Connection refused|URLError', re.I)
LIMIT = re.compile(r'hit your .{0,20}limit|usage limit|limit reached|quota', re.I)


def _d(v: object) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _l(v: object) -> list[Any]:
    return v if isinstance(v, list) else []


def _txt(v: object, n: int = 260) -> str:
    return PATHS.sub('…', ' '.join(str(v or '').split()))[:n]


def _tail(path: Path, lines: int = 400) -> list[dict[str, Any]]:
    try:
        with path.open('rb') as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 200_000))
            rows = fh.read().decode('utf-8', 'replace').splitlines()[-lines:]
    except OSError:
        return []
    out = []
    for r in rows:
        try:
            out.append(json.loads(r))
        except ValueError:
            continue
    return out


def fixes(studio_dir: Path, limit: int = 12) -> list[dict[str, Any]]:
    """The factory's own code fixes (self-fix records), newest first, for every video."""
    out = []
    for f in sorted((studio_dir / 'selffix').glob('*.json'), reverse=True)[:limit]:
        r = _d(jload(f))
        answers = [a for a in _l(r.get('answers')) if isinstance(a, str)]
        out.append({'at': str(r.get('started') or '')[:19], 'video': _txt(r.get('video'), 40),
                    'stage': _txt(r.get('stage'), 30), 'agent': _txt(r.get('agent'), 20),
                    'result': _txt(r.get('result'), 20), 'why': _txt(r.get('why'), 320),
                    'problem': _txt(r.get('error'), 220), 'files': len(_l(r.get('files'))),
                    'claude_limit': any(a.startswith('[claude]') and LIMIT.search(a) for a in answers),
                    'tests_before': _d(r.get('tests_before')).get('passed'),
                    'tests_after': _d(r.get('tests_after')).get('passed')})
    return out


def _shots(folder: Path) -> list[dict[str, Any]]:
    sb = jload(folder / 'storyboard.json')
    return [s for s in (_d(sb).get('shots') if isinstance(sb, dict) else _l(sb)) or [] if isinstance(s, dict)]


def _key_at(shots: list[dict[str, Any]], at: object) -> str | None:
    try:
        t = float(at)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    hit = next((s for s in shots if float(s.get('start') or 0) <= t < float(s.get('end') or 0)), None)
    key = Path(str(_d(hit).get('src') or '')).stem
    return key if re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,31}', key) else None


def reviews(folder: Path, limit: int = 12) -> list[dict[str, Any]]:
    """Every full-video review round, oldest first, with each complaint tied to its picture."""
    shots, inbox = _shots(folder), folder / 'art' / 'inbox'
    out = []
    for r in _l(jload(folder / 'review.json'))[-limit:]:
        r = _d(r)
        at = str(r.get('at') or '')[:19]
        items = []
        for d in _l(r.get('defects'))[:20]:
            d = _d(d)
            key = None if str(d.get('root_cause')) == 'motion' else _key_at(shots, d.get('start'))
            changed = False
            if key:
                try:
                    from datetime import datetime
                    changed = datetime.fromtimestamp((inbox / f'{key}.png').stat().st_mtime).isoformat() > at
                except OSError:
                    pass
            items.append({'severity': _txt(d.get('severity'), 12), 'kind': _txt(d.get('root_cause'), 16),
                          'note': _txt(d.get('note'), 300), 'key': key, 'redrawn': changed})
        out.append({'at': at, 'score': r.get('total') if isinstance(r.get('total'), (int, float)) else None,
                    'decision': _txt(r.get('decision'), 16), 'defects': items})
    return out


SCORE = re.compile(r'(\d{4}-\d\d-\d\dT\d\d:\d\d)[^"]*?review (PASS|HOLD|REVISE) \((\d+(?:\.\d+)?)/100')


def scores(folder: Path, studio_dir: Path | None = None) -> list[dict[str, Any]]:
    """Every review score of this video, oldest first (from the review report and the repair log)."""
    seen: dict[str, dict[str, Any]] = {}
    texts = []
    try:
        texts.append((folder / 'reports' / 'review.md').read_text(encoding='utf-8', errors='replace'))
    except OSError:
        pass
    for row in _tail(folder / 'interventions.jsonl', 2000):
        texts.append(f"{row.get('at') or row.get('ts') or ''} {row.get('detail') or ''}")
    if studio_dir is not None:
        for f in sorted((studio_dir / 'selffix').glob('*.json'))[-60:]:
            r = _d(jload(f))
            if r.get('video') == folder.name:
                texts.append(f"{r.get('started') or ''} {r.get('error') or ''}")
    for r in _d(jload(folder / 'reports' / 'selffix.json')).values():
        texts.append(f"{_d(r).get('at') or ''} {_d(r).get('error') or ''}")
    for r in _l(jload(folder / 'review.json')):
        r = _d(r)
        if isinstance(r.get('total'), (int, float)):
            texts.append(f"{r.get('at')} review {r.get('decision')} ({r.get('total')}/100")
    for t in texts:
        for m in SCORE.finditer(t):
            seen.setdefault(m.group(1), {'at': m.group(1), 'decision': m.group(2), 'score': float(m.group(3))})
    out = sorted(seen.values(), key=lambda x: x['at'])
    dedup = [x for i, x in enumerate(out) if not i or (x['score'], x['decision']) != (out[i - 1]['score'], out[i - 1]['decision'])
             or x['at'][:15] != out[i - 1]['at'][:15]]
    return dedup[-30:]


def picture_check(folder: Path) -> dict[str, Any]:
    st = _d(jload(folder / 'art' / 'picture_check.json'))
    last = _d(st.get('last'))
    items = {k: {'ok': bool(_d(v).get('ok')), 'problem': _txt(_d(v).get('problem'), 20),
                 'fix': _txt(_d(v).get('fix'), 200)} for k, v in last.items()
             if isinstance(k, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,31}', k)}
    briefs = _d(jload(folder / 'art' / 'sharpened.json'))
    return {'checked': len(_d(st.get('checked'))), 'items': items,
            'redrawn': [k for k in _l(st.get('redrawn')) if isinstance(k, str)][:200],
            'unfixed': [k for k in _l(st.get('unfixed')) if isinstance(k, str)][:200],
            'briefs': {'checked': len(briefs), 'rewritten': sum(1 for v in briefs.values() if not _d(v).get('ok', True))},
            'at': str(st.get('at') or '')[:19]}


def allowance(folder: Path) -> dict[str, Any]:
    used = 0
    for f in (folder / 'art' / 'raw').glob('*.json'):
        if f.name.endswith('.prompt.txt'):
            continue
        if _d(jload(f)).get('sent', True) is not False and not _d(jload(f)).get('limit') and not _d(jload(f)).get('failed'):
            used += 1
    extra = int(_d(jload(folder / 'art' / 'extra_pictures.json')).get('images') or 0)
    base = _d(jload(folder / 'art_receipts.json')).get('budget')
    base = int(base) if isinstance(base, int) else None
    rounds = int(_d(jload(folder / 'art' / 'review_repair.json')).get('rounds') or 0)
    return {'used': used, 'limit': base, 'extra': extra, 'repair_rounds': rounds, 'repair_max': REVIEW_ROUNDS}


def health(folder: Path, studio_dir: Path) -> dict[str, Any]:
    """Green/red from the factory's own latest records: picture browser, Claude, Codex."""
    raws = sorted((folder / 'art' / 'raw').glob('*.json'))[-4:]
    recent = [_d(jload(f)) for f in raws]
    browser = {'ok': True, 'note': 'pictures reach ChatGPT'}
    if recent and all(BROWSER_DOWN.search(str(r.get('error') or '')) for r in recent):
        browser = {'ok': False, 'note': 'the browser connection is not reachable - pictures are not being sent'}
    if not recent:
        browser = {'ok': None, 'note': 'no picture requests yet'}
    hosts: dict[str, dict[str, Any]] = {}
    for row in _tail(studio_dir / 'usage.jsonl'):
        h = row.get('host')
        if h in ('claude', 'codex'):
            hosts[h] = row
        fb = str(row.get('fallback') or '')
        if fb.startswith('claude') and LIMIT.search(fb):
            hosts['claude_limit'] = {'at': row.get('at'), 'note': _txt(fb.split(':', 1)[-1], 120)}
    out: dict[str, Any] = {'browser': browser}
    for h in ('claude', 'codex'):
        last = hosts.get(h)
        if not last:
            out[h] = {'ok': None, 'note': 'not used yet'}
            continue
        ok = bool(last.get('ok'))
        note = 'working' if ok else 'last call failed'
        lim = hosts.get('claude_limit') if h == 'claude' else None
        if h == 'claude' and not ok and lim and str(lim.get('at')) >= str(last.get('at') or '')[:10]:
            note = 'out of its limit - ' + lim['note']
        out[h] = {'ok': ok, 'note': note, 'at': str(last.get('at') or '')[:16]}
    return out


def names(folder: Path, limit: int = 40) -> list[dict[str, str]]:
    """Names in this script that are said from the pronunciation list (or the script's own respellings)."""
    sc = _d(jload(folder / 'script.json'))
    text = ' '.join(str(_d(c).get('text') or '') for c in _l(sc.get('chapters')))
    if not text:
        return []
    from studio.pro import names as nm
    rules = {**nm.found(text), **{k: v for k, v in _d(sc.get('spoken')).items() if isinstance(v, str) and k in text}}
    return [{'name': _txt(k, 60), 'say': _txt(v, 60), 'source': 'script' if k in _d(sc.get('spoken')) else 'your list'}
            for k, v in sorted(rules.items())][:limit]


STAGES = ('research', 'script', 'art', 'animate', 'voice', 'render', 'review', 'shorts', 'package', 'upload')
STEM = re.compile(r'(\d{8})-(\d{6})-([A-Za-z][A-Za-z0-9_-]{0,31})$')


def _stamp(stem: str) -> str:
    m = STEM.match(stem)
    if not m:
        return ''
    d, t = m.group(1), m.group(2)
    return f'{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:]}'


def _kind(line: str) -> str:
    low = line.lower()
    if re.search(r'error|failed|held|refus|cannot|could not|traceback|not reachable', low):
        return 'problem'
    if 'picture check' in low:
        return 'check'
    if re.search(r'drawing|drawn|chatgpt|picture|artwork|sheet', low):
        return 'picture'
    if re.search(r'render|shot|mux|joining|soundtrack', low):
        return 'render'
    if re.search(r'review|score|/100', low):
        return 'review'
    return 'step'


def activity(folder: Path, studio_dir: Path, state: dict[str, Any] | None = None, limit: int = 60) -> dict[str, Any]:
    """The factory's logs for this video as one feed: the running step's own log (live lines), every AI call
    (Claude/Codex, with fallbacks), every picture request to ChatGPT, every self-fix and its log."""
    vid = folder.name
    stages = _d(_d(state).get('stages'))
    live_stage = next((s for s in STAGES if _d(stages.get(s)).get('status') == 'running'), None)
    live: list[dict[str, str]] = []
    if live_stage:
        try:
            raw = (folder / 'reports' / f'{live_stage}.log').read_text(encoding='utf-8', errors='replace')
            lines = [ln for ln in raw.splitlines() if ln.strip() and not ln.startswith(('{', 'Traceback', '  '))]
            live = [{'text': _txt(ln, 220), 'kind': _kind(ln)} for ln in lines[-14:]]
        except OSError:
            pass
    events: list[dict[str, str]] = []
    for row in _tail(studio_dir / 'usage.jsonl', 3000):
        if row.get('video') != vid:
            continue
        host = 'Codex' if row.get('host') == 'codex' else 'Claude' if row.get('host') == 'claude' else _txt(row.get('host'), 20)
        ok = bool(row.get('ok'))
        fb = str(row.get('fallback') or '')
        stage = _txt(row.get('stage'), 20)
        text = f"{host} {'answered' if ok else 'failed'} for {stage}" + ('' if ok or host != 'Claude' else ' - Codex next')
        if fb and ok:
            if events and events[-1].get('_stage') == stage and events[-1]['kind'] == 'problem':
                events.pop()                     # the failed first try is shown in this line instead
            why = 'out of its limit' if LIMIT.search(fb) else 'failed'
            text = f"Claude {why} → {host} answered for {stage}"
        if row.get('ms'):
            text += f" · {int(row['ms']) // 1000}s"
        events.append({'at': str(row.get('at') or '')[:19], 'kind': 'ai' if ok else 'problem', 'text': text, '_stage': stage})
    for f in sorted((folder / 'art' / 'raw').glob('*.json'))[-80:]:
        r = _d(jload(f))
        key = _txt(r.get('key'), 32)
        at = _stamp(f.stem)
        if not at:
            continue
        who = 'Codex' if r.get('host') == 'codex-image' else 'ChatGPT'
        if r.get('images'):
            text, kind = f'{who} drew picture {key}', 'picture'
        elif r.get('sent') is False:
            text, kind = f'picture {key} not sent: ' + _txt(r.get('error'), 120), 'problem'
        elif r.get('refused'):
            text, kind = f'{who} refused picture {key}', 'problem'
        elif r.get('limit') and who == 'Codex':
            text, kind = f'Codex at its usage limit on {key} - the browser draws it (not charged)', 'wait'
        elif r.get('limit'):
            until = str(r.get('limit_until') or '')[11:16]
            text, kind = (f'ChatGPT daily picture limit on {key} - drawing waits' + (f' until {until}' if until else '')
                          + ' (not charged)'), 'wait'
        elif r.get('failed'):
            text, kind = f'{who} failed to draw {key} - it is drawn again (not charged)', 'problem'
        else:
            text, kind = f'picture {key} requested: ' + (_txt(r.get('error'), 80) or 'waiting'), 'picture'
        events.append({'at': at, 'kind': kind, 'text': text, 'key': key})
    for rec in fixes(studio_dir, 40):
        if rec['video'] == vid:
            events.append({'at': rec['at'], 'kind': 'fix' if rec['result'] == 'fixed' else 'problem',
                           'text': f"Self-fix ({rec['agent'] or '-'}) {rec['result']}: {rec['why']}"})
    for row in _tail(folder / 'interventions.jsonl', 400):
        at = str(row.get('at') or row.get('ts') or '')[:19]
        if at:
            by = _txt(row.get('by'), 40)
            events.append({'at': at, 'kind': 'fix' if 'factory' in by or row.get('kind') == 'fix' else 'step',
                           'text': f"{by}: " + _txt(row.get('detail') or row.get('what'), 200)})
    for row in _tail(studio_dir / 'engine_events.jsonl', 2000):      # the engine's own decisions for this video
        if row.get('video') == vid and row.get('at'):
            line = re.sub(r'^\S+ \S+ ', '', str(row.get('text') or ''))
            low = line.lower()
            kind = ('wait' if re.search(r'waits|usage limit|paused|no internet', low) else
                    'fix' if re.search(r'self-repair|self-fix', low) else
                    'problem' if re.search(r'failed', low) else 'step')
            events.append({'at': str(row['at'])[:19], 'kind': kind, 'text': 'Engine: ' + _txt(line, 220)})
    for e in events:
        e.pop('_stage', None)
    events.sort(key=lambda e: e['at'], reverse=True)
    waiting = next(({'stage': sid, 'reason': _txt(_d(stages.get(sid)).get('wait_reason'), 220),
                     'until': str(_d(stages.get(sid)).get('retry_at') or '')[:16]}
                    for sid in STAGES if _d(stages.get(sid)).get('status') == 'waiting'), None)
    return {'stage': live_stage, 'live': live, 'events': events[:limit], 'waiting': waiting}


def build(folder: Path, studio_dir: Path, state: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, fn in (('fixes', lambda: fixes(studio_dir)), ('reviews', lambda: reviews(folder)),
                     ('scores', lambda: scores(folder, studio_dir)),
                     ('picture_check', lambda: picture_check(folder)), ('allowance', lambda: allowance(folder)),
                     ('health', lambda: health(folder, studio_dir)), ('names', lambda: names(folder)),
                     ('activity', lambda: activity(folder, studio_dir, state))):
        try:
            out[name] = fn()
        except Exception:                        # noqa: BLE001 - one unreadable record never blanks the page
            out[name] = None
    return out
