"""Dashboard reports."""


import datetime as dt
import json
from pathlib import Path


from typing import Any


from .shared import HERE, LOG, jload
from . import context as ctx


STAGE_NAMES = {'research': 'Researching sources', 'script': 'Writing the chapters', 'art': 'Drawing pictures (ChatGPT)',
               'animate': 'Preparing the motion', 'shorts': 'Cutting into Shorts', 'cut': 'Taking its Short from the long video',
               'factcheck': 'Fact-check', 'plan': 'Planning shots', 'voice': 'Recording voice', 'visuals': 'Finding visuals',
               'render': 'Rendering', 'review': 'AI quality review', 'variety': 'Variety check', 'package': 'Packaging',
               'upload': 'YouTube upload', 'translate': 'German translation', 'schedule': 'TikTok scheduling', 'write': 'Writing scripts',
               'opening': 'Opening check', 'adopt': 'Reusing the English pictures', 'caption': 'TikTok caption',
               'editorial': 'Editorial review', 'align': 'Narration check'}


FIXES = HERE / 'Fix_Journal.jsonl'


ORDER = ['DETECTED', 'FIXING', 'VERIFYING', 'FIXED']


def log_events(n: Any = 4000) -> Any:
    try:
        lines = LOG.read_text(encoding='utf-8', errors='replace').splitlines()[-n:]
    except Exception:
        return []
    out = []
    for l in lines:
        try:
            out.append(json.loads(l))
        except Exception:
            pass
    return out


def ago(ts: Any) -> Any:
    try:
        s = (dt.datetime.now() - dt.datetime.fromisoformat(ts)).total_seconds()
    except Exception:
        return '?'
    return f'{int(s)}s ago' if s < 90 else f'{int(s // 60)} min ago' if s < 5400 else f'{s / 3600:.1f} h ago'


def stage_name(sid: Any) -> Any:
    return STAGE_NAMES.get(sid, sid)


def studio_states() -> Any:
    """New engine (studio, live since 20 Nov 2026): one state.json per video folder."""
    cfg = ctx.config()                     # the engine's effective configuration
    files = [*cfg.daily.glob('*/*/state.json'), *cfg.extra.glob('*/*/state.json'), *Path(cfg.tiktok_root).glob('*/state.json')]
    res = []
    for f in files:
        st = jload(f)
        if st:
            res.append((f.parent, st))
    return res


def studio_current(st: Any) -> Any:
    """(stage id, stage dict) the video is at now: the first stage that is not done/skipped."""
    for s in st.get('pipeline', []):
        cur = st.get('stages', {}).get(s['id'], {})
        if cur.get('status') not in ('done', 'skipped'):
            return s['id'], cur
    return None, {}


def video_state(folder: Any, events: Any) -> Any:
    """(label, css class, detail) for one video id."""
    vid = folder.name
    mine = [e for e in events if e.get('id') == vid]
    last = mine[-1]['event'] if mine else ''
    pub = jload(folder / 'published.json')
    if pub:
        at = pub.get('publish_at') or ''
        live = not pub.get('scheduled') or (at and dt.datetime.now() >= dt.datetime.strptime(at, '%Y-%m-%d %H:%M'))
        return ('LIVE' if live else 'SCHEDULED', 'ok' if live else 'sched', f'{at}', pub.get('url'))
    st = jload(folder / 'state.json')
    if st:   # new engine
        sid, cur = studio_current(st)
        s = cur.get('status')
        if st.get('status') == 'failed' or s == 'failed':
            err = [l for l in str(cur.get('error') or '').splitlines() if l.strip()][-1:]
            return ('FAILED', 'bad', f"{stage_name(sid)}: {err[0][:120] if err else 'see reports'}", None)
        if s == 'running':
            return ('WORKING', 'busy', f"{stage_name(sid)} (started {ago(cur.get('started', ''))})", None)
        if s == 'waiting':
            return ('WAITING', 'idle', f"{stage_name(sid)}: {cur.get('wait_reason') or ''}"[:140], None)
        if sid is None:
            return ('READY', 'sched', 'done', None)
        if cur.get('attempts'):
            return ('RETRYING', 'busy', f"{stage_name(sid)} (try {cur.get('attempts') + 1})", None)
        return ('QUEUED', 'idle', f'next: {stage_name(sid)}', None)
    if last == 'render_start':
        return ('RENDERING', 'busy', 'started ' + ago(mine[-1]['at']), None)
    if last == 'publish_start':
        return ('UPLOADING', 'busy', '', None)
    if last.endswith('failed'):
        return ('FAILED', 'bad', last.replace('_', ' '), None)
    qc = jload(folder / 'qc.json')
    if qc and not qc.get('pass'):
        return ('QC FAILED', 'bad', '; '.join(qc.get('fail_reasons') or []) or 'loudness', None)
    if (folder / 'upload.json').exists():
        return ('READY', 'sched', 'waiting to upload', None)
    return ('QUEUED', 'idle', 'not rendered yet', None)


