"""The runner end to end with fake workers: every break from 16-20 Nov that the old loop patched by hand."""
import datetime as dt
import json
import time

from tests.conftest import add_job, drive, fake, fake_pipes, state
from studio import pipeline as pl
from studio import resources, workers
from studio.state import Video


def test_happy_path_one_video(studio):
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    assert drive(r, lambda: state(v)['status'] == 'done')
    st = state(v)
    assert [st['stages'][s]['status'] for s in ('voice', 'render', 'upload')] == ['done'] * 3
    assert (v / 'reports' / 'render.md').exists()
    assert 'Finished (1)' in (cfg.root / 'STATUS.md').read_text(encoding='utf-8')


def test_retry_passes_last_error_back(studio):
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    fake(v, render={'mode': 'fail_times', 'times': 1, 'error': 'ffmpeg exploded'})
    assert drive(r, lambda: state(v)['status'] == 'done')
    assert state(v)['stages']['render']['attempts'] == 1          # one failed try recorded
    assert 'ffmpeg exploded' in (v / 'last_error_render.txt').read_text()


def test_fails_after_last_try_and_board_says_so(studio):
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    fake(v, upload={'mode': 'fail', 'error': 'run exceeded 30000ms'})      # 18-19 Nov upload timeouts
    assert drive(r, lambda: state(v)['status'] == 'failed')
    up = state(v)['stages']['upload']
    assert up['attempts'] == 3 and up['status'] == 'failed' and len(up['history']) == 3
    board = (cfg.root / 'STATUS.md').read_text(encoding='utf-8')
    assert 'Failed - needs a look (1)' in board and 'studio retry S20991231_1' in board
    assert 'run exceeded 30000ms' in (v / 'reports' / 'upload.md').read_text(encoding='utf-8')


def test_retry_command_gives_fresh_tries(studio):
    from studio.runner import retry
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    fake(v, upload={'mode': 'fail'})
    assert drive(r, lambda: state(v)['status'] == 'failed')
    fake(v, upload={'mode': 'ok'})
    retry(cfg, 'S20991231_1')
    assert drive(r, lambda: state(v)['status'] == 'done')


def test_phone_unplugged_waits_and_never_uses_a_try(studio):
    """19-20 Nov: 'phone not connected' used up all tries of 5 German posts; nothing resumed when it came back."""
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    fake(v, upload={'mode': 'error_text_until_file', 'file': 'plugged',
                    'text': "tiktok_schedule.py line 214 RuntimeError: phone not connected (adb)"})
    ran = lambda: int((v / 'count_upload.txt').read_text()) if (v / 'count_upload.txt').exists() else 0
    assert drive(r, lambda: ran() >= 3 and state(v)['stages']['upload']['status'] == 'waiting')   # re-checked, still unplugged
    st = state(v)['stages']['upload']
    assert st['attempts'] == 0 and 'phone not connected' in st['wait_reason']
    (v / 'plugged').write_text('1')
    assert drive(r, lambda: state(v)['status'] == 'done')
    assert state(v)['stages']['upload']['attempts'] == 0


def test_missing_resource_never_starts_the_stage(studio):
    phone = {'ok': False}
    cfg, r = studio(checks={'browser': lambda: None if phone['ok'] else 'browser (BrowserOS neo) is not running'})
    v = add_job(cfg, 'S20991231_1')
    drive(r, lambda: state(v)['stages']['upload']['status'] == 'waiting', timeout=20)
    time.sleep(1)
    r.tick()
    assert not (v / 'count_upload.txt').exists()     # never even tried
    phone['ok'] = True
    assert drive(r, lambda: state(v)['status'] == 'done')


def test_usage_limit_waits_until_reset_and_blocks_other_ai_stages(studio):
    """17-20 Nov: Codex 'try again at Nov 20th, 2026 4:25 AM' - wait for the reset, don't burn tries."""
    cfg, r = studio(switches={'tiktok': True})
    add_job(cfg, 'S20991231_1')
    add_job(cfg, 'S20991231_2')
    t1, t2 = cfg.root / 'TikTok' / 'S20991231_1_DE', cfg.root / 'TikTok' / 'S20991231_2_DE'
    msg = "ERROR: You've hit your usage limit. try again at Dec 31st, 2099 4:25 AM."
    fake(t1, translate={'mode': 'limit', 'text': msg})
    fake(t2, translate={'mode': 'ok'})
    assert drive(r, lambda: state(t1)['stages']['translate']['status'] == 'waiting' and 'usage limit' in (state(t1)['stages']['translate'].get('wait_reason') or ''))
    s1 = state(t1)['stages']['translate']
    assert s1['attempts'] == 0 and s1['retry_at'].startswith('2099-12-31T04:25')
    drive(r, lambda: False, timeout=3)
    s2 = state(t2)['stages']['translate']
    assert s2['status'] == 'waiting' and 'usage limit' in s2['wait_reason'] and not (t2 / 'count_translate.txt').exists()
    lim = json.loads((cfg.studio_dir / 'limits.json').read_text())
    assert lim['until'].startswith('2099-12-31T04:25')


