"""The extra Get started steps for a new installation (owner, 2 Dec 2026):

  scan -> connect tools (Claude, Codex, BrowserOS with YouTube + ChatGPT) -> channel -> style -> how much / when ->
  first video -> go live.

Everything here is local: tool status comes from the tools' own status commands; "Sign in" starts the tool's own
login, which opens a browser window on this computer (the owner signs in there - the factory never sees a password).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .store import Store

AGENCY = Path(__file__).resolve().parents[1]
STYLES = {
    'comic_story': {'name': 'Comic story', 'line': "One subject's whole story as a long video in chapters; every chapter "
                                                     'is also its own Short. Painted illustration, animation, narration.',
                    'samples': ['https://youtu.be/8ZU37Pe_IE0', 'https://youtu.be/TzVpkoD5h7g', 'https://youtu.be/VUbnr_GzU4c']},
    'factory': {'name': "The factory's own recommendation", 'line': 'Documentary-style Shorts and long videos chosen for '
                                                                     'your topic (archive pictures, stock, graphics).',
                'samples': []},
}


def _run(args: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '') + (p.stderr or '')
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def _bin(name: str) -> str | None:
    return shutil.which(name) or (str(Path.home() / '.local' / 'bin' / name)
                                   if (Path.home() / '.local' / 'bin' / name).exists() else None)


# ---------------------------------------------------------------- tools
def claude_status() -> dict[str, Any]:
    b = _bin('claude')
    if not b:
        return {'ok': False, 'installed': False, 'why': 'Claude Code is not installed', 'link': 'https://claude.com/claude-code'}
    rc, out = _run([b, 'auth', 'status'])
    try:
        st = json.loads(out[out.index('{'):])
    except ValueError:
        st = {}
    if not st.get('loggedIn'):
        return {'ok': False, 'installed': True, 'why': 'not signed in'}
    plan = st.get('planTier') or st.get('subscriptionType') or ''
    return {'ok': True, 'installed': True, 'why': f'signed in ({plan} plan)' if plan else 'signed in'}


def codex_status() -> dict[str, Any]:
    b = _bin('codex')
    if not b:
        return {'ok': False, 'installed': False, 'why': 'Codex is not installed', 'link': 'https://github.com/openai/codex'}
    rc, out = _run([b, 'login', 'status'])
    ok = rc == 0 and 'not logged in' not in out.lower()
    return {'ok': ok, 'installed': True, 'why': 'signed in with ChatGPT' if ok else 'not signed in'}


def _neo(code: str, timeout: int = 40) -> tuple[bool, str]:
    script = ('import sys,json;sys.path.insert(0,sys.argv[1]);from neo_transport import Neo;'
              'print(json.dumps(Neo().run(sys.argv[2])))')
    try:
        p = subprocess.run([sys.executable, '-c', script, str(AGENCY), code], capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, 'BrowserOS did not answer'
    return p.returncode == 0, p.stdout if p.returncode == 0 else p.stderr[-300:]


def browser_status() -> dict[str, Any]:
    """BrowserOS reachable, YouTube Studio open for the connected channel, chatgpt.com signed in."""
    import config
    ok, _ = _neo('return 1;', 15)
    if not ok:
        return {'ok': False, 'browser': False, 'youtube': False, 'chatgpt': False,
                'why': 'BrowserOS is not running - open BrowserOS (the browser for agents)'}
    cid = getattr(config, 'CHANNEL', '') or ''
    yt = False
    if cid:
        good, out = _neo(f"const p=await browser.open('https://studio.youtube.com/channel/{cid}/videos');"
                         "await p.waitForTime(6000);const t=await p.read();await p.close();return t.slice(0,2500);")
        yt = good and 'Channel content' in out
    good, out = _neo("const p=await browser.open('https://chatgpt.com/');await p.waitForTime(5000);"
                     "const t=(await p.snapshot({mode:'interactive'})).text;await p.close();"
                     "return {login: t.includes('button \\\"Log in\\\"'), ask: t.includes('Ask ChatGPT')};")
    gpt = good and '"login": false' in out and '"ask": true' in out
    why = [] if yt else ['YouTube: sign in to YouTube in BrowserOS with the account that owns your channel']
    why += [] if gpt else ['ChatGPT: sign in to chatgpt.com in BrowserOS']
    return {'ok': yt and gpt, 'browser': True, 'youtube': yt, 'chatgpt': gpt, 'why': '; '.join(why) or 'ready'}


def tools_status() -> dict[str, Any]:
    c, x = claude_status(), codex_status()
    # Either one runs the whole factory (owner, 3 Dec 2026): Claude, or Codex with web search and attached pictures
    # (studio/pro/ai.py codex_with_tools). Both connected is recommended: the load is shared and one covers the
    # other's usage limit.
    return {'claude': c, 'codex': x, 'done': c['ok'] or x['ok'], 'both': c['ok'] and x['ok']}


def sign_in(tool: str) -> dict[str, Any]:
    """Start the tool's own sign-in: it opens a browser window on this computer where the owner signs in."""
    if tool == 'claude':
        b = _bin('claude')
        args = [b, 'auth', 'login'] if b else None
    elif tool == 'codex':
        b = _bin('codex')
        args = [b, 'login'] if b else None
    elif tool in ('youtube', 'chatgpt'):
        url = 'https://studio.youtube.com/' if tool == 'youtube' else 'https://chatgpt.com/'
        ok, why = _neo(f"const p=await browser.open('{url}');return p.id;")
        return {'started': ok, 'message': f'{tool.title()} opened in BrowserOS - sign in there, then press Check again.'
                if ok else 'BrowserOS is not running - open it first'}
    else:
        raise ValueError('unknown tool')
    if not args:
        raise ValueError(f'{tool} is not installed on this computer')
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return {'started': True, 'message': 'A sign-in page opened in your browser - sign in there, then press Check again.'}


