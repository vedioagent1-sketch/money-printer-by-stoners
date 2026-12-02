"""The real stage steps and helpers (no browser, phone or AI is touched: those parts are faked or short-circuited)."""
import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

from tests.conftest import add_job
from studio import legacy, limits, migrate, stages, workers
from studio.resources import Wait, is_wait
from studio.state import Video, create, read_json, write_json

NOW = dt.datetime(2026, 11, 19, 20, 47)
from studio.config import HERE as _H
REAL = str(_H / 'pipeline.json')


# ---------------- usage limits ----------------
@pytest.mark.parametrize('text,want', [
    ("ERROR: You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
     "https://chatgpt.com/settings/usage to purchase more credits or try again at Nov 20th, 2026 4:25 AM.", dt.datetime(2026, 11, 20, 4, 25)),
    ('Rate limit: try again in 2h 13m', NOW + dt.timedelta(hours=2, minutes=14)),
    ('usage limit, try again in 45 minutes', NOW + dt.timedelta(minutes=46)),
    ('Claude AI usage limit reached|1763600000', dt.datetime.fromtimestamp(1763600000)),
    ("You've hit your limit · resets 4am (Europe/London)", dt.datetime(2026, 11, 20, 4, 0)),
    ('5-hour limit reached ∙ resets 11pm', dt.datetime(2026, 11, 19, 23, 0)),
    ('weekly limit reached · resets Nov 24, 9am', dt.datetime(2026, 11, 24, 9, 0)),
    ('usage limit reached, resets at 14:30', dt.datetime(2026, 11, 20, 14, 30)),
])
def test_parse_reset(text, want):
    assert limits.is_limit(text)
    assert limits.parse_reset(text, NOW) == want


def test_claude_window_limit_is_classified_as_wait():
    message = "You've hit your 5-hour limit · resets 11:30am (Asia/Karachi)"
    now = dt.datetime(2026, 11, 27, 7, 45)
    with pytest.raises(limits.LimitError) as exc:
        limits.raise_if_limit('claude', message, now)
    assert workers.classify(exc.value) == {
        'host': 'claude', 'limit': '2026-11-27T11:30',
        'error': 'claude usage limit (resets 2026-11-27 11:30)',
    }


def test_not_a_limit():
    assert not limits.is_limit('codex failed: JSON parse error at line 3')
    assert limits.parse_reset('no time here', NOW) is None


def test_limit_without_time_waits_the_fallback():
    with pytest.raises(limits.LimitError) as e:
        limits.raise_if_limit('codex', 'usage limit reached', NOW, fallback_minutes=60)
    assert e.value.retry_at == NOW + dt.timedelta(minutes=60)


def test_wait_texts_from_the_old_scripts():
    assert is_wait("RuntimeError: phone not connected (adb)")
    assert is_wait("urlopen error [WinError 10061] No connection could be made because the target machine actively refused it")
    assert not is_wait('run exceeded 30000ms')             # a real failed try, not a missing resource
    assert not is_wait('target_scope_unsupported: Browser.getTabGroups')


# ---------------- legacy wiring ----------------
def test_bind_points_old_modules_at_the_studio_root(studio):
    """A shadow run must never write into the live folders or the live Factory_Log.jsonl."""
    cfg, r = studio()
    td, dw = legacy.tiktok_de(), legacy.daily_writer()
    assert Path(dw.LOG) == Path(cfg.legacy_log) and Path(dw.DAILY) == cfg.daily
    assert Path(td.JOBS) == Path(cfg.tiktok_root) / 'jobs' and Path(td.POSTED) == Path(cfg.tiktok_root) / 'posted.json'
    assert Path(dw.LOG) == Path(cfg.legacy_log) and Path(dw.RESERVE) == Path(cfg.reserve_root)
    td.log(event='test')                                   # TikTok logging uses the explicit path
    assert 'test' in Path(cfg.legacy_log).read_text()