def test_hung_worker_is_killed_with_its_children(studio):
    cfg, r = studio(pipes=fake_pipes(youtube=[{'id': 'render', 'step': 'tests.fakes:step', 'needs': ['cpu'], 'retries': 0,
                                               'timeout_min': 0.05}]))
    v = add_job(cfg, 'S20991231_1')
    fake(v, render={'mode': 'spawn_child'})
    assert drive(r, lambda: state(v)['status'] == 'failed', timeout=40)
    assert 'hung' in state(v)['stages']['render']['error']
    time.sleep(1)
    assert not resources.pid_alive((v / 'me.pid').read_text())
    assert not resources.pid_alive((v / 'child.pid').read_text()), 'kill_tree must take the child (ffmpeg) too'


def test_pc_sleep_is_not_counted_as_work(studio):
    """19 Nov: standby froze a render; on wake it was 'killed after 60 min (hung)'. Sleep time must not count."""
    clock = {'t': 1000.0}
    cfg, r = studio(pipes=fake_pipes(youtube=[{'id': 'render', 'step': 'tests.fakes:step', 'needs': ['cpu'], 'retries': 0,
                                               'timeout_min': 1}]))
    r.clock = lambda: clock['t']
    v = add_job(cfg, 'S20991231_1')
    fake(v, render={'mode': 'sleep', 'seconds': 8})
    r.tick()                               # starts the worker
    clock['t'] += 2 * 3600                 # the PC "slept" two hours between ticks
    r.tick()
    st = state(v)['stages']['render']
    assert st['status'] == 'running' and st['active_s'] <= 3 * cfg.tick_seconds
    clock['t'] += 1
    assert drive(r, lambda: state(v)['status'] == 'done', timeout=30)


def test_restart_resumes_running_worker_without_starting_it_twice(studio):
    """render.lock / .writer_lock: a restarted loop must never start the same work again (no double uploads)."""
    from studio.runner import Runner
    cfg, r = studio(pipes=fake_pipes(youtube=[{'id': 'upload', 'step': 'tests.fakes:step', 'needs': ['browser'],
                                               'outputs': ['published.json'], 'retries': 2, 'timeout_min': 1}]))
    v = add_job(cfg, 'S20991231_1')
    fake(v, upload={'mode': 'sleep', 'seconds': 3})
    r.tick()
    assert state(v)['stages']['upload']['status'] == 'running'
    workers.PROCS.clear()                  # "restart": the new runner only knows the pid from state.json
    r2 = Runner(cfg, checks=r.checks, log=lambda *a: None)
    for _ in range(4):
        r2.tick(); time.sleep(.3)
    assert drive(r2, lambda: state(v)['status'] == 'done', timeout=20)
    assert (v / 'count_upload.txt').read_text() == '1', 'upload must run exactly once'


def test_worker_crash_without_result_is_a_failed_try(studio):
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    r.tick()
    pid = state(v)['stages']['voice']['pid']
    workers.kill(pid)
    assert drive(r, lambda: state(v)['stages']['voice'].get('attempts', 0) >= 1 or state(v)['stages']['voice']['status'] == 'done')


def test_outputs_and_check_must_pass(studio):
    cfg, r = studio(pipes=fake_pipes(youtube=[
        {'id': 'render', 'step': 'tests.fakes:step', 'check': 'tests.fakes:check_flag', 'outputs': ['video.mp4'], 'retries': 1, 'timeout_min': 1}]))
    v = add_job(cfg, 'S20991231_1')
    assert drive(r, lambda: state(v)['status'] == 'failed')
    assert 'QC failed' in state(v)['stages']['render']['error']
    assert 'QC failed' in (v / 'last_error_render.txt').read_text()   # the retry was told why


def test_switched_off_stage_is_skipped_never_run(studio):
    """Shadow run: uploads switched off -> never touches YouTube."""
    cfg, r = studio(switches={'publish': False})
    v = add_job(cfg, 'S20991231_1')
    assert drive(r, lambda: state(v)['status'] == 'done')
    assert state(v)['stages']['upload']['status'] == 'skipped'
    assert not (v / 'count_upload.txt').exists()


def test_one_render_at_a_time(studio):
    cfg, r = studio()
    a, b = add_job(cfg, 'S20991231_1'), add_job(cfg, 'S20991231_2')
    fake(a, voice={'mode': 'sleep', 'seconds': 2})
    r.tick()
    assert state(a)['stages']['voice']['status'] == 'running'
    assert state(b)['stages']['voice']['status'] == 'waiting' and 'cpu busy' in state(b)['stages']['voice']['wait_reason']
    assert drive(r, lambda: state(b)['status'] == 'done', timeout=40)


