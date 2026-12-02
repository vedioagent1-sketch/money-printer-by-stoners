"""The 4-step "Get started" screen: Connect -> Your channel -> Test video -> Go live.

A beginner answers one question per step; the factory does the rest. It reuses the full Setup's use-cases
(service.py), so both screens agree. Everything is reported in plain words - no "pilot", "QC" or "roadmap".
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
from pathlib import Path

from sections.common import write_private_text

from . import service
from .store import Store

CHANNEL_ID = re.compile(r'^UC[\w-]{22}$')
TRIES = 3                  # test videos the factory makes on its own before it asks a person to look
# the machine checks a video cannot be made without; everything else is optional and stays quiet
ESSENTIAL = ('ram', 'disk', 'ffmpeg', 'runtime:ai', 'whisper_model', 'font')
_test_lock = threading.Lock()
_test_running: set[str] = set()


def _now() -> str:
    return dt.datetime.now().isoformat(timespec='seconds')


# ---------------------------------------------------------------------------------------------------- 1 connect
def connect_status(store: Store) -> dict:
    import config
    try:
        config.require()
        channel = {'ok': True, 'name': config.CHANNEL_NAME, 'id': config.CHANNEL}
    except config.NotConnected:
        channel = {'ok': False, 'name': '', 'id': ''}
    from . import writers
    enabled = service.writer_prefs(store)['enabled']
    ai = [{'name': o['name'], 'ready': bool(o.get('ready')), 'link': o.get('link', '')}
          for o in writers.status() if o['id'] in enabled]
    device = store.device()
    problems = []
    if device:
        problems = [f"{c.name}: {c.detail}".strip(': ') for c in device.checks
                    if (c.id in ESSENTIAL or c.id.startswith('asset:')) and c.ok is False]
    computer = {'checked': device is not None, 'ok': device is not None and not problems, 'problems': problems}
    return {'channel': channel, 'ai': ai, 'ai_ok': any(a['ready'] for a in ai), 'computer': computer, 'stock': stock_status(),
            'done': channel['ok'] and any(a['ready'] for a in ai) and computer['ok']}


def save_channel(channel_id: str, name: str = '') -> dict:
    """Write the YouTube channel into config.local.json (kept on this computer, never committed)."""
    channel_id = (channel_id or '').strip()
    m = re.search(r'(UC[\w-]{22})', channel_id)          # a pasted channel link works too
    if not m or not CHANNEL_ID.match(m.group(1)):
        raise ValueError('That is not a channel ID. It starts with UC and is 24 characters long.')
    import config
    path = config._LOCAL
    cfg = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    cfg['youtube_channel_id'] = m.group(1)
    if name.strip():
        cfg['channel_name'] = name.strip()[:80]
    path.write_text(json.dumps(cfg, indent=4, ensure_ascii=False), encoding='utf-8')
    # this running dashboard sees the new channel at once (a reload would also reset the file path)
    config.CONFIGURED, config.CFG, config.CHANNEL = True, cfg, cfg['youtube_channel_id']
    config.CHANNEL_NAME = cfg.get('channel_name', config.CHANNEL_NAME)
    return {'id': m.group(1), 'name': cfg.get('channel_name', '')}


# ----------------------------------------------------------------------------------------------- stock pictures
STOCK = {'pixabay': ('pixabay_key', 'https://pixabay.com/api/docs/'), 'pexels': ('pexels_key', 'https://www.pexels.com/api/new/')}
STOCK_KEY = re.compile(r'^[A-Za-z0-9_-]{16,100}$')


def _settings_path() -> Path:
    import install_assets
    return install_assets.SETTINGS


def _read_settings() -> dict:
    try:
        return json.loads(_settings_path().read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}


def stock_status() -> dict:
    """Which free stock sites have a working-looking key. Keys are never sent back, only their last 4 characters."""
    s = _read_settings()
    out = {}
    for name, (field, link) in STOCK.items():
        key = str(s.get(field) or '').strip()
        ok = bool(STOCK_KEY.match(key))
        out[name] = {'ok': ok, 'end': key[-4:] if ok else '', 'link': link}
    out['any'] = any(v['ok'] for v in out.values() if isinstance(v, dict))
    return out


def _key_works(name: str, key: str) -> bool:
    import urllib.error
    import urllib.parse
    import urllib.request
    if name == 'pixabay':
        req = urllib.request.Request('https://pixabay.com/api/videos/?' + urllib.parse.urlencode({'key': key, 'q': 'nature', 'per_page': 3}))
    else:
        req = urllib.request.Request('https://api.pexels.com/videos/search?query=nature&per_page=1', headers={'Authorization': key})
    req.add_header('User-Agent', 'video-factory-setup')
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except urllib.error.HTTPError:
        return False


def save_stock_key(name: str, key: str, check=_key_works) -> dict:
    """Test a free Pixabay/Pexels key with the site, then keep it in settings.json on this computer."""
    if name not in STOCK:
        raise ValueError('Unknown picture site.')
    key = (key or '').strip()
    if not STOCK_KEY.match(key):
        raise ValueError('That does not look like a key. Copy the whole key from the site and paste it here.')
    if not check(name, key):
        raise ValueError(f'{name.title()} did not accept this key. Check that you copied all of it.')
    s = _read_settings()
    s[STOCK[name][0]] = key
    write_private_text(_settings_path(), json.dumps(s, indent=4))
    return stock_status()


# ----------------------------------------------------------------------------------------------- 2 your channel
def channel_status(store: Store) -> dict:
    key = service.active(store)
    profile = store.channel(key) if key else None
    rec = store.recommendation(key) if key else None
    if not profile or not rec:
        return {'chosen': False, 'key': key}
    pick = next((o for o in rec.options if o.id == rec.start_with), None)
    return {'chosen': True, 'key': key, 'about': profile.niche, 'name': profile.name,
            'videos': pick.name if pick else rec.start_with, 'why': rec.why,
            'shorts_per_day': profile.shorts_per_day, 'long_per_week': profile.long_per_week}


def choose_channel(store: Store, about: str) -> dict:
    """One sentence -> a channel plan with a recommended kind of video, made the factory's active plan."""
    about = (about or '').strip()[:200]
    if len(about) < 3:
        raise ValueError('Write one sentence about your channel.')
    key, _ = service.plan_channel(store, about)
    service.recommend_for(store, key)
    service.activate(store, key)
    return channel_status(store)


