"""Real-browser tests of every workflow migrated from the classic dashboard (Phase 7, parity). Fixtures:
tests/browser/conftest.py. Nothing posts; Get started writes its channel into a temporary config.local.json."""
import json

import pytest

pytest.importorskip('playwright.sync_api')

from studio import platforms  # noqa: E402


def go(site, page, route, heading):
    page.goto(f'{site.url}/#/{route}')
    page.get_by_role('heading', level=1, name=heading).wait_for()


def test_get_started_connects_a_channel(site, owner):
    go(site, owner, 'start', 'Get started')
    owner.get_by_role('heading', name='Step 1 · Connect').wait_for()
    owner.get_by_label('YouTube Channel ID').fill('not a channel')
    owner.get_by_role('button', name='Connect channel').click()
    owner.locator('main').get_by_text('That is not a channel ID').wait_for()
    owner.get_by_role('button', name="I don't have a YouTube channel yet").click()
    owner.get_by_text('Make your YouTube channel (free, about 5 minutes)').wait_for()
    owner.get_by_label('YouTube Channel ID').fill('UC' + 'A' * 22)
    owner.get_by_label('Channel name').fill('Fixture channel')
    owner.get_by_role('button', name='Connect channel').click()
    owner.get_by_text('YouTube channel: Fixture channel').wait_for()
    saved = json.loads((site.tmp / 'config.local.json').read_text())
    assert saved['youtube_channel_id'] == 'UC' + 'A' * 22 and owner.errors == []


def test_setup_sections_and_validation(site, owner):
    go(site, owner, 'setup', 'Setup')
    for name in ('Your channels', 'This computer', 'AI writers', 'Channel plan', 'Your situation', 'What to make',
                 'Pitches and pilot', 'Roadmap', 'Launch'):
        owner.get_by_role('heading', level=2, name=name).wait_for()
    owner.get_by_label('Your niche').fill('x')
    owner.get_by_role('button', name='Design my channel').click()
    owner.get_by_text('Write a few words about your niche first.').first.wait_for()
    owner.get_by_text('Design or choose a channel above first.').wait_for()
    owner.get_by_role('button', name='Save my choice').wait_for()                 # AI writers loaded
    assert owner.errors == []


def test_writing_studio(site, owner):
    go(site, owner, 'writer', 'Writing studio')
    owner.get_by_text('nightly run at').wait_for()
    owner.get_by_role('button', name="Write today's videos now").wait_for()


def test_special_order_saves_a_custom_request_and_never_renders(site, owner):
    go(site, owner, 'orders', 'Special orders')
    owner.get_by_role('heading', name='New order').wait_for()
    owner.get_by_role('button', name='Make and post').click()
    owner.locator('main').get_by_text('Write a topic first.').wait_for()
    custom = owner.locator('main select').nth(0)               # (the header has the theme select)
    values = custom.evaluate("s => [...s.options].map(o => o.value)")
    other = next(v for v in values if v != 'source')
    custom.select_option(other)
    owner.get_by_role('textbox').first.fill('Fixture topic for a custom production')
    owner.get_by_role('button', name='Save custom request').click()
    owner.locator('main [role=status]').get_by_text('saved for manual production').wait_for()
    owner.get_by_text('Fixture topic for a custom production').last.wait_for()


def test_catalog_is_capability_aware(site, owner):
    go(site, owner, 'catalog', 'Production catalog')
    owner.get_by_role('heading', name='Productions on this computer').wait_for()
    owner.get_by_text('No scan yet').wait_for()
    owner.get_by_role('heading', name='Story formats').wait_for()


def test_library_search_and_screening(site, owner):
    go(site, owner, 'library', 'Video library')
    owner.get_by_label('Find a video').fill('no-such-video')
    owner.get_by_text('No video matches.').wait_for()
    go(site, owner, 'video/S20991231_3', 'Screening fixture')
    owner.get_by_role('heading', name='Screening', exact=True).wait_for()
    owner.get_by_text('the launch tower').wait_for()
    owner.get_by_label('Only shots with review notes').check()
    owner.locator('ol.shots').get_by_text('Wrong crew photo').wait_for()
    assert owner.locator('ol.shots').get_by_text('the launch tower').count() == 0


def test_tiktok_screen(site, owner):
    go(site, owner, 'tiktok', 'TikTok')
    owner.get_by_text('Eine Geschichte #wissen').wait_for()
    owner.get_by_role('link', name='Change TikTok settings').click()
    owner.get_by_role('heading', level=1, name='Platform settings').wait_for()


def test_platform_settings_save_and_confirm_automatic(site, owner):
    go(site, owner, 'platforms', 'Platform settings')
    owner.get_by_label('Posted per day (0–5)', exact=True).fill('2')
    owner.get_by_label('Posted per day (0–5)', exact=True).press('Tab')
    owner.locator('main').get_by_text('Saved:').wait_for()
    cfg = type('C', (), {'root': site.root})
    assert platforms.load(cfg)['tiktok']['per_day'] == 2
    owner.once('dialog', lambda d: d.dismiss())
    owner.locator('input[name="approve-tiktok"][value="auto"]').click()      # cancelled: the screen resets the choice
    owner.wait_for_timeout(600)
    assert platforms.load(cfg)['tiktok']['approve'] == 'each'
    assert owner.locator('input[name="approve-tiktok"][value="each"]').is_checked()


