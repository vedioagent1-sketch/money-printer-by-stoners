"""Dashboard routes orders."""


import datetime as dt
import re
import json
import os
import subprocess
import sys
from platform_paths import WINDOWS
import channel_rules
from production_options import PRODUCTIONS, LANGUAGES, custom_requests, save_request


from typing import Any


from .shared import HERE, ROOT, HIDDEN_WINDOW, jload
from . import context as ctx


CUSTOM_DIR = ROOT / "outputs" / "CustomRequests"


MAX_EXTRA_POSTS = 3   # special Shorts posted per day (on top of 5 Shorts + 1 long); create-only has no limit


def first_request(request_id: Any) -> Any:
    """True the first time an order's request id is seen. The page sends a fresh id per order, so a double click,
    a browser retry or a resent form never places the same order twice. Ids are claimed with an exclusive create."""
    if not re.fullmatch(r'[A-Za-z0-9-]{8,64}', request_id):
        return True                                   # older pages send no id: fall back to the running-order guard
    held = ctx.data() / '_studio' / 'requests'
    held.mkdir(parents=True, exist_ok=True)
    try:
        os.close(os.open(held / request_id, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        return False


def capabilities() -> Any:
    """What the factory can make (for the special-order form and the catalogue)."""
    try:
        import daily_writer as dw
        styles = {k: v.split(':')[0].strip('" ') if k != 'auto' else 'Auto (best angle)' for k, v in dw.EXTRA_STYLES.items()}
        styles_long = {k: v for k, v in dw.EXTRA_STYLES.items()}
        secs, wpm, looks = dw.EXTRA_SECONDS, dw.EXTRA_WPM, dw.LOOKS
    except Exception:
        styles, styles_long, secs, wpm, looks = {'auto': 'Auto'}, {}, {'short': (20, 175, 45), 'long': (180, 900, 390)}, {'short': 150, 'long': 185}, []
    return {'styles': styles, 'style_help': styles_long, 'seconds': secs, 'wpm': wpm, 'looks': looks,
            'max_posted_per_day': MAX_EXTRA_POSTS, 'productions': PRODUCTIONS, 'languages': LANGUAGES,
            'requests': custom_requests(CUSTOM_DIR)}


class OrderRoutes:
    def writer(self: Any, write_now: Any = False) -> Any:
        """GET /api/writer: what the script writer is doing (daily_writer.activity). POST /api/writer: "Write today's
        videos now" - a request the ENGINE picks up (studio/runner.py), so it is visible and never runs twice."""
        from .process_scan import pid_alive
        cfg = ctx.config()                     # the engine's effective configuration
        act_f = cfg.daily.parent / '_studio' / 'writer_activity.json'
        act = jload(act_f, {}) or {}
        pid = act.get('pid')
        alive = pid is not None and bool(pid) and pid_alive(int(pid))
        if act and not act.get('done') and not alive:
            act['stopped'] = True                       # the writer process ended without reaching "Done"
        today = dt.date.today()
        want = channel_rules.day_plan(today.strftime('%Y%m%d'), today, data=cfg.root).count
        have = len(list((cfg.daily / str(today) / 'jobs').glob('*.json')))
        msg = ''
        if write_now:
            if not want:
                msg = 'No channel plan yet - finish Setup first, then the writer knows what to write.'
            elif have >= want:
                msg = f'Today already has its {have} scripts.'
            elif alive and not act.get('done'):
                msg = 'The writer is already working - see its steps below.'
            else:
                (cfg.studio_dir / 'write_request.json').write_text(json.dumps({'day': str(today), 'at': dt.datetime.now()
                                                                               .isoformat(timespec='seconds')}), encoding='utf-8')
                msg = f'Asked the factory to write today\'s {want} scripts now. It starts within a minute.'
        self.send_json(200, {'activity': act, 'alive': alive, 'today': {'day': str(today), 'have': have, 'want': want},
                             'writer_on': cfg.on('writer'), 'write_hour': cfg.write_hour, 'msg': msg})

    def approve(self: Any, raw: bytes) -> Any:
        """POST /api/approve {"id": ..., "action": "approve" | "reject" | "revoke", "reason": ...}: the owner's decision
        on the release in the folder now (studio/preflight.py)."""
        import re as _re
        from studio import preflight
        from .routes_media import find_folder
        try:
            body = json.loads(raw or b'{}')
            body = body if isinstance(body, dict) else {}
            vid, action = str(body.get('id', '')), str(body.get('action') or 'approve')
            if not _re.fullmatch(r'[SL]\d{8}(?:_\d+)?(?:_[A-Z]{2})?', vid):
                raise ValueError('unknown video')
            if action not in ('approve', 'reject', 'revoke'):
                raise ValueError('unknown decision')
            tiktok = ctx.tiktok() / vid
            folder = find_folder(vid) or (tiktok if tiktok.is_dir() else None)
            if folder is None:
                raise ValueError('unknown video')
            platform = 'tiktok' if folder == tiktok else 'youtube'
            label = preflight.LABELS[platform]
            from . import audit
            audit.record(f'release.{action}', job=vid, platform=platform, reason=body.get('reason') or '', via='legacy-api')
            if action == 'approve':
                preflight.approve(folder, platform)
                msg = (f'Approved for {label}: this exact video, title, text and account. It is posted at its next free '
                       'time if every check still passes. Any change needs a new approval.')
            elif action == 'reject':
                preflight.reject(folder, platform, str(body.get('reason') or ''))
                msg = f'Rejected for {label}: it is not posted, in either mode, until you revoke the rejection.'
            else:
                msg = (f'Decision withdrawn for {label}.' if preflight.revoke(folder, platform)
                       else f'There was no decision for {label} to withdraw.')
        except ValueError as e:
            return self.send_json(400, {'ok': False, 'msg': str(e)})
        return self.send_json(200, {'ok': True, 'msg': msg})

    def publishing(self: Any, raw: bytes) -> Any:
        """POST /api/publishing {"stop": true, "reason": ...} or {"stop": false}: the global emergency stop."""
        from studio import preflight
        try:
            body = json.loads(raw or b'{}')
        except ValueError:
            return self.send_json(400, {'ok': False, 'msg': 'invalid JSON'})
        body = body if isinstance(body, dict) else {}
        if not isinstance(body.get('stop'), bool):
            return self.send_json(400, {'ok': False, 'msg': 'say stop: true or false'})
        cfg = ctx.current()                      # the engine's data root (sections/ui/context.py)
        from . import audit
        if body['stop']:
            preflight.stop(cfg, str(body.get('reason') or ''))
        else:
            preflight.resume(cfg)
        audit.record('publishing.stop' if body['stop'] else 'publishing.resume', reason=body.get('reason') or '')
        return self.send_json(200, {'ok': True, 'stopped': preflight.stopped(cfg),
                                    'msg': 'Publishing stopped: nothing is posted anywhere until you resume.' if body['stop']
                                    else 'Publishing resumed: videos are posted again under each platform\'s setting.'})

    def do_POST(self: Any) -> Any:
        """POST /api/extra {"topic": "...", "n": 2}: order special Shorts on a topic (YouTube only).
        Only accepted from this dashboard page: a custom header makes browsers block cross-site requests."""
        from .process_scan import _PROC, processes
        raw = self.rfile.read(min(int(self.headers.get('Content-Length') or 0), 4000))
        parts = self.path.split('?')[0].strip('/').split('/')
        if parts[:2] == ['api', 'onboarding'] and self.headers.get('X-Dashboard') == '1':
            try:
                body = json.loads(raw or b'{}')
            except ValueError:
                return self.send_json(400, {'error': 'invalid JSON'})
            return self.onboarding(parts, body if isinstance(body, dict) else {})
        if parts == ['api', 'approve'] and self.headers.get('X-Dashboard') == '1':
            return self.approve(raw)
        if parts == ['api', 'publishing'] and self.headers.get('X-Dashboard') == '1':
            return self.publishing(raw)
        if parts == ['api', 'writer'] and self.headers.get('X-Dashboard') == '1':
            return self.writer(write_now=True)
        if parts == ['api', 'platforms'] and self.headers.get('X-Dashboard') == '1':
            try:
                body = json.loads(raw or b'{}')
            except ValueError:
                return self.send_json(400, {'error': 'invalid JSON'})
            return self.platforms(body)
        if self.path.split('?')[0] not in ('/api/extra', '/api/extra_post') or self.headers.get('X-Dashboard') != '1':
            self.send_response(403); self.send_header('Content-Length', '0'); self.end_headers(); return
        try:
            body = json.loads(raw or b'{}')
            if self.path.split('?')[0] == '/api/extra_post':   # "Post now" for a create-only Short
                import re as _re
                day, vid = str(body.get('day', '')), str(body.get('id', ''))
                jf = ctx.extra() / day / 'jobs' / f'{vid}.json'
                if not (_re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) and _re.fullmatch(r'[SL]\d{8}_\d+', vid) and jf.exists()):
                    raise ValueError('unknown video')
                spec = json.loads(jf.read_text(encoding='utf-8-sig'))
                spec['post'] = True; spec['publish_at'] = ''
                jf.write_text(json.dumps(spec, indent=1), encoding='utf-8')
                sf = jf.parent.parent / vid / 'state.json'   # new engine: its upload step was skipped ("create only"): reopen it
                st = jload(sf)
                if st and st.get('stages', {}).get('upload', {}).get('status') in ('skipped', 'failed'):
                    st['stages']['upload'].update(status='pending', attempts=0, note=None, error=None, retry_at=None, wait_reason=None)
                    st['status'] = 'pending'
                    sf.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding='utf-8')
                raise StopIteration('Posting it to the channel now - the factory uploads it within a few minutes.')
            if not first_request(str(body.get('request_id') or '')):   # a double click or a resent request
                raise StopIteration('This order was already received - it is being written.')
            post = body.get('mode', 'post') != 'download'
            topic = ' '.join(str(body.get('topic', '')).split())[:200]
            n = max(1, min(5, int(body.get('n', 2))))
            if len(topic) < 3:
                raise ValueError('write a topic first')
            cap = capabilities()
            fmt = 'long' if body.get('format') == 'long' else 'short'
            if fmt == 'long':
                n = min(n, 2)
            lo, hi, default = cap['seconds'][fmt]
            secs = max(lo, min(hi, int(body.get('seconds') or default)))
            style = str(body.get('style') or 'auto')
            style = style if style in cap['styles'] else 'auto'
            look = str(body.get('look') or 'auto')
            look = look if look in cap['looks'] else 'auto'
            production = body.get('production', 'source')
            language = body.get('language', 'en')
            if production not in PRODUCTIONS or language not in LANGUAGES:
                raise ValueError('Unknown production style or language')
            if body.get('mode', 'post') not in ('post', 'download'):
                raise ValueError('Unknown delivery option')
            if production == 'comic_story' and language == 'en':   # the comic production line (studio/stages_comic.py)
                from sections.ui import context as _ctx
                from sections.writing.run import comic_order
                ids = comic_order(_ctx.config(), topic, min(n, 2), post)
                raise StopIteration(f'Ordered {len(ids)} comic story video{"s" if len(ids) > 1 else ""} on "{topic}" '
                                    f'({", ".join(ids)}). The engine researches, draws, renders and cuts the Shorts - '
                                    'follow it on Live work and Production pipeline.')
            if production != 'source' or language != 'en':
                key = save_request(CUSTOM_DIR, dict(topic=topic, production=production, language=language,
                                   format=fmt, seconds=secs, n=n, style=style, look=look,
                                   delivery='post' if post else 'download'))
                raise StopIteration(f'Custom request {key} saved for manual production.')
            if post:   # YouTube "inauthentic content" rule: lots of extra uploads a day looks mass-produced
                today = dt.date.today()
                posted = [j for j in (ctx.extra() / str(today) / 'jobs').glob('*.json')
                          if (jload(j, {}) or {}).get('post', True) is not False]
                if len(posted) + n > MAX_EXTRA_POSTS:
                    raise ValueError(f'limit: at most {MAX_EXTRA_POSTS} special Shorts posted per day on top of the daily 6 '
                                     f'({len(posted)} already today). Choose "Create only (download)" instead.')
            if any('--extra' in (p.get('cmd') or '') or ' extra ' in (p.get('cmd') or '') or 'studio order' in (p.get('cmd') or '')
                   for p in processes()):
                raise ValueError('an order is already being written - wait a few minutes')
            out = open(HERE / 'Extra_last.log', 'w', encoding='utf-8')
            # new engine (live since 20 Nov): `studio order` writes the jobs; the running engine makes and posts them
            args = [sys.executable, '-m', 'studio', 'order', topic, str(n), '--seconds', str(secs), '--style', style]
            args += (['--long'] if fmt == 'long' else []) + (['--look', look] if look != 'auto' else []) + ([] if post else ['--no-post'])
            subprocess.Popen(args, cwd=str(HERE), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=not WINDOWS, creationflags=HIDDEN_WINDOW)
            _PROC['at'] = 0
            what = f"{n} {'long video' if fmt == 'long' else 'Short'}{'s' if n > 1 else ''} of ~{secs // 60}:{secs % 60:02d}"
            res, code = {'ok': True, 'msg': f'Ordered {what} on "{topic}". Writing now (a few minutes); ' + (
                'it posts as soon as it passes every check.' if post else 'it will appear below with a Download button (not posted).')}, 200
        except StopIteration as e:
            res, code = {'ok': True, 'msg': str(e)}, 200
        except Exception as e:
            res, code = {'ok': False, 'msg': str(e)[:200]}, 400
        data = json.dumps(res).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(data)
