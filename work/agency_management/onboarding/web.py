"""HTTP API for the dashboard's Setup page. Framework-free so it plugs into the existing stdlib dashboard server:

    GET  /api/onboarding                         -> device profile, saved channels, format catalogue
    GET  /api/onboarding/channel/<key>           -> plan, answers, recommendation, history
    GET  /api/onboarding/job/<id>                -> status of a background job
    POST /api/onboarding/scan                    -> job: re-scan this machine
    POST /api/onboarding/plan   {"niche": "..."} -> job: draft a channel plan (one AI call, ~20 s)
    POST /api/onboarding/channel/<key> {...}     -> save the owner's edits to the plan
    POST /api/onboarding/answers/<key> {...}     -> save answers and return the new recommendation

Slow work (scan, AI planning) runs in a background thread and is polled, so the page never hangs and a browser
timeout cannot cut a paid-for AI answer in half. At most one job of each kind runs at a time.
"""
from __future__ import annotations

import re
import threading
import time
import traceback
import uuid
from typing import Any, Callable

from . import service
from .catalog import FORMATS
from .channel import VISUAL_SOURCES, PlanError
from .models import to_dict
from .pilot import MissingIngredient
from .store import Store

PILOT_ID = re.compile(r'^P\d{8}_\d{6}$')


def pilot_video(key: str, pilot_id: str, store: Store | None = None):
    """Path of a finished pilot video, or None. Both ids are validated, so no path outside the store is reachable."""
    if not KEY.match(key or '') or not PILOT_ID.match(pilot_id or ''):
        return None
    path = (store or Store()).channel_dir(key) / 'pilots' / pilot_id / 'video.mp4'
    return path if path.is_file() else None

KEY = re.compile(r'^[a-z0-9-]{1,60}$')
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _start(kind: str, fn: Callable[[], Any]) -> dict:
    with _lock:
        running = next((j for j in _jobs.values() if j['kind'] == kind and j['status'] == 'running'), None)
        if running:
            return {'job': running['id'], 'already_running': True}
        job = {'id': uuid.uuid4().hex[:12], 'kind': kind, 'status': 'running', 'started': time.time(), 'result': None, 'error': None}
        _jobs[job['id']] = job

    def work():
        try:
            job['result'] = fn()
            job['status'] = 'done'
        except (PlanError, MissingIngredient) as exc:     # the owner's to fix: shown as plain words
            job['error'], job['status'] = str(exc), 'failed'
        except Exception as exc:              # report, never crash the dashboard
            job['error'], job['status'] = f'{type(exc).__name__}: {exc}'[:500], 'failed'
            traceback.print_exc()
        job['seconds'] = round(time.time() - job['started'], 1)
    threading.Thread(target=work, name=f'onboarding-{kind}', daemon=True).start()
    return {'job': job['id']}


def _key(value: str) -> str:
    if not KEY.match(value or ''):
        raise ApiError('unknown channel', 404)
    return value


def _catalogue() -> list[dict]:
    return [{'id': f.id, 'name': f.name, 'summary': f.summary, 'length': f.length} for f in FORMATS]