def test_a_video_keeps_the_cpu_from_voice_to_render(studio):
    """Shadow run 20 Nov: after a voice finished, the NEXT video's voice took the CPU, so no video finished until all
    voices were done. A video now goes straight from voice to render."""
    cfg, r = studio()
    a, b = add_job(cfg, 'S20991231_1'), add_job(cfg, 'S20991231_2')
    fake(a, render={'mode': 'sleep', 'seconds': 2})
    assert drive(r, lambda: state(a)['stages']['render']['status'] in ('running', 'done'))
    assert not (b / 'count_voice.txt').exists(), "b's voice must wait until a is rendered"


def test_freed_cpu_goes_to_the_first_waiting_video(studio):
    """20 Nov shadow: Short 1 failed QC once, then waited 4 h because every freed CPU went to a later video."""
    pipes = fake_pipes(youtube=[{'id': 'render', 'step': 'tests.fakes:step', 'needs': ['cpu'], 'retries': 1, 'timeout_min': 1}])
    # margins sized for a busy machine: a's retry (0.6 s backoff) must be due long before b (10 s) frees the CPU
    cfg, r = studio(pipes=pipes, retry_backoff_minutes=0.01)
    a, b, c = add_job(cfg, 'S20991231_1'), add_job(cfg, 'S20991231_2'), add_job(cfg, 'S20991231_3')
    fake(a, render={'mode': 'fail_times', 'times': 1})
    fake(b, render={'mode': 'sleep', 'seconds': 10})
    assert drive(r, lambda: state(a)['status'] == 'done' and state(c)['status'] == 'done', timeout=120)
    assert state(a)['stages']['render']['started'] <= state(c)['stages']['render']['started'], \
        (state(a)['stages']['render'], state(b)['stages']['render'], state(c)['stages']['render'])


def test_upload_runs_while_next_video_renders(studio):
    cfg, r = studio()
    a, b = add_job(cfg, 'S20991231_1'), add_job(cfg, 'S20991231_2')
    fake(a, upload={'mode': 'sleep', 'seconds': 3})
    assert drive(r, lambda: state(a)['stages']['upload']['status'] == 'running')
    assert drive(r, lambda: state(b)['stages']['render']['status'] in ('running', 'done'), timeout=15)
    assert state(a)['stages']['upload']['status'] in ('running', 'done')


def test_shorts_before_long_and_extras_first(studio):
    cfg, r = studio()
    add_job(cfg, 'L20991231', fmt='long')
    add_job(cfg, 'S20991231_1')
    add_job(cfg, 'S20991231_6', root=cfg.extra)
    ids = [v.id for v in r.discover()]
    assert ids.index('S20991231_6') < ids.index('S20991231_1') < ids.index('L20991231')


def test_pipeline_is_locked_per_video(studio, tmp_path):
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    r.discover()
    (tmp_path / 'pipeline.json').write_text(json.dumps(fake_pipes(youtube=[{'id': 'other', 'step': 'x:y'}])))
    assert [s['id'] for s in state(v)['pipeline']] == ['voice', 'render', 'upload']


def test_old_factory_work_is_taken_over_not_redone(studio):
    """A folder the old factory already published must never be uploaded again by the new runner."""
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    v.mkdir(parents=True, exist_ok=True)
    (v / 'upload.json').write_text(json.dumps({'ready': True}))
    (v / 'published.json').write_text('{}')
    assert drive(r, lambda: state(v)['status'] == 'done', timeout=5)
    assert not (v / 'count_upload.txt').exists() and not (v / 'count_render.txt').exists()


def test_writer_runs_once_at_write_hour_for_tomorrow(studio):
    late = dt.datetime.combine(dt.date.today(), dt.time(20, 5))
    early = late.replace(hour=10)
    cfg, r = studio(switches={'writer': True}, now=lambda: early)
    r._day_count = lambda day: 6                   # a channel with a plan (without one nothing is written at all)
    tomorrow = cfg.daily / str(dt.date.today() + dt.timedelta(days=1))
    r.tick()
    assert not (tomorrow / '_day').exists(), 'no writing before 20:00'
    r.now = lambda: late
    assert drive(r, lambda: (tomorrow / '_day' / 'state.json').exists() and state(tomorrow / '_day')['status'] == 'done')
    assert (tomorrow / '_day' / 'count_write.txt').read_text() == '1'


def test_no_writing_on_an_install_without_a_channel_plan(studio):
    late = dt.datetime.combine(dt.date.today(), dt.time(20, 5))
    cfg, r = studio(switches={'writer': True}, now=lambda: late)
    r.tick()
    assert not (cfg.daily / str(dt.date.today() + dt.timedelta(days=1)) / '_day').exists()