# ---------------------------------------------------------------- style
def style_status(store: Store) -> dict[str, Any]:
    from . import service
    key = service.active(store)
    chosen = store.read_json(f'channels/{key}/style.json') if key else None
    return {'chosen': (chosen or {}).get('style'), 'options': STYLES}


def choose_style(store: Store, style: str, long_per_week: int = 2) -> dict[str, Any]:
    from . import service
    from .models import Series
    if style not in STYLES:
        raise ValueError('choose one of the styles')
    key = service.active(store)
    if not key:
        raise ValueError('set up your channel first')
    profile = store.channel(key)
    if style == 'comic_story':
        profile.series = [Series(name='The ENTIRE Story', format='long', recipe_id='comic_story',
                                 promise="One subject's whole story in chapters; every chapter is also its own Short")]
        profile.visual_sources = ['ai_image']
        profile.shorts_per_day = 0                       # the Shorts are the long videos' chapters
        profile.long_per_week = max(1, min(7, int(long_per_week or 2)))
        store.save_channel(profile)
    store.write_json(f'channels/{key}/style.json', {'style': style})
    service.recommend_for(store, key)
    return style_status(store)


# ---------------------------------------------------------------- how much and when
def amounts_status(store: Store, cfg) -> dict[str, Any]:
    from studio import platforms
    from . import service
    key = service.active(store)
    p = store.channel(key) if key else None
    yt = platforms.load(cfg)['youtube']
    return {'long_per_week': p.long_per_week if p else 0, 'shorts_per_day': yt['shorts_per_day'],
            'short_times': yt['short_times'], 'comic_images': yt['comic_images'], 'comic_clips': yt['comic_clips'],
            'approve': yt['approve'], 'saved': bool(yt['comic_images']) or style_status(store)['chosen'] != 'comic_story'}