def day_videos(day: Any, events: Any) -> Any:
    d = ctx.daily() / day
    if not d.exists():
        return []
    jobs = {p.stem: jload(p, {}) for p in sorted((d / 'jobs').glob('*.json'))}
    ids = sorted(set(jobs) | {p.name for p in d.iterdir() if p.is_dir() and p.name not in ('jobs', '_day')})
    ids.sort(key=lambda i: (i.startswith('L'), i))
    out = []
    for vid in ids:
        f = d / vid
        job = jobs.get(vid) or jload(f / 'upload.json', {}) or {}
        label, cls, detail, url = video_state(f, events)
        qc = jload(f / 'qc.json') or {}
        out.append({'id': vid, 'day': day, 'kind': 'long' if vid.startswith('L') else 'short', 'title': (job.get('title') or vid).replace('#Shorts', '').strip(),
                    'state': label, 'cls': cls, 'detail': detail or '', 'url': url, 'has_video': (f / 'video.mp4').exists(),
                    'lufs': qc.get('integrated_lufs'), 'subject': job.get('subject') or '',
                    'voice': 'ElevenLabs' if job.get('narration') and vid.startswith('L') else 'Chatterbox'})
    return out


def tiktok_list() -> Any:
    rows = jload(ctx.tiktok() / 'posted.json', []) or []
    out = []
    for r in sorted(rows, key=lambda r: r.get('slot') or r.get('scheduled_for') or r.get('at') or '', reverse=True)[:16]:
        title = r.get('title') or ''
        if not title and isinstance(r.get('out'), str):
            title = r['out'].split('title')[-1].strip('\'": }')
        when = (r.get('slot') or r.get('scheduled_for') or r.get('at', '').replace('T', ' '))[:16]
        try:
            live = dt.datetime.strptime(when, '%Y-%m-%d %H:%M') <= dt.datetime.now()
        except Exception:
            live = True
        out.append({'when': when, 'live': live, 'title': title, 'id': r.get('id', '')})
    return out


def journal(fid: Any, **kw: Any) -> Any:
    """Append/update one fix in the journal (last line per id wins). Used by Claude + the check-ins:
    journal('qc_dark', problem=..., cause=..., fix=..., status='FIXING', eta='2026-11-19 03:00')"""
    kw.update(id=fid, at=dt.datetime.now().isoformat(timespec='seconds'))
    with FIXES.open('a', encoding='utf-8') as f:
        f.write(json.dumps(kw, ensure_ascii=False) + '\n')


