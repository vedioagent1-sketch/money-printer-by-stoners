"""Dashboard routes state."""


import datetime as dt
import re
import json
import sys
from platform_paths import WINDOWS
from onboarding import web


from typing import Any


from .shared import HERE, ROOT, PERF, jload
from . import context as ctx


_HEALTH: dict[str, Any] = {'at': 0}


def health() -> Any:
    """Machine + factory health (cached 30 s): engine, phone, disk, memory, AI calls today, tonight's writer."""
    from .process_scan import engine_alive
    import time
    if time.time() - _HEALTH['at'] < 30:
        return _HEALTH['v']
    import shutil
    disks = []
    for d in ('C:\\', 'D:\\') if WINDOWS else ('/',):
        try:
            u = shutil.disk_usage(d)
            disks.append({'name': d[:2], 'free': round(u.free / 1e9, 1), 'total': round(u.total / 1e9, 1)})
        except OSError:
            pass
    ram = None
    if WINDOWS:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [('l', ctypes.c_ulong), ('load', ctypes.c_ulong), ('tot', ctypes.c_ulonglong), ('avail', ctypes.c_ulonglong),
                        ('a', ctypes.c_ulonglong), ('b', ctypes.c_ulonglong), ('c', ctypes.c_ulonglong), ('d', ctypes.c_ulonglong),
                        ('e', ctypes.c_ulonglong)]
        m = MS(); m.l = ctypes.sizeof(MS)
        if getattr(ctypes, 'windll').kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            ram = {'used_pct': m.load, 'total': round(m.tot / 1e9, 1), 'free': round(m.avail / 1e9, 1)}
    try:
        import adb_ui
        phone = bool(adb_ui.device())
    except Exception:
        phone = False
    ai: dict[str, dict[str, int]] = {}
    today = dt.date.today().isoformat()
    uf = ctx.data() / '_studio' / 'usage.jsonl'
    if uf.exists():
        for l in uf.read_text(encoding='utf-8', errors='replace').splitlines()[-2000:]:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if e.get('at', '')[:10] == today:
                k = e.get('host', '?')
                ai.setdefault(k, {'calls': 0, 'failed': 0, 'limit': 0})
                ai[k]['calls'] += 1
                ai[k]['failed'] += not e.get('ok')
                ai[k]['limit'] += bool(e.get('limit'))
    tomorrow = dt.date.today() + dt.timedelta(days=1)
    tjobs = len(list((ctx.daily() / str(tomorrow) / 'jobs').glob('*.json')))
    now = dt.datetime.now()
    writer_at = now.replace(hour=20, minute=0, second=0, microsecond=0)
    v = {'engine': engine_alive(), 'old_paused': (HERE / 'FACTORY_PAUSED').exists(), 'phone': phone, 'disks': disks, 'ram': ram,
         'ai': ai, 'tomorrow_jobs': tjobs, 'tomorrow': str(tomorrow),
         'writer': ('done' if tjobs >= 6 else 'writing now' if now >= writer_at else 'at 20:00'),
         'tiktok_on': (HERE / 'TikTok_ON').exists()}
    _HEALTH.update(at=time.time(), v=v)
    return v


def upcoming() -> Any:
    """Everything that goes public in the next 48 h (YouTube scheduled in Studio, TikTok scheduled on the phone)."""
    now = dt.datetime.now()
    out = []
    for pub in list(ctx.daily().glob('*/*/published.json')) + list((ctx.extra()).glob('*/*/published.json')):
        p = jload(pub) or {}
        at = p.get('publish_at') or ''
        try:
            t = dt.datetime.strptime(at, '%Y-%m-%d %H:%M')
        except ValueError:
            continue
        if now - dt.timedelta(hours=3) <= t <= now + dt.timedelta(hours=48):
            out.append({'at': at, 'where': 'YouTube', 'title': (p.get('title') or pub.parent.name).replace('#Shorts', '').strip(),
                        'kind': 'long' if pub.parent.name.startswith('L') else 'short', 'done': t <= now, 'url': p.get('url', '')})
    for r in jload(ctx.tiktok() / 'posted.json', []) or []:
        at = (r.get('slot') or '')[:16]
        try:
            t = dt.datetime.strptime(at, '%Y-%m-%d %H:%M')
        except ValueError:
            continue
        if now - dt.timedelta(hours=3) <= t <= now + dt.timedelta(hours=48):
            out.append({'at': at, 'where': 'TikTok', 'title': r.get('title', ''), 'kind': 'tiktok', 'done': t <= now, 'url': ''})
    return sorted(out, key=lambda x: x['at'])


