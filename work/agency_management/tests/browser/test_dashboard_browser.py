"""Real-browser tests of the dashboard (Phase 7): a real server on a free port, fixture data, the owner login, and
Chromium driven by Playwright. Nothing posts: posting code is never called and the release guard refuses anyway.
Fixtures: tests/browser/conftest.py."""
import json
import time

import pytest

pytest.importorskip('playwright.sync_api')

from sections.ui import context, security  # noqa: E402
from studio import preflight  # noqa: E402
from tests.browser.conftest import DAY, EVIL, login  # noqa: E402

def test_login_wrong_key_then_overview(site, page):
    page.goto(site.url + '/')
    page.wait_for_url('**/login')
    page.get_by_label('Owner key').fill('wrong')
    page.get_by_role('button', name='Log in').click()
    page.get_by_text('wrong owner key').wait_for()
    login(site, page)
    assert page.locator('nav a[aria-current="page"]').inner_text() == 'Overview'
    assert page.errors == []


def test_injected_title_is_text_and_deep_links_work(site, page):
    login(site, page)
    page.goto(site.url + '/#/video/S20991231_1')
    page.get_by_role('heading', level=1).wait_for()
    assert page.get_by_role('heading', level=1).inner_text() == EVIL
    assert page.evaluate('window.__xss') is None and page.locator('main img').count() == 0
    page.goto(site.url + '/#/pipeline')
    page.get_by_role('heading', name='Production pipeline').wait_for()
    page.go_back()
    page.get_by_role('heading', name=EVIL).wait_for()
    assert page.errors == []


def test_release_center_approve_and_stale_conflict(site, page):
    login(site, page)
    page.goto(site.url + '/#/releases')
    row = page.locator('tbody tr', has_text='S20991231_1')
    row.wait_for()
    row.get_by_role('button', name='Approve for YouTube').click()
    page.get_by_role('dialog').get_by_role('button', name='Yes', exact=True).click()
    row.locator('.chip', has_text='approved').wait_for()
    folder = site.root / 'Daily' / DAY / 'S20991231_1'
    assert preflight.approved(folder, 'youtube')
    (folder / 'video.mp4').write_bytes(b'rendered again while the page was open')
    row.get_by_role('button', name='Revoke approval').click()
    page.locator('main').get_by_text('this video changed since you looked at it').wait_for()
    assert preflight.decision(folder, 'youtube')['decision'] == 'approved'          # nothing changed on a stale view
    assert page.errors == []


def test_automatic_mode_needs_confirmation(site, page):
    login(site, page)
    page.goto(site.url + '/#/releases')
    auto = page.locator('input[name="mode-youtube"][value="auto"]')
    auto.wait_for()
    auto.check()
    page.get_by_role('dialog').get_by_role('button', name='Cancel').click()
    page.locator('input[name="mode-youtube"][value="each"]:checked').wait_for()
    from studio import platforms
    cfg = type('C', (), {'root': site.root})
    assert platforms.load(cfg)['youtube']['approve'] == 'each'
    page.locator('input[name="mode-youtube"][value="auto"]').check()
    page.get_by_role('dialog').get_by_role('button', name='Turn on automatic posting').click()
    page.get_by_text('YouTube: automatic after all checks').wait_for()
    assert platforms.load(cfg)['youtube']['approve'] == 'auto'
    page.locator('input[name="mode-youtube"][value="each"]').check()
    page.get_by_text('YouTube: waits for your approval').wait_for()


def test_emergency_stop_banner_on_every_screen(site, page):
    login(site, page)
    page.get_by_role('button', name='⛔ Stop all publishing').click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('textbox').fill('browser test')
    dialog.get_by_role('button', name='Stop all publishing').click()
    page.get_by_role('alert').filter(has_text='Publishing is STOPPED').wait_for()
    assert preflight.stopped(context.current())['reason'] == 'browser test'
    page.goto(site.url + '/#/quality')
    page.get_by_role('alert').filter(has_text='browser test').wait_for()
    page.get_by_role('button', name='▶ Resume publishing').click()
    page.get_by_role('dialog').get_by_role('button', name='Cancel').click()
    assert preflight.stopped(context.current()) is not None
    page.get_by_role('button', name='▶ Resume publishing').click()
    page.get_by_role('dialog').get_by_role('button', name='Resume publishing').click()
    page.locator('#stopped').wait_for(state='hidden')      # (wait_for_function would need eval: the CSP forbids it)
    assert preflight.stopped(context.current()) is None


