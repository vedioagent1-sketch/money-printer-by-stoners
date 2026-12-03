"""Malformed records and disabled/expired admission do not stop worker completion."""
import datetime as dt
import json

from studio import platforms, workers
from studio.state import Video, write_json

from tests.conftest import add_job, fake_pipes, state


def test_corrupt_job_and_state_are_isolated_and_left_intact(studio, monkeypatch):
    cfg, runner = studio(pipes=fake_pipes(youtube=[
        {'id': 'render', 'step': 'tests.fakes:step', 'needs': ['cpu']}]))
    malformed = add_job(cfg, 'S20991231_1')
    problem = malformed.parent / 'jobs' / f'{malformed.name}.json'
    problem.write_text('{"unfinished":')
    bad_state = add_job(cfg, 'S20991231_2')
    bad_state.mkdir()
    write_json(bad_state / 'state.json', {'pipeline': [{'id': 'render'}], 'stages': []})
    good = add_job(cfg, 'S20991231_3')
    started = []
    monkeypatch.setattr(workers, 'start', lambda cfg, v, *args: started.append(v.dir) or 345)
    monkeypatch.setattr(workers, 'finished', lambda _: False)
    assert [v.dir for v in runner.tick()] == [good]
    assert [v.dir for v in runner.tick()] == [good]
    assert started == [good]
    assert not malformed.exists() and problem.read_text() == '{"unfinished":'
    assert state(bad_state)['stages'] == []
    notes = [json.loads(line) for line in (cfg.studio_dir/'runner_errors.jsonl').read_text().splitlines()]
    assert len(notes) == 2 and all(n['kind'] == 'invalid_record' for n in notes)


def _running_fixture(studio, monkeypatch):
    time = [dt.datetime(2026, 12, 3, 23, 59)]
    pipes = fake_pipes(youtube=[{'id': 'render', 'step': 'tests.fakes:step', 'needs': ['cpu']},
                               {'id': 'upload', 'step': 'tests.fakes:step', 'needs': ['browser']}])
    cfg, r = studio(pipes=pipes, days_back=0, now=lambda: time[0])
    folder = add_job(cfg, 'S20261203_1', day=time[0].date())
    started = []
    monkeypatch.setattr(workers, 'start', lambda cfg, v, stage, *a: started.append((v.dir, stage['id'])) or 345 + len(started))
    monkeypatch.setattr(workers, 'finished', lambda _: False)
    r.tick()
    assert state(folder)['stages']['render']['status'] == 'running'
    return time, cfg, r, folder, started


def test_after_midnight_expired_worker_keeps_slot_then_finishes_without_new_stage(studio, monkeypatch):
    time, cfg, r, folder, started = _running_fixture(studio, monkeypatch)
    time[0] += dt.timedelta(minutes=2)
    new = add_job(cfg, 'S20261204_1', day=time[0].date())
    r.tick()
    assert state(new)['stages']['render']['status'] == 'waiting'
    assert started == [(folder, 'render')]
    assert 'cpu busy' in state(new)['stages']['render']['wait_reason']
    workers.write_result(Video(folder), 'render', {'ok': True})
    r.tick()
    assert state(folder)['stages']['render']['status'] == 'done'
    assert state(folder)['stages']['upload']['status'] == 'pending'
    assert started == [(folder, 'render'), (new, 'render')]


def test_platform_disabled_worker_still_finishes_without_upload(studio, monkeypatch):
    _, _, r, folder, started = _running_fixture(studio, monkeypatch)
    monkeypatch.setattr(platforms, 'needs_main', lambda *args: False)
    workers.write_result(Video(folder), 'render', {'ok': True})
    r.tick()
    assert state(folder)['stages']['render']['status'] == 'done'
    assert state(folder)['stages']['upload']['status'] == 'pending'
    assert started == [(folder, 'render')]


def test_explicit_long_remake_runs_after_its_day_expires_without_reopening_other_jobs(studio, monkeypatch):
    from studio.runner import rerun_from
    from studio.state import create

    today = dt.datetime(2026, 12, 4)
    old = today.date() - dt.timedelta(days=2)
    pipe = [{'id': 'script', 'step': 'tests.fakes:step', 'needs': ['ai']},
            {'id': 'art', 'step': 'tests.fakes:step', 'needs': ['browser']}]
    cfg, runner = studio(pipes=fake_pipes(youtube=pipe), now=lambda: today)
    remake = add_job(cfg, 'L20261202_1', day=old, fmt='long')
    unrelated = add_job(cfg, 'L20261202_2', day=old, fmt='long')
    for folder in (remake, unrelated):
        job = folder.parent / 'jobs' / f'{folder.name}.json'
        create(folder, 'youtube', pipe, job=str(job), format='long')
    rerun_from(Video(remake), 'script', owner_remake=True)
    started = []
    monkeypatch.setattr(workers, 'start', lambda cfg, v, stage, *args: started.append((v.dir, stage['id'])) or 9412)
    monkeypatch.setattr(workers, 'finished', lambda _: False)
    runner.tick()
    assert started == [(remake, 'script')]
    workers.write_result(Video(remake), 'script', {'ok': True})
    runner.tick()
    assert started == [(remake, 'script'), (remake, 'art')]
    assert state(unrelated)['stages']['script']['status'] == 'pending'