def release_status(folder: Any, st: Any) -> Any:
    """Why this video is (not) being published: the platform, the owner's decision, the posting step's reason and the
    emergency stop - shown in the detail panel next to the Approve / Reject / Revoke buttons."""
    from studio import preflight
    platform = 'tiktok' if folder.parent == ctx.tiktok() else 'youtube'
    stages = st.get('stages') if isinstance(st.get('stages'), dict) else {}
    post: dict[str, Any] = next((stages[k] for k in ('upload', 'schedule') if isinstance(stages.get(k), dict)), {})
    reasons = []
    try:
        stop = preflight.stopped(ctx.current())
    except (OSError, ValueError, ctx.WorkspaceError):
        stop = None
    if stop is not None:
        reasons.append(preflight._stop_reason(stop))
    if post.get('status') in ('waiting', 'failed', 'pending'):
        why = post.get('wait_reason') or post.get('error') or ''
        if why and why not in reasons:
            reasons.append(str(why)[:600])
    rec = preflight.decision(folder, platform)
    stale = preflight.approval_problem(folder, platform) if rec.get('decision') == 'approved' else None
    return {'platform': platform, 'label': preflight.LABELS[platform],
            'waiting': preflight.WAITING in str(post.get('wait_reason') or ''),
            'decision': rec.get('decision') or '', 'decided_at': rec.get('at') or '',
            'approval_outdated': stale or '', 'published': (folder / 'published.json').exists() or (folder / 'tiktok.json').exists(),
            'reasons': reasons}


def video_detail(vid: Any) -> Any:
    """State + every step report of one video (new engine), for the detail panel."""
    from .routes_media import find_folder
    f = find_folder(vid) or next((p for p in (ctx.tiktok()).glob(vid) if p.is_dir()), None)
    if not f:
        return None
    st = jload(f / 'state.json') or {}
    reports = {}
    for r in sorted((f / 'reports').glob('*.md')) if (f / 'reports').exists() else []:
        reports[r.stem] = r.read_text(encoding='utf-8', errors='replace')[:4000]
    job = jload(st.get('job') or '', {}) or {}
    pro = jload(f / 'pro_job.json', {}) or {}        # the script being produced (after the fact check rewrites it)
    from .releases import ref_of
    return {'approval': release_status(f, st), 'ref': ref_of(f), 'id': vid, 'title': st.get('title') or job.get('title', ''), 'status': st.get('status'), 'kind': st.get('kind'),
            'script': (pro.get('script') or job.get('script') or '')[:3000], 'extra': job.get('extra') or {}, 'reports': reports,
            'pub': jload(f / 'published.json') or {}, 'has_video': (f / 'video.mp4').exists(),
            'day': f.parent.name, 'folder': str(f)}


def tt_handle() -> Any:
    return (jload(HERE / 'config.local.json', {}) or {}).get('tiktok_handle', '')