# ------------------------------------------------------------------------------------------------- 3 test video
def _test_file(store: Store, key: str) -> Path:
    return store.channel_dir(key) / 'test_video.json'


def test_status(store: Store) -> dict:
    key = service.active(store)
    if not key:
        return {'state': 'none'}
    passed = next((p for p in store.pilots(key) if p.get('ok') and p.get('video')), None)
    saved = store.read_json(str(_test_file(store, key).relative_to(store.root))) or {}
    if passed:
        return {'state': 'good', 'video': f"/pilot-video/{key}/{passed['id']}", 'title': passed.get('title', ''),
                'watched': bool(saved.get('watched_' + passed['id'])), 'id': passed['id']}
    if not saved:
        return {'state': 'none'}
    if saved.get('state') in ('making', 'fixing') and key not in _test_running:
        saved.update(state='stopped', message='The dashboard was closed while the test video was being made.')
    return saved


def _save_test(store: Store, key: str, **state) -> None:
    store.write_json(str(_test_file(store, key).relative_to(store.root)), {**state, 'updated': _now()})


def start_test(store: Store, builder=None, pitcher=None) -> dict:
    """Make test videos until one passes the factory's own checks, at most TRIES. Runs in the background."""
    key = service.active(store)
    if not key:
        raise ValueError('Choose your channel first.')
    build = builder or (lambda i: service.build_pilot(store, key, i))
    pitch = pitcher or (lambda: service.make_pitches(store, key))
    from sections.setup.checks import held_test_reason

    def work():
        try:
            ideas = [i for i, p in enumerate(store.pitches(key) or pitch()) if p.verdict != 'reject']
            if not ideas:
                ideas = [i for i, p in enumerate(pitch()) if p.verdict != 'reject']
            if not ideas:
                raise RuntimeError('The factory could not find a video idea it could check. Try a broader channel topic.')
            for attempt in range(1, TRIES + 1):
                result = build(ideas[(attempt - 1) % len(ideas)])
                if result.get('ok'):
                    _save_test(store, key, state='good', attempt=attempt, tries=TRIES)
                    return
                broke = crash_reason(store, key, result)
                if broke:                    # a program error: another try would fail the same way
                    _save_test(store, key, state='stuck', attempt=attempt, tries=TRIES,
                               message=f'Something broke while making the video, so it was stopped: {broke}. '
                                       'Nothing was posted. This needs a fix, not another try.')
                    return
                reason = held_test_reason(store.channel_dir(key) / 'pilots' / str(result.get('id', '')))
                if attempt < TRIES:
                    _save_test(store, key, state='fixing', attempt=attempt + 1, tries=TRIES,
                               message=(reason or 'Some pictures did not match the narration.') +
                                       ' The factory is making a corrected video now.')
            _save_test(store, key, state='stuck', attempt=TRIES, tries=TRIES,
                       message=f'The factory tried {TRIES} times and the pictures still do not match well enough. '
                               f'{reason or "The visual review held the video."} Nothing was posted.')
        except Exception as exc:                # shown in plain words, never crashes the dashboard
            _save_test(store, key, state='stuck', message=f'The test video could not be made: {exc}'[:400])
        finally:
            with _test_lock:
                _test_running.discard(key)
    initial = {'state': 'making', 'attempt': 1, 'tries': TRIES,
               'message': 'The factory is writing a script and making your test video. This takes about an hour.'}
    with _test_lock:
        if key in _test_running:
            return test_status(store)
        _test_running.add(key)
        try:
            _save_test(store, key, **initial)
            threading.Thread(target=work, name='quickstart-test', daemon=True).start()
        except Exception:
            _test_running.discard(key)
            raise
    return initial