def test_usage_shim_records_ai_calls_only(studio):
    cfg, r = studio()

    class Real:
        @staticmethod
        def run(cmd, *a, **kw):
            return subprocess.CompletedProcess(cmd, 1, stdout='', stderr="You've hit your usage limit")
    shim = legacy._UsageShim(Real)
    legacy.CONTEXT.update(video='S1_DE', stage='translate')
    shim.run([r'C:\x\claude.exe', '-p', '--model', 'claude-sonnet-5-5', '--effort', 'low'])
    shim.run(['codex', 'exec', '-c', 'model_reasoning_effort="high"', '-'])
    shim.run(['/home/user/.local/bin/codex', 'exec'])
    shim.run(['adb', 'devices'])
    rows = [json.loads(l) for l in (cfg.studio_dir / 'usage.jsonl').read_text().splitlines()]
    assert [(x['host'], x['model'], x['effort'], x['limit']) for x in rows] == [
        ('claude', 'claude-sonnet-5-5', 'low', True), ('codex', None, 'high', True), ('codex', None, None, True)]
    assert rows[0]['video'] == 'S1_DE' and r.usage_today() == {'claude claude-sonnet-5-5': 1, 'codex': 2}


# ---------------- steps ----------------
def _video(cfg, r, jid='S20261120_1', kind='youtube', **job):
    folder = add_job(cfg, jid, **job)
    r.discover()
    return Video(folder)


def _run(cfg, v, sid, last_error=None):
    stage = next(s for s in v.load()['pipeline'] if s['id'] == sid)
    return workers.run_step(cfg, v, stage, last_error)


def _real(studio):
    from studio.config import HERE
    return studio(pipeline=str(HERE / 'pipeline.json'))


def test_upload_never_uploads_twice(studio):
    cfg, r = _real(studio)
    v = _video(cfg, r)
    (v.dir / 'published.json').write_text('{}')
    res = _run(cfg, v, 'upload')
    assert res['ok'] and 'not uploaded again' in res['note']


def test_create_only_special_short_is_skipped(studio):
    cfg, r = _real(studio)
    folder = add_job(cfg, 'S20261120_6', root=cfg.extra, post=False, publish_at='')
    r.discover()
    res = _run(cfg, Video(folder), 'upload')
    assert 'skip' in res and 'create only' in res['skip']


def test_publish_time_uses_the_old_slots(studio):
    # default posting setting = the old schedule (09/12/15/18/21); the third Short of a day lands at 15:00 because the
    # first two already hold 09:00 and 12:00 (studio/slots.py - the next free time, not a fixed slot per number)
    cfg, r = _real(studio)
    v = _video(cfg, r, 'S20991231_3')
    for k, slot in ((1, '2099-12-31 09:00'), (2, '2099-12-31 12:00')):
        d = v.dir.parent / f'S20991231_{k}'
        d.mkdir(exist_ok=True)
        (d / 'release.json').write_text(json.dumps({'state': 'scheduled', 'slot': slot}))
    ctx = stages.Ctx(cfg, v, {'id': 'upload'})
    assert stages.publish_time(ctx, now=dt.datetime(2099, 12, 31, 9)) == '2099-12-31 15:00'
    assert stages.publish_time(ctx, now=dt.datetime(2099, 12, 31, 14, 45)) == ''     # < 20 min away: publish now


def test_long_without_narration_waits(studio):
    """ElevenLabs paused/signed out: the long video waits for its narration instead of failing."""
    cfg, r = _real(studio)
    v = _video(cfg, r, 'L20261120', fmt='long', voice='elevenlabs')
    res = _run(cfg, v, 'voice')
    assert 'wait' in res and 'narration' in res['wait']


def test_render_check_reports_qc_reasons(studio):
    cfg, r = _real(studio)
    v = _video(cfg, r)
    write_json(v.dir / 'qc.json', {'pass': False, 'fail_reasons': ['black bars 13%'], 'integrated_lufs': -14.2})
    write_json(v.dir / 'upload.json', {'ready': False})
    ok, err = stages.check_render(stages.Ctx(cfg, v, {'id': 'render'}))
    assert not ok and 'black bars 13%' in err


def _upload(v, **kw):
    f = v.dir / 'video.mp4'
    f.write_bytes(b'0' * 200_000)
    up = {'title': 'The coin decides everything #Shorts', 'description': 'Why the coin toss in that film was never random.\n#film',
          'tags': ['film'], 'format': 'short', 'file': str(f), 'ai_disclosure': True, 'ready': True, **kw}
    write_json(v.dir / 'upload.json', up)


