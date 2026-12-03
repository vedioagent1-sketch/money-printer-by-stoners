"""Phase 8.10b: the whole 7-step Get started wizard in a real browser, as a brand-new owner sees it - from an EMPTY
onboarding data root (FACTORY_DATA points at a fresh folder): Connect (a fake channel ID, a fake ready AI, a fake
computer scan), Your channel (a fake AI plan), Voice & look (save), Test video (a fake builder), Go live (gated until
the test video is watched). Nothing is posted and no real AI, model or network is used. Fixtures: conftest.py."""
import json
from threading import Event

import pytest

pytest.importorskip('playwright.sync_api')

CHANNEL_ID = 'UC' + 'W' * 22



@pytest.mark.parametrize('dashboard_live', [False])
def test_new_owner_walks_through_all_seven_steps(site, page, fresh, dashboard_live, monkeypatch):
    from onboarding import service
    from tests.browser.conftest import login

    release_build = Event()
    build = service.build_pilot

    def delayed_build(*args, **kwargs):
        if not release_build.wait(timeout=30):
            raise TimeoutError('browser did not see the test video in progress')
        return build(*args, **kwargs)

    monkeypatch.setattr(service, 'build_pilot', delayed_build)
    login(site, page, '/#/start', 'My channel')

    # 1 Scan; no real hardware/model/AI checks are run.
    page.get_by_role('heading', name='Step 1 · Scan this computer').wait_for()
    steps = page.get_by_role('list', name='Steps')
    assert steps.locator('li').count() == 7
    page.get_by_role('button', name='Start the scan').click()
    page.get_by_role('heading', name='Step 2 · Connect your tools').wait_for()

    # 2 Connect a test YouTube channel, and check a fake BrowserOS connection.
    page.get_by_label('YouTube channel ID').fill(CHANNEL_ID)
    page.get_by_role('button', name='Connect channel').click()
    page.get_by_text('YouTube channel:').wait_for()
    assert json.loads(fresh.local.read_text())['youtube_channel_id'] == CHANNEL_ID
    page.get_by_role('button', name='Check BrowserOS', exact=True).click()
    page.get_by_role('heading', name='Step 3 · Your channel').wait_for()

    # 3 Channel plan, then 4 style. Reopen the style step to check voice selection.
    page.get_by_label('What your channel is about').fill('Engineering decisions of the space race')
    page.get_by_role('button', name='Set up my channel →').click()
    page.get_by_role('heading', name='Step 4 · Choose the style').wait_for(timeout=15000)
    page.locator('.style-card', has_text="The factory's own recommendation").get_by_role('button', name='Choose this style').click()
    page.get_by_role('heading', name='Step 6 · First video').wait_for()
    steps.get_by_role('button', name='Choose the style', exact=False).click()
    page.get_by_role('heading', name='Step 4 · Choose the style').wait_for()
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

    # 5 Amounts, then 6 First video.
    steps.get_by_role('button', name='How much and when', exact=False).click()
    page.get_by_role('heading', name='Step 5 · How much and when').wait_for()
    page.get_by_role('button', name='Save', exact=True).click()
    page.get_by_role('heading', name='Step 6 · First video').wait_for()
    prefs = next((fresh.data / 'onboarding' / 'channels').glob('*/creative_prefs.json'))
    cur = json.loads(prefs.read_text())['current']
    assert cur['voice'] == 'chatterbox_paragraph' and cur['styles'] == {'cinematic': .5, 'investigative': .5}
    assert cur['version'] == 1
    assert steps.get_by_role('button', name='Go live', exact=False).count() == 0, 'Go live is locked before the test video'
    try:
        page.get_by_role('button', name='Make my test video').click()
        page.get_by_text('The factory is writing a script and making your test video.', exact=False).wait_for()
    finally:
        release_build.set()
    page.get_by_text('Good to go').wait_for()
    assert fresh.built and page.locator('video.preview').get_attribute('src').startswith('/pilot-video/')
    page.get_by_role('button', name="I watched it, it's good →").click()       # moves on to Go live by itself

    # 7 Go live: nothing was posted so far; the owner's explicit go is recorded in the (test) store only
    page.get_by_role('heading', name='Step 7 · Go live').wait_for()
    assert not (fresh.data / 'onboarding' / 'launch.json').exists()
    page.locator('main section').get_by_role('button', name='Go live', exact=True).click()
    page.get_by_role('button', name='Pause posting').wait_for()
    assert page.locator('nav a').count() > 1
    assert json.loads((fresh.data / 'onboarding' / 'launch.json').read_text())['approved'] is True
    assert page.errors == []