def fixes(events: Any) -> Any:
    """Manual fix journal + automatic incidents read from the factory log (failures and their retry state)."""
    now = dt.datetime.now()
    items: dict[str, Any] = {}
    if FIXES.exists():
        for l in FIXES.read_text(encoding='utf-8').splitlines():
            try:
                e = json.loads(l)
            except Exception:
                continue
            first = items.get(e['id'], {}).get('opened') or e['at']
            items[e['id']] = {**items.get(e['id'], {}), **e, 'opened': first}
    out = [dict(v, source='journal') for v in items.values()
           if v.get('status') != 'FIXED' or (now - dt.datetime.fromisoformat(v['at'])).total_seconds() < 36 * 3600]
    # automatic: unresolved factory failures in the last 24 h
    seen = set()
    for i, e in enumerate(events):
        ev = e.get('event', '')
        if 'fail' not in ev or (now - dt.datetime.fromisoformat(e['at'])).total_seconds() > 86400:
            continue
        key = (e.get('id'), ev)
        if key in seen:
            continue
        later = events[i:]
        if any(x.get('id') == e.get('id') and x.get('event', '').endswith('_done') for x in later):
            continue
        if ev.startswith('publish') and any(ctx.daily().glob(f"*/{e.get('id')}/published.json")):
            continue
        if ev == 'tiktok_failed' and 'phone not connected' in str(e.get('out', '')) and \
                not any(x.get('id') == e.get('id') and x.get('event') == ev and 'phone not connected' not in str(x.get('out', ''))
                        for x in events):
            continue   # only ever failed because the phone was unplugged: not a video error (factory waits for the phone)
        seen.add(key)
        n = sum(1 for x in events if x.get('id') == e.get('id') and x.get('event') == ev)
        last = [x for x in events if x.get('id') == e.get('id') and x.get('event') == ev][-1]
        kind = ev.split('_')[0]
        if n < 3:
            status, eta = 'FIXING', 'auto-retry on the next factory cycle (a few minutes)'
            fix = f'Factory retries automatically ({n}/3 tries used).'
        else:
            status, eta = 'DETECTED', 'needs a manual fix — next check-in 06:09 or ask Claude'
            fix = 'Factory stopped retrying after 3 tries.'
        if any(e.get('id') in (j.get('video') or '') and j.get('status') != 'FIXED' for j in out):
            continue   # already being handled in the fix journal
        msg = str(last.get('out') or last.get('error') or last.get('result') or '').strip().splitlines()
        import re as _re
        m = _re.search(r'"error"?:?\s*"?([^"]{6,160})', msg[-1]) if msg else None
        msg = [m.group(1)] if m else msg
        out.append({'id': f'auto-{e.get("id")}-{kind}', 'source': 'auto', 'status': status, 'opened': e['at'], 'at': last['at'],
                    'problem': f'{kind.capitalize()} failed: {e.get("id")}', 'cause': (msg[-1] if msg else '')[:200],
                    'fix': fix, 'eta': eta, 'video': e.get('id')})
    for folder, st in studio_states():   # new engine: retries and hard failures per stage
        sid, cur = studio_current(st)
        if not sid or not (cur.get('status') == 'failed' or (cur.get('attempts') and cur.get('last_error'))):
            continue
        if any(folder.name in (j.get('video') or '') and j.get('status') != 'FIXED' for j in out):
            continue
        err = [l for l in str(cur.get('error') or cur.get('last_error') or '').splitlines() if l.strip()][-1:]
        failed = cur.get('status') == 'failed'
        out.append({'id': f'studio-{folder.name}-{sid}', 'source': 'auto', 'status': 'DETECTED' if failed else 'FIXING',
                    'opened': (cur.get('started') or st.get('created') or '')[:19], 'at': (st.get('updated') or '')[:19],
                    'problem': f'{stage_name(sid)} failed: {folder.name}', 'cause': (err[0] if err else '')[:200],
                    'fix': 'Engine stopped retrying: run `python -m studio retry ' + folder.name + '` after fixing'
                           if failed else f"Engine retries automatically (try {cur.get('attempts')} used).",
                    'eta': 'needs a manual fix' if failed else 'next engine tick', 'video': folder.name})
    rank = {'DETECTED': 0, 'FIXING': 1, 'VERIFYING': 2, 'FIXED': 3}
    out.sort(key=lambda x: (rank.get(str(x.get('status')), 0), x.get('at', '')), reverse=False)
    return out