def test_quality_and_repair(site, page):
    login(site, page)
    page.goto(site.url + '/#/quality')
    page.get_by_text('Opening <b>mismatch</b>').wait_for()                       # the gate's text, as text
    page.goto(site.url + '/#/video/S20991231_2')
    retry = page.get_by_role('button', name='Retry the stuck stages')
    retry.wait_for()
    retry.click()
    page.get_by_role('dialog').get_by_role('button', name='Yes', exact=True).click()
    page.get_by_text('Done: review').wait_for()
    st = json.loads((site.root / 'Daily' / DAY / 'S20991231_2' / 'state.json').read_text())
    assert st['stages']['review']['status'] == 'pending' and st['stages']['render']['status'] == 'done'
    assert page.get_by_role('button', name='Technical QC alone').is_disabled()


def test_theme_keyboard_and_small_screens(site, page):
    login(site, page)
    page.get_by_label('Theme').select_option('dark')
    page.reload()
    page.get_by_role('heading', name='Overview').wait_for()
    assert page.evaluate("document.documentElement.dataset.theme") == 'dark'
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == 'rgb(17, 16, 21)'
    page.get_by_label('Theme').select_option('system')
    skip = page.get_by_role('link', name='Skip to content')
    skip.focus()
    assert skip.bounding_box()['x'] >= 0                          # visible when focused
    page.keyboard.press('Enter')
    page.wait_for_url(lambda url: url.endswith('#/overview'))       # the skip link keeps the screen (was: Not found)
    assert page.get_by_role('heading', name='Not found').count() == 0
    assert page.evaluate("document.querySelector('main').contains(document.activeElement)")
    page.keyboard.press('Tab')                                    # keyboard focus continues inside the content
    assert page.evaluate("document.querySelector('main').contains(document.activeElement)")
    page.get_by_role('link', name='Release center').focus()
    page.keyboard.press('Enter')
    page.get_by_role('heading', name='Release center').wait_for()
    for width in (320, 768):
        page.set_viewport_size({'width': width, 'height': 800})
        for route in ('/#/overview', '/#/releases', '/#/quality'):
            page.goto(site.url + route)
            page.wait_for_timeout(400)
            assert page.evaluate("document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth + 1"), (width, route)


def test_one_refresh_scheduler(site, page):
    login(site, page)
    calls = []
    page.on('request', lambda r: calls.append((time.monotonic(), r.url)) if '/api/active' in r.url else None)
    for route in ('/#/pipeline', '/#/releases', '/#/overview', '/#/quality', '/#/overview'):   # navigation must not add timers
        page.goto(site.url + route)
        page.wait_for_timeout(200)
    calls.clear()
    page.wait_for_timeout(9000)
    times = [t for t, _ in calls]
    assert len(times) <= 1, f'{len(times)} activity polls in 9 s while idle (expected every 15 s)'


def test_session_end_returns_to_login(site, page):
    login(site, page)
    security.SESSIONS.clear()                                        # the server restarted / the session expired
    page.goto(site.url + '/#/releases')
    page.wait_for_url('**/login')


def test_old_anchors_open_the_native_screens(site, page):
    login(site, page)
    for anchor, heading in (('start', 'My channel'), ('special', 'Special orders'), ('fixes', 'Repair center'), ('coming', 'Content planner')):
        page.goto(site.url + '/#' + anchor)
        page.get_by_role('heading', level=1, name=heading).wait_for()