def get(parts: list[str], store: Store | None = None) -> dict:
    store = store or Store()
    if parts == ['api', 'onboarding']:
        device = store.device()
        return {'device': to_dict(device) if device else None,
                'channels': [{'key': service.slug(c.niche), 'niche': c.niche, 'name': c.name} for c in store.channels()],
                'active': service.active(store), 'launch': service.launch_status(store),
                'benchmarks': store.read_json('benchmarks.json') or {},
                'formats': _catalogue(), 'visual_sources': VISUAL_SOURCES}
    if parts == ['api', 'onboarding', 'presets']:
        from sections.setup import presets
        key = service.active(store)
        profile = store.channel(key) if key else None
        langs = list(getattr(profile, 'languages', None) or ['en'])
        return {**presets.catalog(store.root.parent, langs), 'media': '/preset-media/'}
    if parts == ['api', 'onboarding', 'quick']:
        from . import quickstart
        return quickstart.status(store)
    if parts == ['api', 'onboarding', 'home']:
        from . import setup_flow
        return setup_flow.channel_home(store)
    if parts == ['api', 'onboarding', 'writers']:
        from . import writers
        return {'options': writers.status(), 'prefs': service.writer_prefs(store)}
    if len(parts) == 4 and parts[2] == 'job':
        job = _jobs.get(parts[3])
        if not job:
            raise ApiError('unknown job', 404)
        return {k: job.get(k) for k in ('id', 'kind', 'status', 'result', 'error', 'seconds')}
    if len(parts) == 4 and parts[2] == 'channel':
        key = _key(parts[3])
        profile = store.channel(key)
        if profile is None:
            raise ApiError('unknown channel', 404)
        rec = store.recommendation(key)
        from .recipes import for_series
        effective = [for_series(s, profile, rec.start_with if rec else None) for s in profile.series]
        return {'key': key, 'series_recipes': effective, 'channel': to_dict(profile), 'answers': to_dict(store.answers(key)),
                'recommendation': to_dict(rec) if rec else None, 'history': store.history(key)[-20:],
                'pitches': [p.to_dict() for p in store.pitches(key)], 'pilots': store.pilots(key)[:5]}
    raise ApiError('not found', 404)