def state() -> Any:
    from .process_scan import engine_alive
    from .reports import ago, day_videos, extras, fixes, log_events, pipeline_rows, studio_current, studio_states, tiktok_list
    events = log_events()
    now = dt.datetime.now()
    last = events[-1] if events else {}
    alive = engine_alive() or (bool(last) and (now - dt.datetime.fromisoformat(last['at'])).total_seconds() < 3 * 3600
                               and (HERE / 'FACTORY_PAUSED').exists() is False)
    today = now.date()
    days = []
    for i, label in ((0, 'Today'), (1, 'Tomorrow'), (-1, 'Yesterday')):
        day = str(today + dt.timedelta(days=i))
        vids = day_videos(day, events)
        if vids or i == 0:
            days.append({'label': label, 'day': day, 'videos': vids})
    problems = [e for i, e in enumerate(events) if 'fail' in e.get('event', '')
                and (now - dt.datetime.fromisoformat(e['at'])).total_seconds() < 86400
                and not any(x.get('id') == e.get('id') and x.get('event', '').endswith('_done') for x in events[i:])
                and not (e['event'].startswith('publish') and any(ctx.daily().glob(f"*/{e.get('id')}/published.json")))][-8:]
    perf = jload(PERF, {}) or {}
    prow = sorted(perf.get('rows') or [], key=lambda r: -(r.get('v') or 0))
    judged = [r['v'] for r in prow if r.get('v') is not None]
    tt = tiktok_list()
    tv = days[0]['videos']
    kp = {'yt_done': sum(v['state'] in ('SCHEDULED', 'LIVE') for v in tv), 'yt_total': max(6, len(tv)),
          'yt_live': sum(v['state'] == 'LIVE' for v in tv),
          'tt_queued': sum(not t['live'] for t in tt), 'tt_live': sum(t['live'] for t in tt),
          'median': sorted(judged)[len(judged) // 2] if judged else 0, 'best': prow[0]['v'] if prow else 0,
          'best_title': prow[0]['title'].replace('#Shorts', '').strip() if prow else '',
          'comments': sum(r.get('c') or 0 for r in prow)}
    def trim(e: dict[str, Any]) -> str:   # tracebacks: keep the last line (the actual error), not the code line
        s = str(e.get('error') or e.get('result') or e.get('out') or '').strip()
        last = [l for l in s.splitlines() if l.strip()][-1:] if '\n' in s else [s]
        return (last[0] if last else '').replace('"text": "', '')[:160]
    for folder, st in studio_states():   # new engine: failed videos are problems too
        sid, cur = studio_current(st)
        if st.get('status') == 'failed' or cur.get('status') == 'failed':
            err = [l for l in str(cur.get('error') or '').splitlines() if l.strip()][-1:]
            problems.append({'at': (cur.get('ended') or st.get('updated') or now.isoformat())[:19], 'event': f'{sid}_failed',
                             'id': folder.name, 'error': err[0] if err else f'see {folder.name}/reports/{sid}.md'})
    upd = [st.get('updated', '') for _, st in studio_states()]
    if engine_alive() and upd:
        last = {'at': max(upd)[:19]}
    return {'at': f'{now:%H:%M:%S}', 'date': f'{now:%A, %d %B %Y}', 'alive': alive, 'last_ago': ago(last.get('at', '')),
            'engine': 'new engine (studio)' if engine_alive() else 'STOPPED',
            'pipeline': pipeline_rows(), 'health': health(), 'upcoming': upcoming(),
            'tt_handle': tt_handle(), 'extras': extras(), 'channel_name': (jload(HERE / 'config.local.json', {}) or {}).get('channel_name', 'My Channel'),
            'tiktok_on': (HERE / 'TikTok_ON').exists(), 'days': days, 'kpi': kp, 'tiktok': tt, 'fixes': fixes(events),
            'perf': [{'t': r['title'].replace('#Shorts', '').strip(), 'v': r.get('v') or 0, 'c': r.get('c') or 0, 'id': r.get('id')} for r in prow[:20]],
            'perf_at': perf.get('at', ''),
            'problems': [{'at': e['at'][5:16].replace('T', ' '), 'event': e['event'], 'id': e.get('id', ''), 'msg': trim(e)} for e in problems],
            'log': [{'at': e.get('at', '')[5:16].replace('T', ' '), 'event': e.get('event', ''), 'id': e.get('id', ''), 'msg': trim(e)[:120]}
                    for e in reversed(events[-60:])]}


class ReadRoutes:
    def do_GET(self: Any) -> Any:
        from .process_scan import active
        from .routes_media import find_folder, flow_data, flow_image, frame, section_video_folder
        from .routes_orders import capabilities
        parts = self.path.split('?')[0].strip('/').split('/')
        if parts[:2] == ['api', 'onboarding']:
            return self.onboarding(parts)
        if parts == ['api', 'platforms']:
            return self.platforms()
        if parts == ['api', 'writer']:
            return self.writer()
        if parts[:2] == ['api', 'sections']:
            if len(parts) != 3:
                return self.send_json(404, {'error': 'Video not found'})
            folder = section_video_folder(parts[2])
            if folder is None:
                return self.send_json(404, {'error': 'Video not found'})
            from sections.ui.quality import section_rows
            return self.send_json(200, {'id': folder.name, 'sections': section_rows(folder, diagnose=True)})
        if parts[0] == 'pilot-video' and len(parts) == 3:          # a Setup pilot, streamed with Range support
            path = web.pilot_video(parts[1], parts[2])
            return self.preview(path.parent, path) if path else self.send_error(404)
        if parts[0] == 'preset-media':            # only files the preset registry names (Phase 8.10)
            from sections.setup import presets
            allowed = {p['preview'] for p in presets.VOICES + presets.STYLES}
            rel = '/'.join(parts[1:])
            if len(parts) != 3 or rel not in allowed:
                return self.send_error(404)
            folder = presets.preview_root(ctx.data()) / parts[1]
            path = folder / parts[2]
            if path.resolve().parent != folder.resolve():
                return self.send_error(404)
            kind = 'audio/mp4' if path.suffix == '.m4a' else 'video/mp4'
            return self.preview(folder, path, content_type=kind)
        if parts[0] == 'setup-reference':
            if len(parts) != 2 or parts[1] not in ('filming-webb.webm', 'visualizing-el-nino.webm'):
                return self.send_error(404)
            folder = ctx.data() / 'onboarding' / 'references'
            path = folder / parts[1]
            if path.resolve().parent != folder.resolve():
                return self.send_error(404)
            return self.preview(folder, path, content_type='video/webm')
        try:
            if ((len(parts) == 2 and parts[0] in ('screening', 'preview', 'flow')) or
                    (len(parts) == 4 and parts[0] == 'source-image') or (len(parts)==3 and parts[0]=='source-clip')):
                vid = parts[1]
                if not re.fullmatch(r'[SL]\d{8}(?:_\d+)?(?:_[A-Z]{2})?', vid):     # _DE / _TT / _TV platform copies
                    return self.send_error(404)
                folder = find_folder(vid) or ctx.tiktok() / vid
                if not folder.is_dir():
                    return self.send_error(404)
                if parts[0] == 'source-clip':
                    if not re.fullmatch(r'f_[a-f0-9]+\.mp4', parts[2]):
                        return self.send_error(404)
                    cache = ROOT / 'work' / 'sources' / ('pro_' + vid.lower()) / 'footage'
                    path = cache / parts[2]
                    if not path.resolve().is_relative_to((ROOT / 'work' / 'sources').resolve()):
                        return self.send_error(404)
                    return self.preview(folder, path)
                if parts[0] in ('flow', 'source-image'):
                    data = json.dumps(flow_data(folder)).encode() if parts[0] == 'flow' else flow_image(folder, *parts[2:])
                    if data is None:
                        return self.send_error(404)
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json' if parts[0]=='flow' else 'image/jpeg')
                    self.send_header('Cache-Control', 'no-store' if parts[0]=='flow' else 'private, max-age=60')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if parts[0] == 'preview':
                    return self.preview(folder)
                plan = (jload(folder / 'plan.json') or {}).get('beats', [])
                beats = (jload(folder / 'storyboard.json') or {}).get('beats', [])
                reviews = jload(folder / 'review.json') or []
                findings = reviews[-1].get('defects', []) if isinstance(reviews, list) and reviews else []
                shots = []
                for number, beat in enumerate(beats, 1):
                    i = beat.get('sent')
                    cue = plan[i] if isinstance(i, int) and 0 <= i < len(plan) else {}
                    shots.append(dict(start=beat.get('start', 0), mode=beat.get('mode'),
                                      cue=cue.get('must_show') or beat.get('text') or cue.get('text', ''),
                                      notes=[f.get('note', '') for f in findings if f.get('shot') == number]))
                opening = jload(folder / 'opening.json') or {}
                payload = dict(video=(folder / 'video.mp4').is_file(), shots=shots,
                               opening=opening.get('note') if opening.get('ok') is False else '')
                data, ctype = json.dumps(payload).encode(), 'application/json'
            elif parts[0] == 'api' and parts[-1] == 'active':
                data, ctype = json.dumps(active()).encode(), 'application/json'
            elif parts[0] == 'api' and parts[-1] == 'state':
                data, ctype = json.dumps(state(), ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8'
            elif parts[0] == 'api' and parts[-1] == 'caps':
                data, ctype = json.dumps(capabilities()).encode(), 'application/json'
            elif parts[0] == 'api' and len(parts) == 3 and parts[1] == 'video' and '..' not in self.path:
                d = video_detail(parts[2])
                data, ctype = (json.dumps(d, ensure_ascii=False).encode('utf-8') if d else None), 'application/json; charset=utf-8'
            elif parts[0] == 'download' and len(parts) == 3:
                return self.download(parts[1], parts[2])
            elif parts[0] in ('frame', 'sheet') and len(parts) == 3 and '..' not in self.path:
                data, ctype = frame(parts[1], parts[2], parts[0] == 'sheet'), 'image/jpeg'
            else:
                data, ctype = None, ''                                  # unknown here: 404 (the app is served by dashboard.H)
        except Exception as e:                        # a failure is a 500, never a 200 with an error text
            print(f'dashboard GET {self.path.split("?")[0]}: {type(e).__name__}: {e}', file=sys.stderr)
            data = json.dumps({'ok': False, 'error': {'code': 'internal_error', 'message': 'unexpected error - see the '
                               'dashboard log', 'details': {}, 'retryable': False}}).encode()
            self.send_response(500)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if data is None:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)
