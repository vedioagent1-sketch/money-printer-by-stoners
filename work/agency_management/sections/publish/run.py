"""Execution entry points for the publish section."""
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from sections.engine.context import Ctx, Skip, _tail, Hold
from studio import legacy
from studio.resources import Wait, is_wait
from studio.state import read_json

STOCK = ('one word', 'yes or no', 'smash that like', 'you won t believe', 'like and subscribe')
UPLOAD_TIMEOUT = 45 * 60


def package(ctx: Ctx) -> str:
    """Hard rules block upload; style notes are only reported. YouTube: title <= 100, #Shorts, AI disclosure on."""
    from sections.writing.editorial_v2 import diagnostic_problem
    why = diagnostic_problem(ctx.dir)
    if why:
        raise Hold(why)
    up = read_json(ctx.dir / 'upload.json') or {}
    hard, notes = [], []
    title = (up.get('title') or '').strip()
    if not title or len(title) > 100:
        hard.append(f'title length {len(title)} (1-100)')
    if up.get('format') == 'short' and not title.endswith('#Shorts'):
        hard.append('Short title must end with #Shorts')
    if not (up.get('description') or '').strip():
        hard.append('empty description')
    if up.get('ai_disclosure') is not True:
        hard.append('AI disclosure is not on (owner rule: AI label stays on)')
    f = Path(up.get('file') or '')
    if not f.is_file() or f.stat().st_size < 100_000:
        hard.append(f'video file missing or tiny: {f}')
    first = (up.get('description') or '').split('\n')[0]
    if len(first) < 20:
        notes.append('first description line is very short (no hook)')
    words = ' '.join(re.sub(r'[^a-z0-9 ]', ' ', (title + ' ' + (up.get('description') or '')).lower()).split())
    notes += [f'stock phrase "{p}"' for p in STOCK if p in words]
    if len(re.sub(r'#\S+', '', title).strip()) > 70:
        notes.append('title over 70 characters is cut off on phones')
    # the publishing kit (studio/pro/publish_kit.py): reported, never blocking
    if up.get('format') == 'long' and '\n0:00 ' not in '\n' + (up.get('description') or ''):
        notes.append('long video without chapters (0:00 ...) in the description')
    for key, what in (('subtitles', 'subtitle file'), ('credits', 'CREDITS.md source list')):
        if not (up.get(key) and Path(up[key]).is_file()):
            notes.append(f'no {what}')
    ctx.log('package.notes.md', '\n'.join(f'- {n}' for n in notes) or '- no style notes')
    if hard:
        raise RuntimeError('packaging check: ' + '; '.join(hard))
    return f'{len(notes)} style notes' if notes else 'ok'


def extra_time(folder: Path) -> dt.datetime:
    job = read_json(folder.parent / 'jobs' / f'{folder.name}.json') or {}
    at = job.get('publish_at')
    try:
        return dt.datetime.strptime(at, '%Y-%m-%d %H:%M') if at else dt.datetime.now()
    except (ValueError, TypeError):
        return dt.datetime.now()


def extra_post(folder: Path) -> bool:
    job = read_json(folder.parent / 'jobs' / f'{folder.name}.json') or {}
    return job.get('post', True) is not False


def publish_time(ctx: Ctx, now: dt.datetime | None = None) -> str:
    """'' = publish now, else Studio's "Schedule" time.
    Daily videos: the next free posting time of the owner's YouTube setting (studio/slots.py - so many per day, at
    these times; extras queue into the next days). Special orders keep their own time (factory.extra_time)."""
    now = now or dt.datetime.now()
    if ctx.st.get('extra'):
        at = extra_time(ctx.dir) or now
    else:
        from studio import platforms, slots
        yt = platforms.load(ctx.cfg)['youtube']
        fmt = 'long' if ctx.dir.name.startswith('L') else 'short'
        n, times = (yt['long_per_day'], yt['long_times']) if fmt == 'long' else (yt['shorts_per_day'], yt['short_times'])
        at = slots.next_slot(times, n, slots.youtube_booked(ctx.cfg.root, fmt, exclude=ctx.dir), now)
        if at is None:
            raise Wait(f'no free YouTube posting time for this {fmt} within {slots.HORIZON_DAYS} days '
                       f'(posting {n} a day) - it waits in the queue')
    return at.strftime('%Y-%m-%d %H:%M') if at > now + dt.timedelta(minutes=20) else ''