def test_unverified_editorial_hold_displays_findings_without_authorize(site, page):
    from sections.writing import editorial_v2 as ed
    from studio.state import read_json, write_json
    folder = site.root / 'Daily' / DAY / 'S20991231_1'
    state = read_json(folder / 'state.json')
    state['stages']['editorial'] = {'status': 'failed'}
    write_json(folder / 'state.json', state)
    script = 'A disputed credit.'
    write_json(folder / 'pro_job.json', {'script': script})
    finding = {'severity': 'critical', 'kind': 'factual', 'quote': script, 'what': 'Credit is unsupported.'}
    row = {'script_hash': ed.script_digest(script), 'script': script, 'critique': {'defects': [finding]},
           'score': {'decision': 'REVISE', 'total': 63}}
    write_json(folder / 'editorial_held.json', {'reviewer': {'critic_prompt': ed.CRITIC_REVISION}, 'rounds': [row]})
    login(site, page)
    page.goto(site.url + '/#/video/S20991231_1')
    page.get_by_text('Original AI score: 63/100').wait_for()
    assert page.get_by_text(ed.script_digest(script)).is_visible()
    assert page.get_by_text('Credit is unsupported.', exact=False).is_visible()
    assert page.get_by_role('button', name='Authorize exception').count() == 0


@pytest.mark.parametrize('dashboard_live', [False])
def test_setup_mode_shows_my_channel_and_blocks_full_dashboard_links(site, page, dashboard_live):
    login(site, page, '/#/overview', 'My channel')
    assert page.url.endswith('#/start')
    assert page.locator('body.setup-mode').count() == 1
    assert page.locator('nav a').count() == 0
    page.goto(site.url + '/#/pipeline')
    page.get_by_role('heading', level=1, name='My channel').wait_for()
    assert page.url.endswith('#/start')
    assert page.get_by_role('heading', name='Production pipeline').count() == 0
    assert page.errors == []


def test_factory_floor_displays_only_reported_progress(site, page):
    from studio.state import write_json
    from PIL import Image

    folder = site.root / 'Daily' / DAY / 'L20991231_9'
    inbox = folder / 'art' / 'inbox'
    inbox.mkdir(parents=True)
    Image.new('RGB', (64, 40), 'purple').save(inbox / 'A1.png')
    write_json(folder / 'art_receipts.json', {'pictures': {'A1': {'ok': True}}})
    write_json(folder / 'state.json', {'title': 'Factory Floor test job', 'status': 'running',
                                       'pipeline': [{'id': 'render'}],
                                       'stages': {'render': {'status': 'running', 'started': 'expected-attempt'}}})
    report = folder / 'reports' / 'render_progress.json'
    write_json(report, {'phase': 'shots', 'started': 'old-attempt', 'done': 9, 'total': 10})
    login(site, page)
    page.goto(site.url + '/static/factory-floor.html?job=L20991231_9')
    page.get_by_text('Factory Floor test job', exact=True).wait_for()
    page.get_by_text('1 picture saved', exact=True).wait_for()
    page.get_by_text('Detailed progress not reported', exact=False).wait_for()
    assert page.locator('#progress').get_attribute('value') is None
    write_json(report, {'phase': 'shots', 'started': 'expected-attempt', 'done': 2, 'total': 10, 'shot': 3, 'layout': 'long'})
    page.get_by_role('button', name='↻ Refresh').click()
    page.get_by_text('2 / 10 reported', exact=False).wait_for()
    assert page.locator('#progress').get_attribute('value') == '2'
    motion = page.get_by_role('button', name='Pause motion')
    motion.click()
    assert page.get_by_role('button', name='Resume motion').get_attribute('aria-pressed') == 'true'
    assert page.errors == []


def test_factory_floor_shows_script_activity(site, owner):
    from studio.state import write_json

    folder = site.root / 'Daily' / DAY / 'L20991231_8'
    write_json(folder / 'state.json', {'title': 'Example opening', 'status': 'running',
                                       'pipeline': [{'id': 'script'}],
                                       'stages': {'script': {'status': 'running', 'started': '2099-12-31T10:00:00'}}})
    write_json(folder / 'reports' / 'progress.json', {'stage': 'script', 'note': 'Writing the script and planning shots',
                                                     'at': '2099-12-31T10:00:01'})
    owner.goto(site.url + '/static/factory-floor.html?job=L20991231_8')
    owner.get_by_role('heading', name='Script and shot plan').wait_for()
    assert owner.locator('#currentStepNote').inner_text() == 'Writing the script and planning shots'
    assert owner.locator('#currentStepState').inner_text() == 'In progress'
    assert owner.errors == []
