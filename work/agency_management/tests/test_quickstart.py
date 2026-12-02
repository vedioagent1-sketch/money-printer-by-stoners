"""Get started: 4 plain steps, a channel ID saved locally, test videos retried until one passes, Go live gated."""
import json
import os
import time

import pytest

import config as personal
from onboarding import quickstart as q, service
from onboarding.store import Store
from tests.test_onboarding import draft, laptop


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(personal, '_LOCAL', tmp_path / 'config.local.json')
    monkeypatch.setattr(personal, 'CONFIGURED', False)
    monkeypatch.setattr(personal, 'CHANNEL', '')
    monkeypatch.setattr(personal, 'CFG', {})
    monkeypatch.setattr(personal, 'CHANNEL_NAME', 'My Channel')
    monkeypatch.setattr(q, 'connect_status', lambda st: {'done': True, 'channel': {'ok': personal.CONFIGURED,
                        'name': personal.CHANNEL_NAME, 'id': personal.CHANNEL}, 'ai': [], 'ai_ok': True,
                        'computer': {'checked': True, 'ok': True, 'problems': []}})
    s = Store(tmp_path)
    s.save_device(laptop())
    return s


def wait_test(store, until=('good', 'stuck'), timeout=30.0):
    # the test video runs in a background thread; slow CI machines need more than a few seconds (24 Nov)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = q.test_status(store)
        if t.get('state') in until and not q._test_running:
            return t
        time.sleep(.02)
    raise AssertionError(q.test_status(store))


def plan(store):
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    service.recommend_for(store, key)
    service.activate(store, key)
    return key


def test_channel_id_is_saved_locally_and_a_link_works(store, tmp_path):
    with pytest.raises(ValueError, match='starts with UC'):
        q.save_channel('my channel')
    q.save_channel('https://www.youtube.com/channel/UC' + 'a' * 22, 'Mission Files')
    saved = json.loads((tmp_path / 'config.local.json').read_text())
    assert saved['youtube_channel_id'] == 'UC' + 'a' * 22 and saved['channel_name'] == 'Mission Files'
    assert personal.CHANNEL == 'UC' + 'a' * 22


def test_steps_follow_what_is_done(store):
    assert q.status(store)['step'] == 2
    plan(store)
    s = q.status(store)
    assert s['step'] == 3 and s['channel']['chosen'] and s['test']['state'] == 'none'
    with pytest.raises(ValueError, match='Finish the steps'):
        q.go_live(store, True)


def test_test_video_is_visible_before_worker_gets_scheduled(store, monkeypatch):
    plan(store)
    pending = []

    class DeferredThread:
        def __init__(self, *, target, **kwargs):
            self.target = target

        def start(self):
            pending.append(self.target)

    monkeypatch.setattr(q.threading, 'Thread', DeferredThread)
    q.start_test(store, pitcher=lambda: [])
    try:
        assert q.status(store)['test']['state'] == 'making'
        assert q.start_test(store)['state'] == 'making'
        assert len(pending) == 1
    finally:
        pending[0]()
    assert q.status(store)['test']['state'] == 'stuck'


def test_held_test_video_is_fixed_by_a_new_try_until_one_passes(store):
    key = plan(store)
    calls = []

    def build(i):
        calls.append(i)
        ok = len(calls) == 2
        pid = f'P2099010{len(calls)}_120000'
        folder = store.channel_dir(key) / 'pilots' / pid
        folder.mkdir(parents=True)
        (folder / 'video.mp4').write_bytes(b'x')
        (folder / 'pilot.json').write_text(json.dumps({'id': pid, 'ok': ok, 'video': str(folder / 'video.mp4'), 'title': 't'}))
        (folder / 'render.log').write_text('' if ok else 'studio.stages.Hold: 4 serious picture mismatches')
        return {'ok': ok, 'id': pid}
    store.save_pitches(key, [])
    q.start_test(store, builder=build, pitcher=lambda: [type('P', (), {'verdict': 'go'})()])
    t = wait_test(store)
    assert t['state'] == 'good' and len(calls) == 2 and not t['watched']
    assert q.status(store)['step'] == 3                       # a person still has to watch it
    q.mark_watched(store, t['id'])
    assert q.status(store)['step'] == 4


def failed_try(store, key, n, log):
    pid = f'P2099020{n}_120000'
    folder = store.channel_dir(key) / 'pilots' / pid
    folder.mkdir(parents=True)
    (folder / 'render.log').write_text(log)
    return {'ok': False, 'id': pid}


def test_gives_up_after_three_held_tries_and_posts_nothing(store):
    key = plan(store)
    calls = []
    hold = 'studio.stages.Hold: 6 serious picture mismatches after 3 review round(s)'
    q.start_test(store, builder=lambda i: calls.append(i) or failed_try(store, key, len(calls), hold),
                 pitcher=lambda: [type('P', (), {'verdict': 'go'})()])
    t = wait_test(store)
    assert t['state'] == 'stuck' and len(calls) == q.TRIES and 'Nothing was posted' in t['message']


def test_a_crash_is_reported_as_a_crash_and_not_retried(store):
    key = plan(store)
    calls = []
    crash = 'Traceback ...\nImportError: TorchCodec is required for save_with_torchcodec.\n'
    q.start_test(store, builder=lambda i: calls.append(i) or failed_try(store, key, len(calls), crash),
                 pitcher=lambda: [type('P', (), {'verdict': 'go'})()])
    t = wait_test(store)
    assert t['state'] == 'stuck' and len(calls) == 1
    assert 'Something broke' in t['message'] and 'TorchCodec' in t['message'] and 'pictures' not in t['message']


def test_stock_key_is_tested_saved_locally_and_never_sent_back(tmp_path, monkeypatch):
    import install_assets
    f = tmp_path / 'settings.json'
    f.write_text(json.dumps({'ffmpeg': 'ffmpeg', 'pixabay_key': '(dev: copied at runtime)'}))
    monkeypatch.setattr(install_assets, 'SETTINGS', f)
    assert q.stock_status()['any'] is False                      # a placeholder is not a key
    with pytest.raises(ValueError, match='does not look like a key'):
        q.save_stock_key('pixabay', 'my key')
    with pytest.raises(ValueError, match='did not accept'):
        q.save_stock_key('pixabay', 'a' * 30, check=lambda n, k: False)
    st = q.save_stock_key('pixabay', '12345678-' + 'b' * 24, check=lambda n, k: True)
    assert st['any'] and st['pixabay'] == {'ok': True, 'end': 'bbbb', 'link': q.STOCK['pixabay'][1]}
    assert 'b' * 24 not in json.dumps(st)
    saved = json.loads(f.read_text())
    if os.name == 'posix':
        assert f.stat().st_mode & 0o777 == 0o600
    assert saved['pixabay_key'] == '12345678-' + 'b' * 24 and saved['ffmpeg'] == 'ffmpeg'


def test_footage_skips_placeholder_keys():
    import importlib.util, pathlib
    spec = importlib.util.find_spec('footage')
    if spec is None:
        from studio import legacy
        from sections.platform.paths import add_import_paths
        add_import_paths()
    import footage
    assert footage.real_key('(dev: copied at runtime)') == '' and footage.real_key('FREE key from https://x') == ''
    assert footage.real_key('12345678-' + 'c' * 24).startswith('12345678')