def save_amounts(store: Store, cfg, body: dict) -> dict[str, Any]:
    from studio import platforms, slots
    from . import service
    key = service.active(store)
    if not key:
        raise ValueError('set up your channel first')
    profile = store.channel(key)
    profile.long_per_week = max(0, min(7, int(body.get('long_per_week', profile.long_per_week))))
    store.save_channel(profile)
    data = platforms.load(cfg)
    yt = data['youtube']
    n = max(0, min(platforms.POST_CAPS['youtube']['shorts_per_day'], int(body.get('shorts_per_day', yt['shorts_per_day']))))
    yt.update(shorts_per_day=n, short_times=slots.times_for(n, body.get('short_times') or yt['short_times']),
              comic_images=max(0, min(platforms.BUDGET_CAPS['comic_images'], int(body.get('comic_images', yt['comic_images'])))),
              comic_clips=max(0, min(20, int(body.get('comic_clips', yt['comic_clips'])))),
              approve='auto' if body.get('approve') == 'auto' else 'each')
    platforms.save(cfg, data, confirm_auto=body.get('approve') == 'auto' and body.get('confirm_auto') is True)
    return amounts_status(store, cfg)


# ---------------------------------------------------------------- first video (comic style)
def reviewed_first_binding(store: Store, key: str | None) -> dict[str, str] | None:
    """A watched comic pilot is tied to this reviewed export and destination, not just its job ID."""
    from sections.ui.releases import video_hash
    from studio.preflight import destination

    if not key:
        return None
    first = store.read_json(f'channels/{key}/first_video.json')
    if not isinstance(first, dict) or not isinstance(first.get('id'), str) or not isinstance(first.get('folder'), str):
        return None
    try:
        folder = Path(first['folder']).resolve(strict=True)
        video = (folder / 'video.mp4').resolve(strict=True)
        if (not folder.is_relative_to((store.root.parent / 'Daily').resolve()) or folder.name != first['id']
                or not video.is_relative_to(folder) or not video.is_file()):
            return None
        st = _read(folder / 'state.json') or {}
        report = _read(folder / 'creative_qc.json') or {}
        if not isinstance(st, dict) or not isinstance(report, dict):
            return None
        review = (st.get('stages') or {}).get('review') or {}
        if review.get('status') != 'done' or (report.get('score') or {}).get('decision') != 'PASS':
            return None
        digest, channel = video_hash(video), destination('youtube')
        if digest != report.get('video_sha256') or not channel:
            return None
    except (OSError, TypeError, ValueError, AttributeError):
        return None
    return {'job_id': first['id'], 'video_sha256': digest, 'channel': channel}


def watched_first_binding(store: Store, key: str | None) -> dict[str, str] | None:
    binding = reviewed_first_binding(store, key)
    if not binding:
        return None
    return binding if any(p.get('watched') is True and p.get('binding') == binding
                          for p in store.pilots(key or '')) else None