def upload(ctx: Ctx, schedule: Callable[[Ctx], str] = publish_time) -> str:
    """Upload once, never twice. The intent is recorded before the platform action (release.py); an attempt that ends
    without a clear answer leaves the release 'unknown' and every retry is held until it is reconciled."""
    from studio import release
    pub = ctx.dir / 'published.json'
    if pub.exists():
        return 'already published (published.json) - not uploaded again'
    snap_f = ctx.dir / 'creative_profile.json'
    if snap_f.exists() and (json.loads(snap_f.read_text(encoding='utf-8')).get('payload') or {}).get('qualification_sample'):
        raise Skip('qualification sample for the owner\'s style approval: never published')
    if ctx.st.get('extra') and not extra_post(ctx.dir):
        raise Skip('special Short ordered as "create only": stays here for download')
    up = read_json(ctx.dir / 'upload.json') or {}
    video = Path(up.get('file') or ctx.dir / 'video.mp4')
    from studio import editorial
    held = editorial.hold_reason(ctx.dir, video, {s['id'] for s in ctx.st.get('pipeline', [])}, ctx.cfg.root)
    if held:
        raise Wait(held)
    from studio import preflight
    preflight.require(ctx.dir, 'youtube', ctx.cfg, {s['id'] for s in ctx.st.get('pipeline', [])})   # before any side effect
    at = schedule(ctx)
    try:
        release.intend(ctx.dir, video, at, up.get('title', ''))
    except release.Blocked as exc:
        raise Wait(f'held: {exc}')
    try:
        p = subprocess.run([sys.executable, str(legacy.AGENCY / 'youtube_upload.py'), str(ctx.dir / 'upload.json')] + ([at] if at else []),
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=str(legacy.AGENCY),
                           timeout=UPLOAD_TIMEOUT)
    except subprocess.TimeoutExpired:
        release.unknown(ctx.dir, f'uploader gave no answer within {UPLOAD_TIMEOUT // 60} min')
        raise Wait('held: upload outcome unknown - reconcile before any retry (python -m studio release)')
    ctx.log('upload.out.log', f'publish_at={at or "now"}\n--- stdout\n{p.stdout}\n--- stderr\n{p.stderr}\n[exit {p.returncode}]\n')
    out = (p.stdout or '') + (p.stderr or '')
    if p.returncode == 3 and 'release guard refused' in out:      # youtube_upload.GUARD_EXIT: nothing was sent
        from sections.engine.context import Hold
        release.not_sent(ctx.dir, 'release guard refused before submission')
        raise Hold('upload refused before anything was sent: ' + _tail(out, 400))
    if p.returncode:
        if is_wait(out):                      # the browser was unreachable: nothing reached the platform
            raise Wait('browser (neo) not reachable')
        release.unknown(ctx.dir, _tail(out, 300))     # it may have failed after the file was accepted
        raise RuntimeError('youtube_upload.py failed (release held until reconciled): ' + _tail(out, 800))
    if not pub.exists():
        release.unknown(ctx.dir, 'uploader exited 0 but wrote no published.json')
        raise RuntimeError('uploader exited 0 but wrote no published.json')
    receipt = read_json(pub) or {}
    release.submitted(ctx.dir, receipt.get('video_id') or '?', at or None)
    if receipt.get('public') and receipt.get('video_id'):
        release.verify_public(ctx.dir)
    return f'scheduled for {at}' if at else 'published now'


def extra_schedule(n_new: int, post: bool, now: dt.datetime | None = None, slots: tuple[int, ...] | None = None) -> list[str]:
    """Publish times for N new special Shorts: first when ready, then ~every 2 h, 45+ min away from the daily slots.
    Same rule as factory.extra(); kept as a pure function so it can be tested."""
    now = now or dt.datetime.now()
    if slots is None:
        from studio.platforms import DEFAULTS
        youtube = DEFAULTS['youtube']
        slots = tuple(int(value.split(':')[0]) for value in youtube['short_times'] + youtube['long_times'])
    taken = [dt.datetime.combine(now.date() + dt.timedelta(days=k), dt.time(h)) for k in (0, 1) for h in slots]
    at, out = now + dt.timedelta(minutes=40), []
    for i in range(n_new):
        if not post or i == 0:
            out.append('')
            continue
        at += dt.timedelta(hours=2)
        while any(abs((at - t).total_seconds()) < 45 * 60 for t in taken):
            at += dt.timedelta(minutes=15)
        out.append(at.strftime('%Y-%m-%d %H:%M'))
    return out


def posted_extras_today(cfg: Any, today: dt.date | None = None) -> list[Path]:
    today = today or dt.date.today()
    d = cfg.extra / str(today) / 'jobs'
    return [j for j in d.glob('*.json') if json.loads(j.read_text(encoding='utf-8-sig')).get('post', True) is not False] if d.exists() else []
