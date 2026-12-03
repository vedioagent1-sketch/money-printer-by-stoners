"""Shared fixtures for the real-browser tests: one dashboard server per module on a free port, fixture data, the owner
key, and Chromium (installed Chrome, else Playwright's). Personal files are redirected to temporary ones."""
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

playwright = pytest.importorskip('playwright.sync_api')

import config as local_config  # noqa: E402
import dashboard  # noqa: E402
from sections.ui import context, security  # noqa: E402

DAY = '2099-12-31'
EVIL = '<img src=x onerror="window.__xss=1"> Evil title'
WAIT = 'waiting for your approval of this exact video on YouTube - it passed every check'


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


def make_video(root, vid, title, stages, bytes_=b'export', checks=None):
    folder = root / 'Daily' / DAY / vid
    pipeline = [{'id': 'voice', 'needs': ['cpu'], 'outputs': ['narration.wav']},
                {'id': 'render', 'needs': ['cpu'], 'outputs': ['video.mp4', 'qc.json']},
                {'id': 'review', 'needs': ['cpu', 'ai'], 'outputs': ['review.json']},
                {'id': 'upload', 'needs': ['browser'], 'outputs': ['published.json']}]
    save(folder / 'state.json', {'title': title, 'kind': 'youtube', 'status': 'waiting', 'pipeline': pipeline,
                                 'stages': stages, 'section_checks': checks or {}})
    save(folder / 'upload.json', {'title': title, 'description': 'Text #tag'})
    (folder / 'video.mp4').write_bytes(bytes_)
    return folder


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('browser')
    root = tmp / 'data'
    old = (context._override, dashboard.PORT, dashboard.LOCAL_HOSTS)
    import os
    old_owner = os.environ.get('FACTORY_DASHBOARD_OWNER')
    os.environ['FACTORY_DASHBOARD_OWNER'] = str(tmp / 'owner.json')
    context._override = context.for_root(root)
    old_local = local_config._LOCAL
    local_config._LOCAL = tmp / 'config.local.json'                 # Get started writes the channel here, never the real file
    from sections.voice import verdict
    old_verified = verdict.VERIFIED_FILE
    verdict.VERIFIED_FILE = tmp / 'verified.json'                    # an owner "Accept" in a test never edits the real lexicon
    extra_fixture(root)
    done = {'voice': {'status': 'done'}, 'render': {'status': 'done'}, 'review': {'status': 'done'}}
    make_video(root, 'S20991231_1', EVIL, {**done, 'upload': {'status': 'waiting', 'wait_reason': WAIT}})
    make_video(root, 'S20991231_2', 'Needs repair', {**done, 'review': {'status': 'failed', 'attempts': 3, 'error': 'mismatch'},
                                                      'upload': {'status': 'pending'}},
               checks={'pictures': {'opening': {'status': 'failed', 'problems': [{'severity': 'hold', 'what': 'Opening <b>mismatch</b>',
                                                                                  'fix_hint': 'Replace the opening shot.'}]}}})
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), dashboard.H)
    port = httpd.server_address[1]
    dashboard.PORT, dashboard.LOCAL_HOSTS = port, security.allowed_hosts(port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    key = security.new_owner_key()
    with playwright.sync_playwright() as p:
        browser = None
        for launch in (lambda: p.chromium.launch(channel='chrome'), lambda: p.chromium.launch()):
            try:
                browser = launch()
                break
            except Exception:
                continue
        if browser is None:
            pytest.skip('no Chromium could start (install Chrome, or run: python -m playwright install chromium)')
        yield type('Site', (), {'url': f'http://127.0.0.1:{port}', 'key': key, 'root': root, 'browser': browser, 'tmp': tmp})
        browser.close()
    httpd.shutdown()
    httpd.server_close()
    context._override, dashboard.PORT, dashboard.LOCAL_HOSTS = old
    local_config._LOCAL = old_local
    verdict.VERIFIED_FILE = old_verified
    if old_owner is None:
        os.environ.pop('FACTORY_DASHBOARD_OWNER', None)
    else:
        os.environ['FACTORY_DASHBOARD_OWNER'] = old_owner


@pytest.fixture
def dashboard_live():
    return True


@pytest.fixture
def page(site, dashboard_live):
    security.LIMITER.reset()
    ctx = site.browser.new_context(viewport={'width': 1280, 'height': 900})
    pg = ctx.new_page()
    if dashboard_live:
        # Full-dashboard tests model an owner who has completed onboarding. This only changes
        # the browser's quick.live.on view; it never approves posting or starts a real engine.
        def live_channel(route):
            response = route.fetch()
            quick = response.json()
            quick['live'] = {**quick['live'], 'on': True}
            route.fulfill(response=response, json=quick)
        pg.route('**/api/onboarding/quick', live_channel)
    pg.errors = []
    pg.on('pageerror', lambda e: pg.errors.append(str(e)))
    pg.on('console', lambda m: pg.errors.append(m.text) if m.type == 'error' and 'Failed to load resource' not in m.text else None)
    yield pg
    ctx.close()




def extra_fixture(root):
    """A video with a shot plan, storyboard and review notes (screening), and a TikTok copy waiting for approval."""
    folder = root / 'Daily' / DAY / 'S20991231_3'
    make_video(root, 'S20991231_3', 'Screening fixture', {'voice': {'status': 'done'}, 'render': {'status': 'done'},
                                                         'review': {'status': 'done'}, 'upload': {'status': 'pending'}})
    save(folder / 'plan.json', {'beats': [{'must_show': 'the launch tower'}, {'must_show': 'the crew'}]})
    save(folder / 'storyboard.json', {'beats': [{'start': 0, 'mode': 'still', 'sent': 0}, {'start': 3.5, 'mode': 'clip', 'sent': 1}]})
    save(folder / 'review.json', [{'opening_ok': True, 'defects': [{'shot': 2, 'severity': 'high', 'note': 'Wrong crew photo'}]}])
    v2_fixture(root)
    tt = root / 'TikTok' / 'S20991231_3_DE'
    save(tt / 'state.json', {'title': 'Kopie', 'kind': 'tiktok', 'stages': {'schedule': {'status': 'waiting', 'wait_reason': WAIT.replace('YouTube', 'TikTok')}}})
    save(tt / 'upload.json', {'title': 'Kopie', 'caption': 'Eine Geschichte #wissen'})
    (tt / 'video.mp4').write_bytes(b'copy')


def login(site, page, path='/#/overview', heading='Overview'):
    page.goto(site.url + '/login')                       # (redirects to /login are tested in the security tests)
    page.get_by_label('Owner key').fill(site.key)
    page.get_by_role('button', name='Log in').click()
    page.wait_for_url(lambda url: url.split('#')[0] == site.url + '/')
    page.goto(site.url + path)
    page.get_by_role('heading', name=heading, exact=True).wait_for()


@pytest.fixture
def owner(site, page):
    """A logged-in owner on the Overview."""
    login(site, page)
    return page


def v2_fixture(root):
    """documentary_v2 video with stored creative evidence (Phase 8.8 panel); an XSS string inside a defect."""
    folder = make_video(root, 'S20991231_4', 'Documentary fixture', {'voice': {'status': 'done'}, 'render': {'status': 'done'},
                                                                    'review': {'status': 'failed'}, 'upload': {'status': 'pending'}})
    save(folder / 'creative_profile.json', {'profile_id': 'documentary_v2', 'profile_revision': 2, 'locale': 'en', 'payload': {}})
    import wave
    with wave.open(str(folder / 'narration.wav'), 'wb') as w:          # 2 s of silence: a real, playable WAV
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b'\x00\x00' * 48000)
    save(folder / 'narration_manifest.json', {'narration_sha256': 'n1', 'segments': [
        {'id': 'b01-01', 'audio_sha256': 'a1', 'start': 0.0, 'end': 1.5, 'display': 'Haise came home.',
         'spoken': 'Haze came home.', 'attempts': 1}]})
    save(folder / 'alignment.json', {'flags': [{'kind': 'name_spelling', 'segment': 'b01-01', 'term': 'Haise', 'heard': 'hayes',
                                                'severity': 'unverified'},
                                               {'kind': 'needs_listening', 'segment': 'b01-01', 'term': '<b>Swigert</b>',
                                                'severity': 'unverified'}], 'segments': []})
    save(folder / 'localization.json', {'map': [{'de': 'd01', 'en': ['b01', 'b02'], 'claims': ['c01']}], 'new_facts': [],
                                        'hook_text': 'Die Luft wurde knapp'})
    save(folder / 'performance.json', {'render': {'wall_seconds': 73.2, 'peak_rss_mb': 784.0, 'frames_per_second': 16.8},
                                       'voice': {'voice_stage_wall_seconds': 522.8, 'segments_from_cache': 8},
                                       'ai': {'unattended_calls': 0, 'relay_calls': 6}})
    from sections.review import creative_v2
    save(folder / 'creative_qc.json', {'video_sha256': creative_v2.sha_file(folder / 'video.mp4'), 'inputs': creative_v2.fingerprints(folder),
                                       'created_at': '2099-12-31T10:00:00', 'reviewer': {'independence': 'separate call and role'},
                                       'score': {'decision': 'UNVERIFIABLE', 'total': 56.0, 'pass_mark': 85,
                                                 'ratings': {'story': 4, 'voice': None}, 'unverified': ['voice', 'audio'],
                                                 'hard_failures': [], 'listening': 'the owner has not listened yet'},
                                       'review': {'defects': [{'id': 'D1', 'start': 0.0, 'end': 5.9, 'shot_id': 'b01-s01',
                                                               'severity': 'high', 'root_cause': 'crop',
                                                               'what': '<img src=x onerror="window.__xss=2"> small opening',
                                                               'fix_hint': 'open on a detail'}]}})