def test_analytics_planner_live_and_logs(site, owner):
    for route, heading, text in (('analytics', 'Analytics', 'Median Short views'), ('planner', 'Content planner', 'Coming up'),
                                 ('live', 'Live work', 'Running programs'), ('log', 'Activity log', 'Errors and fixes'),
                                 ('overview', 'Overview', 'Disk space')):
        go(site, owner, route, heading)
        owner.get_by_text(text).first.wait_for()
    assert owner.errors == []


def test_assistant_answers_and_drafts_an_order(site, owner):
    pending = []
    def hold_state(route):
        pending.append(route)

    owner.route('**/api/state', hold_state)
    with owner.expect_request('**/api/state'):
        owner.goto(f'{site.url}/?assistant_test=1#/assistant')
    owner.get_by_role('heading', level=1, name='Assistant').wait_for()
    question = owner.get_by_label('Your question')
    question.fill('help')
    pending[0].continue_()
    owner.get_by_role('log').get_by_text('Factory briefing').wait_for()
    owner.unroute('**/api/state', hold_state)
    assert question.input_value() == 'help'
    owner.get_by_role('button', name='Ask', exact=True).click()
    owner.get_by_text('give a factory briefing').wait_for()
    owner.get_by_label('Your question').fill('Draft a short about Batman')
    owner.get_by_role('button', name='Ask', exact=True).click()
    owner.get_by_role('button', name='Review draft').click()
    owner.get_by_role('heading', level=1, name='Special orders').wait_for()
    assert owner.get_by_role('textbox').first.input_value() == 'Batman'
    assert owner.locator('main select').filter(has_text='Create only (download)').input_value() == 'download'


def test_every_screen_loads_without_errors_and_fits_a_phone(site, owner):
    routes = ['overview', 'live', 'pipeline', 'library', 'assistant', 'start', 'setup', 'writer', 'orders', 'catalog', 'planner',
              'quality', 'repairs', 'releases', 'platforms', 'tiktok', 'analytics', 'capabilities', 'engine', 'log', 'audit']
    owner.set_viewport_size({'width': 320, 'height': 800})
    for route in routes:
        owner.goto(f'{site.url}/#/{route}')
        owner.locator('main h1').wait_for()
        owner.wait_for_timeout(300)
        assert owner.evaluate("document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth + 1"), route
    assert [e for e in owner.errors if 'Content Security Policy' in e or 'Error' in e] == []


def test_documentary_v2_creative_evidence_panel(site, owner):
    owner.goto(f'{site.url}/#/video/S20991231_4')
    panel = owner.get_by_role('region', name='Creative evidence')
    panel.get_by_role('heading', name='Creative evidence').wait_for()
    panel.get_by_text('matches this export').wait_for()
    panel.get_by_text('UNVERIFIABLE').first.wait_for()
    panel.get_by_text('unverified: voice, audio').wait_for()
    panel.get_by_text('small opening', exact=False).wait_for()            # defect text shown as text, not markup
    panel.get_by_text('Haise').first.wait_for()
    panel.get_by_text('d01 ← b01 + b02', exact=False).wait_for(state='attached')
    assert owner.evaluate('window.__xss') is None
    assert not owner.errors, owner.errors
    owner.goto(f'{site.url}/#/video/S20991231_3')                          # a legacy video shows no creative panel
    owner.get_by_role('heading', name='Section checks').wait_for()
    assert owner.get_by_role('region', name='Creative evidence').count() == 0


def test_owner_listens_and_accepts_a_flagged_word_without_a_terminal(site, owner):
    owner.goto(f'{site.url}/#/video/S20991231_4')
    panel = owner.get_by_role('region', name='Narration listening')
    panel.get_by_role('heading', name='Narration listening').wait_for()
    panel.get_by_text('a hint, not proof', exact=False).first.wait_for()
    panel.get_by_text('Read by the voice as: Haze came home.').wait_for()
    assert panel.locator('audio').count() == 1
    status = owner.evaluate("""async () => { const r = await fetch(document.querySelector('audio.narration').src,
        {headers: {Range: 'bytes=0-99'}}); return [r.status, r.headers.get('content-type'), (await r.arrayBuffer()).byteLength]; }""")
    assert status == [206, 'audio/wav', 100]
    row = panel.locator('ul.list li', has_text='Haise')
    row.get_by_role('button', name='Accept').click()
    panel.get_by_role('status').get_by_text('Haise: accepted', exact=False).wait_for()
    panel.locator('ul.list li', has_text='Haise').get_by_text('accepted').wait_for()
    import json
    rec = json.loads((site.root / 'Daily' / '2099-12-31' / 'S20991231_4' / 'voice_listening.json').read_text())
    assert rec['checks'][-1]['audio_sha256'] == 'a1' and rec['checks'][-1]['by'] == 'owner (dashboard)'
    panel.get_by_text('<b>Swigert</b>', exact=True).wait_for()           # shown as text, never as markup
    assert panel.locator('.voice-verdict').get_by_text('<b>Swigert</b>', exact=False).count() == 1, 'verdict list: text too'
    assert not owner.errors, owner.errors


def test_dashboard_relative_links_keep_the_current_origin(owner):
    report = owner.evaluate("""async () => {
        const {safeUrl} = await import('/static/js/core/dom.js');
        const slash = String.fromCharCode(92);
        return [safeUrl('/video/example'), safeUrl('#/setup'), safeUrl('/' + slash + 'outside.invalid/a'),
                safeUrl('https://example.invalid/source'), safeUrl('javascript:alert(1)')];
    }""")
    assert report == ['/video/example', '#/setup', '#', 'https://example.invalid/source', '#']
