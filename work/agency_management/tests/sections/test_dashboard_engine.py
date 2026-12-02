"""Engine control, effective configuration and history (Phase 6)."""
import json
import os
from pathlib import Path

import pytest

from sections.ui import audit, context, engine_center as ec
from sections.ui.http import HttpError
from studio import release, runner
from tests.conftest import add_job, drive, state


@pytest.fixture
def ws(studio, monkeypatch):
    cfg, r = studio()
    monkeypatch.setattr(context, '_override', context.Workspace(Path(cfg.path), 'test', Path(cfg.root),
                                                                Path(cfg.tiktok_root), False, cfg))
    cfg.studio_dir.mkdir(parents=True, exist_ok=True)
    return cfg, r


def test_engine_state_running_stopped_and_crashed(ws):
    cfg, _ = ws
    assert ec.status()['state'] == 'stopped'
    (cfg.studio_dir / 'runner.lock').write_text(str(os.getpid()))
    s = ec.status()
    assert s['state'] == 'running' and s['pid'] == os.getpid()
    (cfg.studio_dir / 'runner.lock').write_text('999999')                   # a process that is gone
    s = ec.status()
    assert s['state'] == 'crashed' and s['pid'] is None and 'stopped without cleaning up' in s['note']


def test_pause_stops_new_work_and_resume_continues(ws):
    cfg, r = ws
    v = add_job(cfg, 'S20991231_1')
    ec.control({'action': 'pause', 'reason': 'checking the channel'})
    assert ec.status()['paused']['reason'] == 'checking the channel'
    r.tick()
    st = state(v)
    assert st['stages']['voice']['status'] == 'waiting' and st['stages']['voice']['wait_reason'] == runner.PAUSED_REASON
    assert st['stages']['render'].get('status', 'pending') == 'pending'
    ec.control({'action': 'resume'})
    assert ec.status()['paused'] is None
    assert drive(r, lambda: state(v)['status'] == 'done')
    assert [e['action'] for e in audit.read()][:2] == ['engine.resume', 'engine.pause']


def test_running_work_finishes_during_a_pause(ws):
    cfg, r = ws
    v = add_job(cfg, 'S20991231_1')
    assert drive(r, lambda: state(v)['stages']['voice']['status'] == 'running', timeout=20)
    ec.control({'action': 'pause'})
    assert drive(r, lambda: state(v)['stages']['voice']['status'] == 'done', timeout=30)   # the started stage ends
    r.tick()
    assert state(v)['stages']['render']['status'] == 'waiting'                              # nothing new starts


def test_start_runs_one_fixed_command_and_never_a_second_engine(ws, monkeypatch):
    cfg, _ = ws
    started = []
    monkeypatch.setattr(ec.subprocess, 'Popen', lambda args, **kw: started.append((args, kw['env']['STUDIO_CONFIG'])))
    ec.control({'action': 'start'})
    assert started == [([ec.sys.executable, '-m', 'studio', 'run', '--config', str(cfg.path)], str(cfg.path))]
    (cfg.studio_dir / 'runner.lock').write_text(str(os.getpid()))
    with pytest.raises(HttpError) as twice:
        ec.control({'action': 'start'})
    assert twice.value.status == 409 and len(started) == 1
    with pytest.raises(HttpError) as bad:
        ec.control({'action': 'kill'})
    assert bad.value.status == 422


def test_the_engine_loop_writes_a_heartbeat(ws):
    cfg, r = ws
    r.loop(once=True)
    assert (cfg.studio_dir / runner.HEARTBEAT_FILE).read_text().startswith('20')
    assert ec.status()['last_tick'] and not (cfg.studio_dir / 'runner.lock').exists()


def test_configuration_view_hides_secrets(ws, monkeypatch, tmp_path):
    monkeypatch.setattr('sections.common.settings', lambda path=None: {'ffmpeg': '/usr/bin/ffmpeg', 'pexels_key': 'SECRETVALUE1234567',
                                                                      'nested': {'api_token': 'tok-123'}})
    view = ec.config_view()
    text = json.dumps(view)
    assert 'SECRETVALUE1234567' not in text and 'tok-123' not in text
    assert view['settings']['pexels_key'] == 'set' and view['settings']['nested']['api_token'] == 'set'
    assert view['settings']['ffmpeg'] == '/usr/bin/ffmpeg'
    assert view['accounts']['youtube_channel'] == 'UCTT…TTTT' and view['accounts']['tiktok_handle'] == '@test_account'
    assert view['platforms']['youtube']['approve'] == 'each' and 'switches' in view['studio']


def test_history_merges_journal_and_release_records_and_says_what_is_missing(ws):
    cfg, _ = ws
    folder = cfg.daily / '2099-12-31' / 'S20991231_2'
    folder.mkdir(parents=True)
    (folder / 'state.json').write_text('{"stages": {}}')
    (folder / 'video.mp4').write_bytes(b'x')
    release.intend(folder, folder / 'video.mp4', 'now', 't')
    release.unknown(folder, 'timeout')
    audit.record('publishing.stop', reason='password=hunter2 audit')
    h = ec.history()
    actions = [e['action'] for e in h['events']]
    assert 'publishing.stop' in actions and 'release.record.unknown' in actions and 'release.record.intended' in actions
    assert 'hunter2' not in json.dumps(h) and 'Earlier decisions exist only' in h['coverage']
    assert [e['action'] for e in ec.history('publishing.stop')['events']] == ['publishing.stop']