def post(parts: list[str], body: dict, store: Store | None = None) -> dict:
    store = store or Store()
    if parts[:3] == ['api', 'onboarding', 'quick'] and len(parts) == 4:
        from . import quickstart as q
        try:
            if parts[3] == 'channel-id':
                q.save_channel(str(body.get('id', ''))[:200], str(body.get('name', ''))[:80])
            elif parts[3] == 'creative':
                q.save_creative(store, {'voice': str(body.get('voice', ''))[:60],
                                        'styles': body.get('styles') if isinstance(body.get('styles'), dict) else {}})
            elif parts[3] == 'stock-key':
                q.save_stock_key(str(body.get('site', '')), str(body.get('key', ''))[:120])
            elif parts[3] == 'about':
                return _start('plan', lambda: q.choose_channel(store, str(body.get('about', ''))))
            elif parts[3] == 'test':
                q.start_test(store)
            elif parts[3] == 'watched':
                q.mark_watched(store, str(body.get('id', ''))[:40])
            elif parts[3] == 'live':
                return q.go_live(store, bool(body.get('on')))
            elif parts[3] in ('sign-in', 'browser-check', 'style', 'amounts', 'first-video', 'first-good', 'first-redo', 'first-stop',
                              'first-remake'):
                from . import setup_flow as f
                if parts[3] == 'sign-in':
                    r = f.sign_in(str(body.get('tool', '')))
                    return {**q.status(store), 'message': r['message']}
                if parts[3] == 'browser-check':
                    return _start('browser-check', lambda: f.browser_check(store))
                if parts[3] == 'style':
                    f.choose_style(store, str(body.get('style', '')), int(body.get('long_per_week') or 2))
                elif parts[3] == 'amounts':
                    f.save_amounts(store, f._cfg(), body if isinstance(body, dict) else {})
                elif parts[3] == 'first-video':
                    f.order_first_video(store, f._cfg(), ' '.join(str(body.get('topic', '')).split())[:200])
                elif parts[3] == 'first-redo':
                    f.first_video_redo(store, f._cfg())
                elif parts[3] == 'first-stop':
                    f.first_video_stop(store, f._cfg())
                elif parts[3] == 'first-remake':
                    pics = body.get('pictures')
                    f.first_video_remake(store, f._cfg(), int(pics) if pics not in (None, '') else None)
                else:
                    f.first_video_good(store, f._cfg(), str(body.get('video_sha256', ''))[:64])
            else:
                raise ApiError('not found', 404)
        except (ValueError, PlanError) as exc:
            raise ApiError(str(exc))
        return q.status(store)
    if parts == ['api', 'onboarding', 'scan']:
        return _start('scan', lambda: to_dict(service.scan_device(store)))
    if parts[:3] == ['api', 'onboarding', 'writers'] and len(parts) == 4:
        from . import writers
        option = str(body.get('id', ''))
        if parts[3] == 'test':
            if option not in writers.BY_ID:
                raise ApiError('unknown option', 404)
            return _start(f'test-{option}', lambda: writers.test(option))
        if parts[3] == 'key':
            if option not in writers.KEY_FIELD:
                raise ApiError('this option takes no key')
            try:
                writers.save_key(option, str(body.get('key', ''))[:300])
            except ValueError as exc:
                raise ApiError(str(exc))
            return {'options': writers.status()}
        if parts[3] == 'prefs':
            try:
                return {'prefs': service.set_writer_prefs(store, body)}
            except (PlanError, ValueError) as exc:
                raise ApiError(str(exc))
    if parts == ['api', 'onboarding', 'launch']:
        try:
            return service.launch(store, bool(body.get('approve')))
        except PlanError as exc:
            raise ApiError(str(exc))
    if parts == ['api', 'onboarding', 'tools']:
        from . import tools
        try:
            return {'candidates': tools.discover(str(body.get('gap', ''))[:120], service.device(store))}
        except ValueError as exc:
            raise ApiError(str(exc))
    if parts == ['api', 'onboarding', 'benchmark']:
        from . import benchmark
        task = str(body.get('task', ''))
        if task not in benchmark.TASKS:
            raise ApiError('unknown benchmark', 404)
        data = store.root.parent
        if benchmark.production_busy(data):
            raise ApiError('production is rendering - benchmarks wait so they never slow a real video')
        return _start('benchmark', lambda: benchmark.run(task, store.root / 'benchmarks.json'))
    if parts == ['api', 'onboarding', 'activate']:
        key = body.get('key')
        try:
            return service.activate(store, _key(key) if key else None)
        except KeyError:
            raise ApiError('unknown channel', 404)
    if len(parts) == 4 and parts[2] == 'pitches':
        key = _key(parts[3])
        if store.recommendation(key) is None:
            raise ApiError('make the recommendation first')
        return _start('pitches', lambda: [p.to_dict() for p in service.make_pitches(store, key, series_name=str(body.get('series', '')))])
    if len(parts) == 4 and parts[2] == 'pilot':
        key = _key(parts[3])
        index = int(body.get('index') or 0)
        if not 0 <= index < len(store.pitches(key)):
            raise ApiError('pick one of the checked pitches')
        return _start('pilot', lambda: service.build_pilot(store, key, index))
    if parts == ['api', 'onboarding', 'plan']:
        niche = str(body.get('niche', ''))[:200]

        def plan():
            key, profile = service.plan_channel(store, niche)
            service.recommend_for(store, key)
            return {'key': key}
        return _start('plan', plan)
    if len(parts) == 4 and parts[2] == 'channel':
        key = _key(parts[3])
        try:
            profile = service.edit_channel(store, key, body if isinstance(body, dict) else {})
        except KeyError:
            raise ApiError('unknown channel', 404)
        except PlanError as exc:
            raise ApiError(str(exc))
        rec = service.recommend_for(store, key)
        return {'channel': to_dict(profile), 'recommendation': to_dict(rec)}
    if len(parts) == 4 and parts[2] == 'answers':
        key = _key(parts[3])
        if store.channel(key) is None:
            raise ApiError('unknown channel', 404)
        answers = service.set_answers(store, key, body if isinstance(body, dict) else {})
        return {'answers': to_dict(answers), 'recommendation': to_dict(service.recommend_for(store, key))}
    raise ApiError('not found', 404)