def crash_reason(store: Store, key: str, result: dict) -> str:
    """'' when the try was held by the factory's own quality checks (worth another try), else the program error."""
    log = store.channel_dir(key) / 'pilots' / str(result.get('id', '')) / 'render.log'
    text = log.read_text(encoding='utf-8', errors='replace') if log.is_file() else ''
    if 'Hold:' in text or 'HELD' in text or 'picture mismatches' in text or result.get('qc_pass') is False:
        return ''
    lines = [ln.strip() for ln in text.replace('\r', '\n').splitlines() if 'Error' in ln or 'Exception' in ln]
    return (lines[-1] if lines else 'the video was not made')[:200]


def mark_watched(store: Store, pilot_id: str) -> dict:
    key = service.active(store)
    if not key:
        raise ValueError('Choose your channel first.')
    saved = store.read_json(str(_test_file(store, key).relative_to(store.root))) or {}
    saved['watched_' + pilot_id] = True
    store.write_json(str(_test_file(store, key).relative_to(store.root)), saved)
    return test_status(store)


# ---------------------------------------------------------------------------------------------- voice and look
def creative_status(store: Store) -> dict:
    """The active channel's voice + style choice (Phase 8.10). saved False = the factory default is in use."""
    from sections.setup import presets
    key = service.active(store)
    cur = presets.current(store.channel_dir(key) if key else None)
    profile = store.channel(key) if key else None
    return {'saved': int(cur.get('version', 0)) > 0, 'current': cur,
            'languages': list(getattr(profile, 'languages', None) or ['en'])}


def save_creative(store: Store, prefs: dict) -> dict:
    from sections.setup import presets
    key = service.active(store)
    if not key:
        raise ValueError('Choose your channel first.')
    profile = store.channel(key)
    # Phase 8.10b: a voice that cannot speak the channel's languages, or is not installed here, is refused plainly
    presets.choose(store.channel_dir(key), prefs, note='saved in the dashboard',
                   languages=list(getattr(profile, 'languages', None) or ['en']), check_install=True)
    return creative_status(store)


# ---------------------------------------------------------------------------------------------------- 4 go live
def status(store: Store | None = None) -> dict:
    store = store or Store()
    connect = connect_status(store)
    channel = channel_status(store)
    test = test_status(store)
    launch = service.launch_status(store)
    step = (1 if not connect['done'] else 2 if not channel['chosen'] else
            3 if not (test.get('state') == 'good' and test.get('watched')) else 4)
    out = {'step': step, 'connect': connect, 'channel': channel, 'test': test, 'creative': creative_status(store),
           'live': {'on': launch['publishing'], 'at': launch.get('launched_at')}}
    from . import setup_flow
    try:
        out['flow'] = setup_flow.flow(store, out)
    except Exception as exc:                          # the extra steps must never break the original screen
        out['flow_error'] = f'{type(exc).__name__}: {exc}'[:300]
    return out


def go_live(store: Store, on: bool) -> dict:
    if on:
        s = status(store)
        f = s.get('flow') or {}
        if (f.get('next', 7) < 7) if f else s['step'] < 4:
            raise ValueError('Finish the steps above first.')
    service.launch(store, on)
    if on:                                            # going live starts the engine (it makes and posts the videos)
        try:
            from sections.ui import engine_center
            if engine_center.status().get('state') != 'running':
                engine_center.control({'action': 'start'})
        except Exception as exc:                      # shown on Engine & settings; the launch itself stands
            store.write_json('engine_start_error.json', {'error': str(exc)[:300]})
    return status(store)