@pytest.fixture
def fresh(site, monkeypatch, tmp_path):
    """A new owner: empty onboarding store, nothing connected; fake AI, scan and test-video builder."""
    import config as personal
    from onboarding import channel as channel_mod, service, setup_flow, writers
    from sections.setup import presets
    from tests.test_onboarding import draft, laptop
    data = tmp_path / 'fresh-data'
    data.mkdir()
    monkeypatch.setenv('FACTORY_DATA', str(data))
    monkeypatch.setattr(personal, '_LOCAL', tmp_path / 'config.local.json')
    for k, v in (('CONFIGURED', False), ('CHANNEL', ''), ('CFG', {}), ('CHANNEL_NAME', '')):
        monkeypatch.setattr(personal, k, v)
    monkeypatch.setattr(writers, 'status', lambda *a, **k: [
        {'id': o.id, 'kind': o.kind, 'name': f'Fake {o.name}', 'ready': True, 'link': ''} for o in writers.OPTIONS])
    monkeypatch.setattr(service, 'scan_device', lambda store, **kw: (store.save_device(laptop()), laptop())[1])
    real_propose = channel_mod.propose
    # the plan asks for English AND German videos: an English-only voice must be refused for this channel
    monkeypatch.setattr(channel_mod, 'propose', lambda text, ask=None, languages=None:
                        real_propose(text, lambda _: draft(name='Wizard Files'), ['en', 'de']))
    monkeypatch.setattr(setup_flow, 'tools_status', lambda: {'done': True, 'both': True,
        'claude': {'ok': True, 'why': 'test'}, 'codex': {'ok': True, 'why': 'test'}})
    monkeypatch.setattr(setup_flow, 'browser_status', lambda: {'ok': True, 'why': 'test',
        'browser': True, 'youtube': True, 'chatgpt': True})
    from sections.ui import engine_center
    monkeypatch.setattr(engine_center, 'status', lambda: {'state': 'running'})
    monkeypatch.setattr(presets, 'models_dir', lambda: tmp_path / 'no-models')     # Kokoro/Piper "not installed"
    built = []

    def build(store, key, index=0, **kw):
        pid = f'P2099123{len(built) + 1}_120000'
        folder = store.channel_dir(key) / 'pilots' / pid
        folder.mkdir(parents=True)
        (folder / 'video.mp4').write_bytes(b'not really a video')
        (folder / 'pilot.json').write_text(json.dumps({'id': pid, 'ok': True, 'video': str(folder / 'video.mp4'),
                                                       'title': 'Fake test video'}))
        built.append(pid)
        return {'ok': True, 'id': pid}
    monkeypatch.setattr(service, 'build_pilot', build)
    monkeypatch.setattr(service, 'make_pitches', lambda store, key, **kw: [type('P', (), {'verdict': 'go'})()])
    return type('Fresh', (), {'data': data, 'built': built, 'local': tmp_path / 'config.local.json'})