def test_package_hard_rules(studio):
    cfg, r = _real(studio)
    v = _video(cfg, r)
    _upload(v)
    assert _run(cfg, v, 'package')['ok']
    _upload(v, ai_disclosure=False, title='x' * 101)
    err = _run(cfg, v, 'package')['error']
    assert 'AI disclosure' in err and 'title length 101' in err


def test_package_notes_stock_phrases_without_blocking(studio):
    cfg, r = _real(studio)
    v = _video(cfg, r)
    _upload(v, description='Was it planned? Yes or no. One word.')
    assert _run(cfg, v, 'package')['ok']
    assert 'yes or no' in (v.dir / 'reports' / 'package.notes.md').read_text()


def test_tiktok_bare_caption_is_refused(studio):
    """18 Nov: German posts went out with only a title, no hashtags."""
    cfg, r = studio(switches={'tiktok': True}, pipeline=REAL)
    add_job(cfg, 'S20261120_1')
    v = Video(Path(cfg.tiktok_root) / 'S20261120_1_DE')
    r.discover()
    f = v.dir / 'video.mp4'; f.write_bytes(b'0' * 200_000)
    write_json(v.dir / 'upload.json', {'title': 'Nur ein Titel', 'file': str(f), 'ready': True})
    assert 'no hashtags' in _run(cfg, v, 'package')['error']
    write_json(v.dir / 'upload.json', {'title': 't', 'caption': 'Fight Club Ende erklaert #filmtok #fightclub #a #b #c',
                                       'file': str(f), 'ready': True})
    assert _run(cfg, v, 'package')['ok']


def test_translate_usage_limit_becomes_a_wait(studio, monkeypatch):
    """19 Nov 20:52: the German translation hit the Codex limit and was logged as a failure."""
    cfg, r = studio(switches={'tiktok': True}, pipeline=REAL)
    add_job(cfg, 'S20261120_2')
    r.discover()
    v = Video(Path(cfg.tiktok_root) / 'S20261120_2_DE')
    td = legacy.tiktok_de()

    def boom(src):
        raise RuntimeError("translation failed: ERROR: You've hit your usage limit. try again at Nov 20th, 2026 4:25 AM.")
    monkeypatch.setattr(td, 'translate', boom)
    res = _run(cfg, v, 'translate')
    assert res.get('limit', '').startswith('2026-11-20T04:25')


def test_translate_retry_gets_the_error_and_writes_the_job(studio, monkeypatch):
    cfg, r = studio(switches={'tiktok': True}, pipeline=REAL)
    add_job(cfg, 'S20261120_3', tags=['x'])
    r.discover()
    v = Video(Path(cfg.tiktok_root) / 'S20261120_3_DE')
    td = legacy.tiktok_de()
    seen = {}

    def fake_translate(src, *, prior_error=''):
        seen['prior_error'] = prior_error
        return {'title': 'Titel', 'script': ' '.join(['wort'] * 95), 'caption': 'Film erklaert', 'cards': [],
                'tags': ['filmtok', 'größe', 'a', 'b', 'c']}
    monkeypatch.setattr(td, 'translate', fake_translate)
    res = _run(cfg, v, 'translate', last_error='German script has 40 words')
    assert res['ok'], res
    assert seen['prior_error'] == 'German script has 40 words' and 'REJECTED' not in td.PROMPT     # prompt restored
    job = json.loads((Path(cfg.tiktok_root) / 'jobs' / 'S20261120_3_DE.json').read_text(encoding='utf-8'))
    assert 'groesse' in job['tags'] and v.load()['job'].endswith('S20261120_3_DE.json')


def test_tiktok_never_posted_twice(studio):
    cfg, r = studio(switches={'tiktok': True}, pipeline=REAL)
    add_job(cfg, 'S20261120_4')
    r.discover()
    v = Video(Path(cfg.tiktok_root) / 'S20261120_4_DE')
    write_json(Path(cfg.tiktok_root) / 'posted.json', [{'id': 'S20261120_4_DE', 'at': '2026-11-20T01:00:00'}])
    assert 'not posted again' in _run(cfg, v, 'schedule')['note']


