"""Phase 8.10b: the whole 5-step Get started wizard in a real browser, as a brand-new owner sees it - from an EMPTY
onboarding data root (FACTORY_DATA points at a fresh folder): Connect (a fake channel ID, a fake ready AI, a fake
computer scan), Your channel (a fake AI plan), Voice & look (save), Test video (a fake builder), Go live (gated until
the test video is watched). Nothing is posted and no real AI, model or network is used. Fixtures: conftest.py."""
import json

import pytest

pytest.importorskip('playwright.sync_api')

CHANNEL_ID = 'UC' + 'W' * 22


@pytest.fixture
def fresh(site, monkeypatch, tmp_path):
    """A new owner: empty onboarding store, nothing connected; fake AI, scan and test-video builder."""
    import config as personal
    from onboarding import channel as channel_mod, service, writers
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


def test_new_owner_walks_through_all_five_steps(site, owner, fresh):
    page = owner
    page.goto(f'{site.url}/#/start')
    page.get_by_role('heading', level=1, name='Get started').wait_for()

    # 1 Connect
    page.get_by_role('heading', name='Step 1 · Connect').wait_for()
    steps = page.get_by_role('list', name='Steps')
    assert steps.inner_text().split('\n') == ['1. Connect', '2. Your channel', '3. Voice & look', '4. Test video', '5. Go live']
    page.get_by_label('YouTube Channel ID').fill(CHANNEL_ID)
    page.get_by_label('Channel name').fill('Wizard channel')
    page.get_by_role('button', name='Connect channel').click()
    page.get_by_text('YouTube channel: Wizard channel').wait_for()
    assert json.loads(fresh.local.read_text())['youtube_channel_id'] == CHANNEL_ID
    page.get_by_role('button', name='Check this computer').click()
    # with everything connected the wizard moves on by itself

    # 2 Your channel
    page.get_by_role('heading', name='Step 2 · Your channel').wait_for()
    page.get_by_label('What your channel is about').fill('Engineering decisions of the space race')
    page.get_by_role('button', name='Find the best videos for this →').click()
    # 3 Voice & look (the wizard moves on once the plan is made; step 2 can be reopened to check it)
    page.get_by_role('heading', name='Step 3 · Voice & look').wait_for(timeout=15000)
    page.get_by_role('button', name='2. Your channel ✓').click()
    page.get_by_text('Engineering decisions of the space race').wait_for()
    page.get_by_role('button', name='Yes, this →').click()
    page.get_by_role('heading', name='Step 3 · Voice & look').wait_for()
    kokoro = page.locator('#voice-kokoro_michael')
    kokoro.wait_for()
    assert kokoro.is_disabled() and page.locator('#voice-piper_cori').is_disabled()
    why = page.locator('#voice-kokoro_michael-why').inner_text()
    assert 'speaks only English' in why and 'German' in why
    assert 'not installed' in page.locator('#voice-piper_cori-why').inner_text()
    assert 'listening sample is missing' in page.locator('#voice-chatterbox_paragraph-why').inner_text()
    page.locator('#voice-chatterbox_paragraph').check()
    page.locator('#style-investigative').check()
    page.get_by_label('Weight of style Investigative').fill('100')         # same weight as cinematic: 50/50
    summary = page.locator('div.panel', has_text='Your configuration')
    summary.get_by_text('Voice 2 · Chatterbox · whole paragraph').wait_for()
    assert '50% Cinematic + 50% Investigative' in summary.inner_text()
    page.get_by_role('button', name='Save voice and look').click()

    # 4 Test video
    page.get_by_role('heading', name='Step 4 · Test video').wait_for()
    prefs = next((fresh.data / 'onboarding' / 'channels').glob('*/creative_prefs.json'))
    cur = json.loads(prefs.read_text())['current']
    assert cur['voice'] == 'chatterbox_paragraph' and cur['styles'] == {'cinematic': .5, 'investigative': .5}
    assert cur['version'] == 1
    assert page.get_by_role('button', name='5. Go live').count() == 0, 'Go live is locked before the test video'
    page.get_by_role('button', name='Make my test video').click()
    page.get_by_text('Good to go').wait_for(timeout=30000)          # the page re-checks every 20 s
    assert fresh.built and page.locator('video.preview').get_attribute('src').startswith('/pilot-video/')
    page.get_by_role('button', name="I watched it, it's good →").click()       # moves on to Go live by itself

    # 5 Go live: nothing was posted so far; the owner's explicit go is recorded in the (test) store only
    page.get_by_role('heading', name='Step 5 · Go live').wait_for()
    assert not (fresh.data / 'onboarding' / 'launch.json').exists()
    page.once('dialog', lambda d: d.accept())
    page.get_by_role('button', name='Go live', exact=True).click()
    page.get_by_text("You're live").wait_for()
    assert json.loads((fresh.data / 'onboarding' / 'launch.json').read_text())['approved'] is True
    assert page.errors == []
