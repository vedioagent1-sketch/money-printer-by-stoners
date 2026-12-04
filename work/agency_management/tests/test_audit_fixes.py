"""Audit fixes (5 Dec 2026): what the engine decides is logged and shown; ChatGPT's limit pauses only its own step;
a quality hold is never "fixed" by code; one failing picture is not asked for forever; still-wrong pictures show."""
import json
from types import SimpleNamespace

from tests.conftest import add_job, drive, fake, state
from studio import selffix, stages_comic as comic
from studio.state import Video, write_json
from sections.ui import floor_insights


def test_the_engine_logs_its_decisions_per_video(studio):
    cfg, r = studio()
    r.log = r._engine_log
    v = add_job(cfg, 'S20991231_1')
    fake(v, render={'mode': 'fail_times', 'times': 1, 'error': 'ffmpeg exploded'})
    assert drive(r, lambda: state(v)['status'] == 'done')
    rows = [json.loads(x) for x in (cfg.studio_dir / 'engine_events.jsonl').read_text().splitlines()]
    assert any(x['video'] == 'S20991231_1' and 'ffmpeg exploded' in x['text'] for x in rows)


def test_a_chatgpt_limit_does_not_pause_claude_or_codex_work(studio):
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    r.tick() if hasattr(r, 'tick') else None
    v_obj = Video(v)
    stage = next(s for s in v_obj.load()['pipeline'] if s['id'] == 'upload')
    r._handle(v_obj, stage, {'limit': '2099-01-01T10:00', 'host': 'chatgpt', 'error': 'ChatGPT picture limit reached'})
    assert not (cfg.studio_dir / 'limits.json').exists()
    assert state(v)['stages']['upload']['status'] == 'waiting'
    r._handle(v_obj, stage, {'limit': '2099-01-01T10:00', 'host': 'claude', 'error': 'usage limit'})
    assert (cfg.studio_dir / 'limits.json').exists()


def test_a_creative_review_or_allowance_hold_never_starts_the_self_fixer(tmp_path, monkeypatch):
    monkeypatch.setattr(selffix, '_agent_cmd', lambda: ('claude', ['claude']))
    cfg = SimpleNamespace(studio_dir=tmp_path)
    video = SimpleNamespace(dir=tmp_path / 'v', id='L1')
    assert selffix.start(cfg, video, {'id': 'review'}, 'HELD: creative review HOLD (73.0/100)') is False
    assert selffix.start(cfg, video, {'id': 'art'}, 'HELD: 3 picture(s) ... the picture allowance is used up (290)') is False
    assert not selffix.editable('agency_management/sections/review/creative_v2.py')
    assert not selffix.editable('agency_management/sections/setup/profile.py')


def test_one_picture_chatgpt_keeps_failing_is_not_asked_for_forever(tmp_path):
    raw = tmp_path / 'art/raw'
    raw.mkdir(parents=True)
    for i in range(comic.FAILED_PER_PICTURE):
        write_json(raw / f'20261205-01000{i}-A9.json', {'failed': True})
    write_json(raw / '20261205-010009-A10.json', {'failed': True})
    assert comic._failures(tmp_path, 'A9') == comic.FAILED_PER_PICTURE
    assert comic._failures(tmp_path, 'A10') == 1


def test_dashboard_shows_waits_limits_failures_engine_events_and_still_wrong_pictures(tmp_path):
    folder = tmp_path / 'Daily/2026-12-05/L20261205_1'
    (folder / 'art/raw').mkdir(parents=True)
    studio_dir = tmp_path / '_studio'
    studio_dir.mkdir()
    write_json(folder / 'art/raw/20261205-010000-A1.json', {'key': 'A1', 'sent': True, 'limit': True,
                                                           'limit_until': '2026-12-05T02:59'})
    write_json(folder / 'art/raw/20261205-010100-A2.json', {'key': 'A2', 'sent': True, 'failed': True})
    write_json(folder / 'art/picture_check.json', {'checked': {'A3': 'x'}, 'unfixed': ['A3'],
                                                   'last': {'A3': {'ok': False, 'problem': 'text', 'fix': 'blank'}}})
    write_json(folder / 'art/sharpened.json', {'A1': {'ok': True}, 'A2': {'ok': False, 'prompt': 'p'}})
    (studio_dir / 'engine_events.jsonl').write_text(json.dumps(
        {'at': '2026-12-05T01:02:00', 'video': 'L20261205_1', 'text': '~ L20261205_1 art waits: no internet connection'})
        + '\n')
    st = {'stages': {'art': {'status': 'waiting', 'wait_reason': 'no internet connection', 'retry_at': '2026-12-05T01:03:00'}}}
    a = floor_insights.activity(folder, studio_dir, st)
    texts = ' | '.join(e['text'] for e in a['events'])
    assert 'daily picture limit on A1 - drawing waits until 02:59 (not charged)' in texts
    assert 'ChatGPT failed to draw A2' in texts and 'Engine:' in texts
    assert any(e['kind'] == 'wait' for e in a['events'])
    assert a['waiting'] == {'stage': 'art', 'reason': 'no internet connection', 'until': '2026-12-05T01:03'}
    pc = floor_insights.picture_check(folder)
    assert pc['unfixed'] == ['A3'] and pc['briefs'] == {'checked': 2, 'rewritten': 1}
    assert floor_insights.allowance(folder)['used'] == 0