def test_tiktok_copies_are_made_for_shorts_only(studio):
    cfg, r = studio(switches={'tiktok': True})
    add_job(cfg, 'S20991231_1'); add_job(cfg, 'L20991231', fmt='long'); add_job(cfg, 'S20991231_7', root=cfg.extra)
    ids = [v.id for v in r.discover()]
    assert 'S20991231_1_DE' in ids and 'L20991231_DE' not in ids and 'S20991231_7_DE' not in ids


def test_next_step_pure():
    p = [{'id': 'a'}, {'id': 'b'}]
    mk = lambda a, b: {'pipeline': p, 'stages': {'a': {'status': a}, 'b': {'status': b}}}
    assert pl.next_step(mk('pending', 'pending'))[1]['id'] == 'a'
    assert pl.next_step(mk('done', 'pending'))[1]['id'] == 'b'
    assert pl.next_step(mk('skipped', 'done'))[0] == 'done'
    assert pl.next_step(mk('done', 'failed'))[0] == 'failed'


def test_real_pipeline_json_is_valid():
    from studio.config import HERE
    p = pl.load(HERE / 'pipeline.json')
    assert [s['id'] for s in p['youtube']] == ['voice', 'render', 'package', 'upload']
    assert [s['id'] for s in p['tiktok']][-1] == 'schedule'
    assert pl.timeout_s(p['youtube'][1], 'long') == 300 * 60


def test_a_held_video_never_blocks_the_next_one(studio):
    """27 Nov audit: four pilots waited for the owner's listening while other videos had to keep moving."""
    cfg, r = studio()
    v1 = add_job(cfg, 'S20991231_1')
    v2 = add_job(cfg, 'S20991231_2')
    fake(v1, render={'mode': 'hold', 'reason': 'creative review cannot decide: owner listening'})
    assert drive(r, lambda: state(v2)['status'] == 'done' and state(v1)['status'] == 'failed', timeout=60)
    assert state(v1)['stages']['render']['error'].startswith('HELD:') and state(v1)['stages']['render']['attempts'] <= 1


def test_a_network_outage_waits_and_never_spends_tries(studio):
    """27 Nov audit: a DNS failure or reset connection is the network, not the video - wait, then carry on."""
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    fake(v, render={'mode': 'network_until_file', 'file': 'net_back'})
    assert drive(r, lambda: state(v)['stages']['render']['status'] == 'waiting')
    assert 'name resolution' in state(v)['stages']['render']['wait_reason'] and state(v)['stages']['render']['attempts'] == 0
    (v / 'net_back').write_text('1')
    assert drive(r, lambda: state(v)['status'] == 'done')


def test_owner_stop_kills_the_running_step_and_it_is_not_retried(studio):
    from studio.runner import RepairRefused, rerun_from, stop_running
    import pytest
    cfg, r = studio()
    v = add_job(cfg, 'S20991231_1')
    fake(v, render={'mode': 'sleep', 'seconds': 60})
    assert drive(r, lambda: state(v)['stages']['render']['status'] == 'running')
    pid = state(v)['stages']['render']['pid']
    assert stop_running(Video(v)) == ['render']
    assert drive(r, lambda: state(v)['stages']['render']['status'] == 'failed')
    st = state(v)['stages']['render']
    assert 'stopped by the owner' in st['error'] and workers.finished(pid)
    for _ in range(6):                                        # stays stopped: no automatic retry
        r.tick()
    assert state(v)['stages']['render']['status'] == 'failed'
    with pytest.raises(RepairRefused):
        stop_running(Video(v))
    fake(v, render={'mode': 'ok'})
    rerun_from(Video(v), 'render')                            # the owner decides what runs next
    assert drive(r, lambda: state(v)['status'] == 'done')


def test_a_failure_while_the_internet_is_down_waits_instead_of_using_tries(studio):
    """The cause is judged first: offline -> pause (no try, no self-fix); online -> a real failure, retried as before."""
    net = {'down_while_running': True}

    def internet():
        up = (state(v).get('stages') or {}).get('upload') or {}
        return resources.OFFLINE if net['down_while_running'] and up.get('status') == 'running' else None
    cfg, r = studio(checks={'internet': internet})
    v = add_job(cfg, 'S20991231_1')
    fake(v, upload={'mode': 'fail', 'error': 'chatgpt.com could not be reached'})
    assert drive(r, lambda: (state(v)['stages'].get('upload') or {}).get('status') == 'waiting')
    up = state(v)['stages']['upload']
    assert up.get('attempts', 0) == 0 and 'no internet' in up['wait_reason']          # no try used
    net['down_while_running'] = False                                                   # online: a real problem
    assert drive(r, lambda: state(v)['status'] == 'failed')
    assert state(v)['stages']['upload']['attempts'] == 3