def extras() -> Any:
    """Special (on-demand) Shorts from outputs/Extra: newest first, with a simple status."""
    out = []
    for jf in sorted((ctx.extra()).glob('*/jobs/*.json'), reverse=True)[:12]:
        j = jload(jf, {}) or {}
        f = jf.parent.parent / jf.stem
        pub = jload(f / 'published.json', None)
        up = jload(f / 'upload.json', None)
        post = j.get('post', True) is not False
        sst = jload(f / 'state.json') or {}          # new engine: the real step
        sid, cur = studio_current(sst) if sst else (None, {})
        final = bool(sst) and sid in (None, 'upload') or (not sst and up and up.get('ready'))
        if pub:
            at = pub.get('publish_at') or ''
            try:
                gone_live = bool(at) and dt.datetime.now() >= dt.datetime.strptime(at, '%Y-%m-%d %H:%M')
            except ValueError:
                gone_live = False
            st = 'live' if pub.get('public') or gone_live else 'scheduled'
        elif sst and (sst.get('status') == 'failed' or cur.get('status') == 'failed'):
            st = f'failed: {stage_name(sid)}'
        elif sst and sid and sid != 'upload':
            st = stage_name(sid).lower()
        elif up and up.get('ready') and not post:
            st = 'ready to download'
        elif (f / 'FAILED').exists() or (up and not up.get('ready')):
            st = 'failed QC'
        elif up:
            st = 'uploading'
        elif f.exists():
            st = 'rendering'
        else:
            st = 'queued'
        out.append({'id': jf.stem, 'day': jf.parent.parent.name, 'title': (j.get('title') or '').replace(' #Shorts', ''),
                    'topic': j.get('extra_topic', ''), 'publish_at': j.get('publish_at') or 'when ready', 'status': st,
                    'url': (pub or {}).get('url', ''), 'post': post,
                    'download': f'/download/{jf.parent.parent.name}/{jf.stem}' if (f / 'video.mp4').exists() and (final or pub) else '',
                    'can_post': bool(up and up.get('ready') and not post and not pub)})
    for of in sorted((ctx.extra()).glob('*/orders.jsonl'), reverse=True)[:3]:   # failed orders stay visible
        for line in reversed(of.read_text(encoding='utf-8').splitlines()[-5:]):
            try:
                o = json.loads(line)
            except ValueError:
                continue
            out.insert(0, {'id': 'order', 'day': of.parent.name, 'title': o.get('topic', ''), 'topic': o.get('topic', ''),
                           'publish_at': 'writer: ' + o.get('error', '')[:60], 'status': 'failed', 'url': '', 'post': o.get('post', True),
                           'download': '', 'can_post': False})
    return out


def pipeline_rows() -> Any:
    """New engine board: every video of yesterday/today/tomorrow (+ unfinished older ones) with all its steps."""
    today = dt.date.today()
    keep_days = {str(today + dt.timedelta(days=k)) for k in (-1, 0, 1)}
    from sections.ui.quality import section_rows
    rows = []
    for folder, st in studio_states():
        day = folder.parent.name if folder.parent.name[:2] == '20' else (st.get('created') or '')[:10]
        if day not in keep_days and st.get('status') == 'done':
            continue
        steps = []
        for s in st.get('pipeline', []):
            cur = st.get('stages', {}).get(s['id'], {})
            mins = None
            if cur.get('started') and cur.get('ended'):
                try:
                    mins = round((dt.datetime.fromisoformat(cur['ended'][:19]) - dt.datetime.fromisoformat(cur['started'][:19])).total_seconds() / 60)
                except ValueError:
                    pass
            elif cur.get('status') == 'running' and cur.get('started'):
                mins = round((dt.datetime.now() - dt.datetime.fromisoformat(cur['started'][:19])).total_seconds() / 60)
            steps.append({'id': s['id'], 'name': stage_name(s['id']), 'status': cur.get('status') or 'pending',
                          'mins': mins, 'tries': cur.get('attempts') or 0,
                          'why': (cur.get('wait_reason') or cur.get('note') or '')[:160]})
        sid, cur = studio_current(st)
        pub = jload(folder / 'published.json') or {}
        kind = st.get('kind')
        if not st.get('title'):   # German TikToks: title is in their job file
            st['title'] = (jload(st.get('job') or (ctx.tiktok() / 'jobs' / f'{folder.name}.json'), {}) or {}).get('title', '')
        rows.append({'id': folder.name, 'day': day, 'sections': section_rows(folder), 'kind': 'tiktok' if kind == 'tiktok' else 'long' if folder.name.startswith('L') else 'short',
                     'extra': 'Extra' in folder.parts, 'title': (st.get('title') or folder.name).replace('#Shorts', '').strip(),
                     'status': st.get('status'), 'at': stage_name(sid) if sid else 'done', 'steps': steps,
                     'url': pub.get('url', ''), 'publish_at': pub.get('publish_at') or ''})
    order = {'running': 0, 'failed': 1, 'waiting': 2, 'pending': 3, 'done': 4}
    rows.sort(key=lambda r: (order.get(r['status'], 3), r['day'], r['kind'] == 'tiktok', r['id']))
    return rows