# ---------------- writer rules (reused from daily_writer) ----------------
def _jobs(**over):
    base = [{'id': f'S1_{i}', 'format': 'short', 'hook_type': f'h{i}', 'ending_type': f'e{i}',
             'script': f'Opening number {i} is unique here. Then more words follow. A different close {i}.',
             'description': f'Line {i} about topic {i}.'} for i in range(1, 6)]
    for k, v in over.items():
        base[0][k] = v
    return base


def test_sameness_check_catches_a_template_day(studio):
    studio()
    dw = legacy.daily_writer()
    assert dw.sameness(_jobs()) == []
    probs = dw.sameness(_jobs(hook_type='h2', description='Was it real? One word.'))
    assert any('hook_type repeated' in p for p in probs) and any('one word' in p for p in probs)


def test_special_order_limit(studio):
    cfg, r = studio()
    d = cfg.extra / str(dt.date.today()) / 'jobs'
    d.mkdir(parents=True)
    for i in (6, 7):
        (d / f'S_{i}.json').write_text(json.dumps({'id': f'S_{i}', 'post': True}))
    (d / 'S_8.json').write_text(json.dumps({'id': 'S_8', 'post': False}))       # create-only does not count
    with pytest.raises(ValueError, match='at most 3'):
        stages.order(cfg, 'topic', 2)


def test_extra_schedule_keeps_away_from_daily_slots():
    times = stages.extra_schedule(3, True, now=dt.datetime(2099, 1, 1, 8, 0))
    assert times[0] == ''
    for t in times[1:]:
        at = dt.datetime.strptime(t, '%Y-%m-%d %H:%M')
        assert all(abs((at - at.replace(hour=h, minute=0)).total_seconds()) >= 45 * 60 for h in (9, 12, 15, 18, 19, 21))
    assert stages.extra_schedule(2, False) == ['', '']


# ---------------- migration of old state ----------------
def test_migrate_infers_old_state(tmp_path):
    pipe = [{'id': s} for s in ('voice', 'render', 'package', 'upload')]
    a = tmp_path / 'A'; a.mkdir()
    (a / 'upload.json').write_text('{"ready": true}'); (a / 'published.json').write_text('{}')
    assert {v['status'] for v in migrate.infer(a, 'youtube', pipe).values()} == {'done'}
    b = tmp_path / 'B'; b.mkdir(); (b / 'FAILED').write_text('killed after 60 min (hung)\n'); (b / 'narration.wav').write_text('x')
    st = migrate.infer(b, 'youtube', pipe)
    assert st['voice']['status'] == 'done' and st['render']['status'] == 'failed' and 'hung' in st['render']['error']
    c = tmp_path / 'C'; c.mkdir(); (c / 'upload.json').write_text('{"ready": true}')
    st = migrate.infer(c, 'youtube', pipe)
    assert st['render']['status'] == 'done' and st['upload']['status'] == 'pending'


def test_rendered_by_old_factory_is_only_posted_never_redone(tmp_path):
    """Go-live 20 Nov: a video the old factory rendered must not be fact-checked, re-planned or re-rendered."""
    pipe = [{'id': s} for s in ('factcheck', 'plan', 'voice', 'visuals', 'render', 'review', 'variety', 'package', 'upload')]
    a = tmp_path / 'A'; a.mkdir(); (a / 'upload.json').write_text('{"ready": true}')
    st = migrate.infer(a, 'youtube', pipe)
    assert st['upload']['status'] == 'pending'
    assert all(st[k]['status'] == 'done' for k in st if k != 'upload')


def test_long_video_can_use_its_own_pipeline(studio):
    cfg, r = _real(studio)
    r.cfg['pipelines'] = {'youtube': 'youtube_pro', 'youtube_long': 'youtube'}
    s = add_job(cfg, 'S20991231_1'); lg = add_job(cfg, 'L20991231', fmt='long')
    r.discover()
    assert [x['id'] for x in Video(s).load()['pipeline']][0] == 'factcheck'
    assert [x['id'] for x in Video(lg).load()['pipeline']][0] == 'voice'


def test_atomic_state_write(tmp_path):
    p = tmp_path / 'state.json'
    write_json(p, {'a': 1})
    write_json(p, {'a': 2})
    assert read_json(p) == {'a': 2} and not list(tmp_path.glob('*.tmp-*'))