def first_video_status(store: Store, cfg) -> dict[str, Any]:
    """The first comic video: ordered here, made by the engine, watched and approved by the owner."""
    from . import service
    key = service.active(store)
    rec = store.read_json(f'channels/{key}/first_video.json') if key else None
    if not rec:
        return {'state': 'none'}
    folder = Path(rec['folder'])
    st = {}
    try:
        st = json.loads((folder / 'state.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    stages = st.get('stages') or {}
    order = [s['id'] for s in st.get('pipeline') or []]
    done = [i for i in order if (stages.get(i) or {}).get('status') in ('done', 'skipped')]
    cur = next((i for i in order if i not in done), None)
    failed = cur and (stages.get(cur) or {}).get('status') == 'failed'
    binding = reviewed_first_binding(store, key) if (stages.get('review') or {}).get('status') == 'done' else None
    ready = binding is not None
    watched = bool(binding and any(p.get('watched') is True and p.get('binding') == binding for p in store.pilots(key)))
    needs_fresh_review = (folder / 'video.mp4').is_file() and 'review' in done and not ready
    note = ''
    prog = folder / 'reports' / 'progress.json'
    if cur and prog.is_file():
        try:
            pj = json.loads(prog.read_text(encoding='utf-8'))
            note = pj.get('note', '') if pj.get('stage') == cur else ''
        except (OSError, ValueError):
            pass
    if cur and not note and (folder / 'reports' / f'{cur}.log').is_file():
        lines = [x for x in (folder / 'reports' / f'{cur}.log').read_text(errors='ignore').splitlines() if x.strip()]
        note = lines[-1][:160] if lines else ''
        m = __import__('re').search(r"'note': '([^']*)'", note)       # a finished step's result line: keep its note
        note = m.group(1) if m else ('' if note.startswith('{') else note)
    from sections.ui.reports import stage_name
    pilot = (_read(folder / 'reports' / 'comic_pilot.json') or {})
    pilot = pilot if isinstance(pilot, dict) else {}
    pilot_status = pilot.get('status')
    pilot_view = ({'status': pilot_status,
                   'reason': str(pilot.get('reason') or '')[:260],
                   'url': f"/pilot-opening/{rec['id']}" if pilot_status == 'pass' else ''}
                  if pilot_status in ('pass', 'hold') else None)
    stopping = bool(cur and (stages.get(cur) or {}).get('status') == 'running'
                    and ((_read(folder / 'reports' / f'{cur}.result.json') or {}).get('stopped')))
    return {'state': 'good' if watched else 'ready' if ready else 'failed' if (failed or needs_fresh_review) else 'making', 'id': rec['id'],
            'stage_name': stage_name(cur) if cur else '', 'note': note,
            'running': (stages.get(cur) or {}).get('status') == 'running' and not stopping if cur else False,
            'stopping': stopping,
            'timeline': [{'id': i, 'name': stage_name(i), 'status': (stages.get(i) or {}).get('status') or 'pending'}
                         for i in order],
            'title': st.get('title') or rec.get('topic'), 'stage': 'review' if needs_fresh_review else cur, 'done': len(done), 'total': len(order),
            # a running step's last error belongs to the attempt before; don't show it as if it were happening now
            'wait': '' if (stages.get(cur) or {}).get('status') == 'running'
                    else (stages.get(cur) or {}).get('wait_reason') or (stages.get(cur) or {}).get('error') or '',
            'video': f"/preview/{rec['id']}" if ready else '', 'video_sha256': binding['video_sha256'] if binding else '',
            'held': (_held(folder, cur) if failed else
                     {'redo': 'review', 'reasons': ['The exact current export has no passing review.'], 'score': None, 'redraw': []}
                     if needs_fresh_review else None),
            'budget': _picture_budget(cfg), 'opening_pilot': pilot_view, 'stale_review': needs_fresh_review}


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _picture_budget(cfg) -> int:
    try:
        from studio import platforms
        return int(platforms.load(cfg)['youtube'].get('comic_images') or 0)
    except Exception:                        # noqa: BLE001 - only shown to the owner
        return 0


def _held(folder: Path, stage: str) -> dict[str, Any]:
    """Why a failed step stopped, in the reviewer's words, and what "Fix and make it again" will redo."""
    out: dict[str, Any] = {'redo': 'render' if stage == 'review' else stage, 'score': None, 'reasons': [], 'redraw': []}
    try:                                     # pictures set aside for redrawing (art/redraw.json): start from the art
        keys = json.loads((folder / 'art' / 'redraw.json').read_text(encoding='utf-8')).get('keys') or []
    except (OSError, ValueError):
        keys = []
    out['redraw'] = [k for k in keys if not (folder / 'art' / 'inbox' / f'{k}.png').is_file()]
    if out['redraw'] and stage == 'review':
        out['redo'] = 'art'
    if stage == 'review':
        try:
            rv = json.loads((folder / 'review.json').read_text(encoding='utf-8'))
            last = rv[-1] if isinstance(rv, list) and rv else rv if isinstance(rv, dict) else {}
        except (OSError, ValueError):
            last = {}
        rank = {'high': 0, 'medium': 1, 'low': 2}
        defects = sorted(last.get('defects') or [], key=lambda d: rank.get(d.get('severity'), 3))
        out['score'] = last.get('total')
        out['reasons'] = [str(d.get('note', ''))[:300] for d in defects[:4] if d.get('note')]
    return out


def _first_folder(store: Store) -> Path:
    from . import service
    rec = store.read_json(f'channels/{service.active(store)}/first_video.json') if service.active(store) else None
    if not rec:
        raise ValueError('no first video yet')
    return Path(rec['folder'])


def first_video_stop(store: Store, cfg) -> dict[str, Any]:
    """The owner's Stop: the step working on the first video stops now and is not retried."""
    from studio import interventions, runner
    from studio.state import Video
    folder = _first_folder(store)
    try:
        done = runner.stop_running(Video(folder))
    except runner.RepairRefused as exc:
        raise ValueError(str(exc)) from exc
    interventions.record(folder, 'stop', ', '.join(done) + ' stopped from My channel', by='owner (My channel)')
    return first_video_status(store, cfg)


def first_video_remake(store: Store, cfg, pictures: int | None = None) -> dict[str, Any]:
    """The owner's "Make it again from the script": a new script and picture plan for the same subject, new pictures,
    voice, render and review. `pictures` (typed by the owner in the remake box) becomes the picture budget first.
    The old pictures are kept aside, not reused."""
    from studio import interventions, platforms, runner
    from studio.state import Video
    folder = _first_folder(store)
    if pictures is not None:
        cap = platforms.BUDGET_CAPS['comic_images']
        if not 8 <= int(pictures) <= cap:
            raise ValueError(f'pictures per video: 8 to {cap}')
        data = platforms.load(cfg)
        data['youtube']['comic_images'] = int(pictures)
        platforms.save(cfg, data)                # the approval mode is unchanged, so no posting confirmation is needed
    try:
        runner.rerun_from(Video(folder), 'script', owner_remake=True)
    except runner.RepairRefused as exc:
        raise ValueError(str(exc) + ' - press Stop first') from exc
    interventions.record(folder, 'rerun', f'script again from My channel (remake, {_picture_budget(cfg)} pictures)',
                         by='owner (My channel)')
    return first_video_status(store, cfg)


def first_video_redo(store: Store, cfg) -> dict[str, Any]:
    """The owner's "Fix and make it again": a held review renders again (with the latest fixes) and is reviewed
    again; any other stopped step is tried again. Same engine repairs as the Repair center."""
    st = first_video_status(store, cfg)
    if st.get('state') != 'failed' or not st.get('held'):
        raise ValueError('the first video has no stopped step to redo')
    from studio import interventions, runner
    from studio.state import Video
    from . import service
    folder = Path(store.read_json(f'channels/{service.active(store)}/first_video.json')['folder'])
    v = Video(folder)
    try:
        if st.get('stale_review'):
            runner.rerun_from(v, 'review')
        elif st['held']['redo'] == st['stage']:
            runner.reset_for_retry(v)
        else:
            runner.rerun_from(v, st['held']['redo'])
    except runner.RepairRefused as exc:
        raise ValueError(str(exc)) from exc
    interventions.record(folder, 'rerun', f"{st['held']['redo']} again from My channel", by='owner (My channel)')
    return first_video_status(store, cfg)


def order_first_video(store: Store, cfg, topic: str) -> dict[str, Any]:
    from sections.writing.run import comic_order
    from . import service
    key = service.active(store)
    if not key:
        raise ValueError('set up your channel first')
    ids = comic_order(cfg, topic, 1, True)
    import datetime as dt
    store.write_json(f'channels/{key}/first_video.json', {'id': ids[0], 'topic': topic,
                                                           'folder': str(cfg.daily / str(dt.date.today()) / ids[0])})
    return first_video_status(store, cfg)


def first_video_good(store: Store, cfg, expected_video_sha256: str = '') -> dict[str, Any]:
    """Record the owner's decision for exactly the reviewed export shown in the browser."""
    from . import service
    import datetime as dt
    key = service.active(store)
    binding = reviewed_first_binding(store, key)
    if not binding or binding['video_sha256'] != expected_video_sha256:
        raise ValueError('This video or its review changed. Reload and watch the current export before approving.')
    store.write_json(f"channels/{key}/pilots/{binding['job_id']}/pilot.json",
                     {'id': binding['job_id'], 'ok': True, 'kind': 'comic_story', 'watched': True,
                      'binding': binding, 'at': dt.datetime.now().isoformat(timespec='seconds')})
    return first_video_status(store, cfg)


# ---------------------------------------------------------------- the whole flow
def _cfg():
    from sections.ui import context
    return context.config()


def browser_check(store: Store) -> dict[str, Any]:
    import datetime as dt
    st = {**browser_status(), 'at': dt.datetime.now().isoformat(timespec='seconds')}
    store.write_json('browser_check.json', st)
    return st


def flow(store: Store, quick: dict[str, Any]) -> dict[str, Any]:
    """Get started's seven steps and which one is next (quick = quickstart.status: computer, channel id, test, live)."""
    cfg = _cfg()
    tools = tools_status()
    browser = store.read_json('browser_check.json') or {'ok': False, 'why': 'not checked yet'}
    style = style_status(store)
    amounts = amounts_status(store, cfg)
    first = first_video_status(store, cfg)
    comic = style['chosen'] == 'comic_story'
    scanned = quick['connect']['computer']['checked']
    connected = quick['connect']['channel']['ok'] and tools['done'] and bool(browser.get('ok'))
    tested = first['state'] == 'good' if comic else bool(quick['test'].get('state') == 'good' and quick['test'].get('watched'))
    steps = [('Scan this computer', scanned), ('Connect your tools', connected), ('Your channel', quick['channel']['chosen']),
             ('Choose the style', bool(style['chosen'])), ('How much and when', amounts['saved'] and bool(style['chosen'])),
             ('First video', tested), ('Go live', quick['live']['on'])]
    step = next((i + 1 for i, (_, ok) in enumerate(steps) if not ok), len(steps))
    return {'steps': [{'name': n, 'done': ok} for n, ok in steps], 'next': step, 'tools': tools, 'browser': browser,
            'style': style, 'amounts': amounts, 'first': first, 'comic': comic}


# ---------------------------------------------------------------- after Go live: the channel's home
def channel_home(store: Store) -> dict[str, Any]:
    """What the channel is doing now: engine, video being made, next start, waiting approvals, posted, held."""
    import datetime as dt
    import channel_rules
    from sections.ui import context, engine_center, releases
    cfg = _cfg()
    eng = engine_center.status()
    making, held, posted = [], [], []
    for f in sorted(Path(cfg.daily).glob('*/*/state.json'), reverse=True):
        try:
            st = json.loads(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        pub = f.parent / 'published.json'
        title = st.get('title') or f.parent.name
        if pub.is_file():
            p = json.loads(pub.read_text(encoding='utf-8'))
            posted.append({'id': f.parent.name, 'title': title, 'url': p.get('url', ''), 'at': p.get('at', ''),
                           'scheduled': p.get('publish_at', '') if p.get('scheduled') else ''})
            continue
        order = [x['id'] for x in st.get('pipeline') or []]
        stages = st.get('stages') or {}
        cur = next((i for i in order if (stages.get(i) or {}).get('status') not in ('done', 'skipped')), None)
        if cur is None:
            continue
        c = stages.get(cur) or {}
        row = {'id': f.parent.name, 'title': title, 'stage': cur, 'status': c.get('status'),
               'done': sum(1 for i in order if (stages.get(i) or {}).get('status') in ('done', 'skipped')),
               'total': len(order), 'why': c.get('wait_reason') or c.get('error') or ''}
        (held if c.get('status') == 'failed' else making).append(row)
    next_day = ''
    data = Path(context.data())
    for k in range(0, 8):
        day = dt.date.today() + dt.timedelta(days=k)
        plan = channel_rules.day_plan(day.strftime('%Y%m%d'), day, data=data)
        if plan.long_id:
            jobs = list((Path(cfg.daily) / str(day) / 'jobs').glob('L*.json'))
            if not jobs:
                next_day = 'tonight' if k == 0 else day.strftime('%A %d %b')
                break
    try:
        waiting = releases.queue('needs_approval')['counts'].get('needs_approval', 0)
    except Exception:                                     # noqa: BLE001
        waiting = 0
    return {'engine': {'state': eng.get('state'), 'paused': bool(eng.get('paused'))}, 'making': making[:5],
            'held': held[:5], 'posted': posted[:8], 'waiting_approval': waiting, 'next_video': next_day}
