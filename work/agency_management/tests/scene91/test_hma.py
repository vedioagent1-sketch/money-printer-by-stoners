"""Hardware-Managed Adaptive (opt-in production profile, 30 Nov 2026): policy transitions, the owner-approved final
thermal policy (brief >= 99 C: immediate reduction and admission hold; >= 99 C held 1 s, 1 s mean >= 95 C held 3 s,
any reading >= 100 C: emergency stop), warm-start admission, whole-core allocation, sensor and component limits,
contained verification and publication, contained stages, fallback compatibility."""
import dataclasses
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio.scene91 import containment, hma, parallel, profiles, supervisor
from studio.scene91 import run as run_mod

FIXTURE = Path(__file__).with_name('fixtures') / 'linear.json'


# ---------------------------------------------------------------- policy (fake sensors, no cgroup, no heat)
class FakeSampler:
    def __init__(self):
        self.v, self.failures, self.last = 70.0, 0, 0
        self.peak_v = None
        self.halt = SimpleNamespace(is_set=lambda: False, set=lambda: None)

    def is_alive(self):
        return True

    def mean(self, now, span=1.0):
        return self.v

    def peak(self, now, span=1.0):
        return self.peak_v if self.peak_v is not None else self.v


def make(comp=None, alarm=False, thr=lambda now: 0, initial=300, hold_file=None):
    t = {'now': 0.0}
    s = FakeSampler()
    quotas = []
    p = hma.HardwareManagedPolicy(400, initial, clock=lambda: t['now'], sampler=s, set_quota=quotas.append,
                                  find=lambda unit: None, start_sampler=False, hold_file=hold_file,
                                  read_components=lambda: comp or {'nvme_c': 40, 'pch_c': 50, 'sen2_c': 45},
                                  read_alarm=lambda: alarm, read_throttle=lambda: thr(t['now']))

    p.t = t

    def step(v, n=1, peak=None):
        r = None
        for _ in range(n):
            t['now'] += 1
            s.v, s.last, s.peak_v = v, t['now'], peak
            r = p.reason(SimpleNamespace(temperature=60, rss=0, swap=0, disk=0, throttle=0))
            if r:
                return r
        return r
    return p, step, quotas


def test_a_hot_mean_regulates_whole_cores_instead_of_terminating():
    p, step, quotas = make()
    assert step(93, 10) is None
    assert p.quota == 100 and quotas and all(q % 100 == 0 for q in quotas)


def test_short_hot_moments_below_the_emergency_conditions_do_not_stop():
    _, step, _ = make()
    assert step(94.9, 6) is None                       # sustained 1 s means just below 95 C: regulate only
    assert step(80, 1, peak=99.9) is None              # a single fresh reading below 100 C


def test_a_brief_99_c_excursion_reduces_the_workload_at_once_and_holds_admission_without_stopping(tmp_path):
    hold = tmp_path / 'admission-hold'
    p, step, quotas = make(hold_file=hold)
    p.unit = 'scene91-test'
    step(80, 2)
    p.reading(p.t['now'] + 0.05, 99.0)
    assert quotas == [200] and p.quota == 200 and hold.exists()            # immediate, not at the next 1 s sample
    p.reading(p.t['now'] + 0.10, 99.5)
    assert quotas == [200]                                                 # at most one step per 2 s
    assert step(80, 1, peak=99.0) is None and hold.exists()                # a brief 99 C is not an emergency
    assert step(80, 6) is None and not hold.exists()                       # released: 5 s without 99 C, mean <= 90
    assert any(e['cause'] == 'excursion-99' for e in p.events)


def test_a_single_reading_at_100_c_stops():
    _, step, _ = make()
    assert step(80, 1, peak=100.0).startswith('overheat')


def test_a_one_second_mean_of_95_c_held_for_three_seconds_stops_on_monotonic_time():
    _, step, _ = make()
    assert step(95, 3) is None                                             # 0, 1, 2 s elapsed
    assert step(95, 1).startswith('sustained-heat')                        # 3 s elapsed
    _, step, _ = make()
    assert step(95, 2) is None and step(94.9) is None and step(95, 3) is None   # a cooler mean resets the timer


def test_the_85_c_regulation_point_reduces_workload_and_never_terminates():
    p, step, _ = make(initial=400)
    assert step(85.5, 30) is None and p.quota == hma.FLOOR      # held just above 85 C: down to one core, no stop
    assert step(84.9, 5) is None and p.quota == hma.FLOOR       # at or below 85 C: no further reduction


def test_recovery_adds_a_core_only_at_or_below_82_c():
    p, step, _ = make()
    step(93, 8)
    low = p.quota
    assert step(83, 140) is None and p.quota == low             # 83 C: no recovery
    assert step(81.5, 140) is None and p.quota > low            # <= 82 C: progressive recovery


def test_a_core_count_that_overheated_is_not_retried_for_two_minutes():
    p, step, _ = make(initial=400)
    step(91, 2)                                          # first sample starts the timer; 400 % overheated -> 300 %
    assert p.quota == 300
    step(80, 100)                                        # cool for 100 s: may not return to 400 % yet
    assert p.quota == 300
    step(80, 40)                                         # after 120 s the ceiling lifts and recovery continues
    assert p.quota == 400


def test_regulation_removes_a_core_every_second_while_the_mean_stays_above_90_c():
    p, step, _ = make(initial=400)
    step(91, 4)                                          # first sample starts the timer, then one core per second
    assert p.quota == 100


def test_component_alarm_and_throttling_limits_stop():
    assert make(comp={'nvme_c': 75, 'pch_c': 50, 'sen2_c': 40})[1](60).startswith('component-heat: nvme')
    assert make(comp={'nvme_c': 40, 'pch_c': 100, 'sen2_c': 40})[1](60).startswith('component-heat: pch')
    assert make(comp={'nvme_c': 40, 'pch_c': 50, 'sen2_c': 75})[1](60).startswith('component-heat: sen2')
    assert make(alarm=True)[1](60) == 'cpu-critical-alarm'
    p, step, _ = make(thr=lambda now: int(now * 500))          # 50 % hardware throttling
    assert step(88, 80).startswith('cooling-inadequate') and p.quota == hma.FLOOR


def test_fresh_sensor_failures_and_gaps_stop():
    p, step, _ = make()
    p.sampler.failures = 3
    assert step(70).startswith('telemetry-loss')
    p, _, _ = make()
    p.sampler.last = -5                                       # the sampler stopped reading
    assert p.reason(SimpleNamespace(temperature=60, rss=0, swap=0, disk=0, throttle=0)).startswith('telemetry-loss')


def test_a_quota_change_after_a_stage_finished_normally_is_benign_and_otherwise_stops(tmp_path):
    def fail(_):
        raise RuntimeError('render scope disappeared')
    for marker, expected in ((True, None), (False, 'quota-control-failed')):
        done = tmp_path / f'done-{marker}.json'
        if marker:
            done.write_text('{}')
        t = {'now': 0.0}
        s = FakeSampler()
        p = hma.HardwareManagedPolicy(400, 300, clock=lambda t=t: t['now'], sampler=s, set_quota=fail,
                                      find=lambda unit: None, start_sampler=False, done_marker=done,
                                      read_components=dict, read_alarm=lambda: False, read_throttle=lambda: 0)
        p.unit = 'scene91-stage'
        result = None
        for _ in range(3):                                       # hot: the policy wants one core less
            t['now'] += 1
            s.v, s.last = 88, t['now']
            result = p.reason(SimpleNamespace(temperature=60, rss=0, swap=0, disk=0, throttle=0)) or result
        assert result == expected


def test_quotas_are_whole_cores():
    with pytest.raises(ValueError):
        hma.HardwareManagedPolicy(400, 250, start_sampler=False)


@pytest.mark.skipif(not hasattr(os, 'sched_getaffinity'), reason='requires Linux CPU affinity')
def test_cores_follow_the_quota_distinct_physical_cores_first():
    if os.sched_getaffinity(0) != set(range(8)):
        pytest.skip('needs the 8-CPU development machine')
    assert hma.cpus_for(100) == {0} and hma.cpus_for(201) == {0, 1, 2} and hma.cpus_for(400) == {0, 1, 2, 3}


@pytest.mark.skipif(not hasattr(os, 'sched_getaffinity'), reason='requires Linux CPU affinity')
def test_pinning_applies_to_every_thread_listed_by_the_scope(tmp_path):
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'sub' / 'cgroup.threads').write_text(f'{os.getpid()}\n')
    before = os.sched_getaffinity(0)
    try:
        cpu = min(before)
        assert hma.pin_scope(tmp_path, {cpu}) == 1 and os.sched_getaffinity(0) == {cpu}
    finally:
        os.sched_setaffinity(0, before)


# ---------------------------------------------------------------- warm-start admission
def test_the_measured_temperature_selects_the_starting_workload(monkeypatch):
    monkeypatch.setattr(hma.time, 'sleep', lambda s: None)
    assert hma.admit(400, sensor=lambda: 60)[0] == 200
    assert hma.admit(400, sensor=lambda: 80)[0] == 100


def test_a_start_waits_only_while_the_mean_is_above_the_85_c_regulation_point(monkeypatch):
    monkeypatch.setattr(hma.time, 'sleep', lambda s: None)
    readings = iter([92.0] * 40 + [86.0] * 40 + [84.0] * 40)     # waits while above 85 C
    clock = iter(range(10_000))
    quota, mean, waited = hma.admit(400, sensor=lambda: next(readings), clock=lambda: next(clock), sleep=lambda s: None)
    assert quota == 100 and mean < 90 and waited > 0
    with pytest.raises(RuntimeError, match='admission'):
        hma.admit(400, sensor=lambda: 95.0, limit_s=3, clock=lambda: next(clock), sleep=lambda s: None)


# ---------------------------------------------------------------- profile and fallback compatibility
def test_the_hma_profile_keeps_the_authorized_resources_and_emergency_ceiling():
    p = parallel.HARDWARE_MANAGED_ADAPTIVE
    assert (p.workers, p.max_quota, p.ceiling, p.emergency_hz, p.controller) == (4, 400, 100, 20, 'hma')
    assert (p.budget.memory_max, p.budget.swap_max, p.host_reserve) == (4 * 1024**3, 0, 6 * 1024**3)
    assert parallel.hardware_managed_adaptive().encoder_for('footage') == 'x264'
    assert parallel.hardware_managed_adaptive((('LIBVA_DRIVER_NAME', 'iHD'),)).encoder_for('footage') == 'vaapi'
    assert (hma.INSTANT_STOP_C, hma.HOLD_STOP_C, hma.HOLD_STOP_S, hma.EXCURSION_C) == (100, 99, 1.0, 99)
    assert (hma.SUSTAINED_STOP_C, hma.SUSTAINED_STOP_S, hma.REGULATE_ABOVE_C, hma.RECOVER_AT_C) == (95, 3.0, 85, 82)
    e = hma.emergency_config(p)
    assert (e.hz, e.ceiling, e.hold_c, e.hold_s, e.mean_c, e.mean_s, e.mean_window_s) == (20, 100, 99, 1.0, 95, 3.0, 1.0)


# ---------------------------------------------------------------- the independent 20 Hz emergency monitor
def _monitor(values, step=0.05):
    readings = iter(values)
    m = supervisor.EmergencyMonitor(hma.emergency_config(parallel.HARDWARE_MANAGED_ADAPTIVE))
    m.config = dataclasses.replace(m.config, sensor=lambda: next(readings))
    faults = [m.check(now=i * step) for i in range(len(values))]           # exact monotonic times
    return m, faults


def test_99_c_held_for_one_second_stops_and_shorter_runs_do_not():
    _, f = _monitor([99.0] * 20)                       # 19 intervals of 50 ms = 0.95 s
    assert f[-1] is None
    _, f = _monitor([99.0] * 21)                       # 1.00 s
    assert f[-1].startswith('overheat: >= 99 C held for 1 s')
    _, f = _monitor([99.0] * 15 + [98.9] + [99.0] * 15)   # a valid lower reading resets the timer
    assert f[-1] is None


def test_a_failed_reading_never_resets_the_99_c_timer():
    _, f = _monitor([99.0] * 10 + [None] + [99.0] * 10)
    assert f[-1] and f[-1].startswith('overheat: >= 99 C held')


def test_100_c_stops_on_one_reading_and_a_95_c_mean_held_three_seconds_stops():
    assert _monitor([80, 100.0])[1][-1] == 'overheat'
    _, f = _monitor([95.5] * 61)                       # 1 s mean >= 95 C for 3 s (from the first reading)
    assert f[-1].startswith('sustained-heat')
    assert _monitor([95.5] * 55)[1][-1] is None


def test_the_monitor_records_its_own_evidence_of_a_stop():
    m, f = _monitor([90.0] * 30 + [99.2, 98.0, 100.0])
    assert f[-1] == 'overheat'
    summary = m.summary()
    assert summary['emergency_reading_at_fault'] == 100.0 and summary['fault_at_s'] == 1.6
    assert summary['readings_ge_99'] == [(1.5, 99.2), (1.6, 100.0)]
    assert summary['readings_before_fault'][-1] == (1.6, 100.0) and len(summary['readings_before_fault']) == 33


def test_time_spent_above_each_level_is_accounted():
    m, _ = _monitor([91.0] * 11 + [96.0] * 11 + [80.0] * 5)
    assert round(m.above[90], 2) == 1.1 and round(m.above[95], 2) == 0.55 and m.above[99] == 0   # >= 90 includes >= 95


def test_safe_and_restricted_profiles_are_unchanged_and_nothing_selects_hma_by_default():
    assert profiles.RESTRICTED.policy == {'overheat': 85, 'sustained': 80, 'sustained_samples': 10, 'admission': 60}
    assert profiles.RESTRICTED.budget.cpu_quota_percent == 100 and profiles.RESTRICTED_COOL.budget.cpu_quota_percent == 50
    agency = Path(__file__).resolve().parents[2]
    for path in ('studio/__main__.py', 'studio/stages_v2.py', 'studio/runner.py', 'studio/scene91/run.py'):
        text = (agency / path).read_text()
        assert 'HARDWARE_MANAGED' not in text and 'render_hma' not in text and 'hardware_managed' not in text


# ---------------------------------------------------------------- contained rendering, verification, publication
needs_cgroup = pytest.mark.skipif(bool(containment.available()), reason='no delegated cgroup')


@pytest.fixture
def ws(tmp_path, monkeypatch, render_host):
    w = tmp_path / 'ws'
    w.mkdir()
    (w / '.scene91-isolated').touch()
    monkeypatch.setattr(run_mod, 'LOCK_DIR', tmp_path)
    return w


def _scenes(tmp_path, n=3, offset=0):
    base = json.loads(FIXTURE.read_text())
    out = []
    for k in range(n):
        s = dict(base, seed=base.get('seed', 0) + k + 1 + offset, sceneId=f'h{k + offset}')
        p = tmp_path / f'h{k + offset}.json'
        p.write_text(json.dumps(s))
        out.append(p)
    return out


SMALL = dataclasses.replace(parallel.HARDWARE_MANAGED_ADAPTIVE, workers=2, timeout_s=120, stagger_s=0.1,
                            budget=containment.Budget(memory_max=1024**3, cpu_quota_percent=200, tasks_max=80),
                            max_quota=200, window_memory=64 * 1024**2)


def _cool(monkeypatch, spike=None):
    """Fresh sensor for admission, the HMA sampler and the 20 Hz monitor (all read the same patched function)."""
    t0 = time.monotonic()

    def sensor():
        return spike(time.monotonic() - t0) if spike else 55.0
    monkeypatch.setattr(supervisor, 'fresh_package_temp', sensor)
    monkeypatch.setattr(hma, 'fresh_package_temp', sensor)
    return t0


@needs_cgroup
def test_an_hma_batch_renders_verifies_inside_the_scope_and_the_parent_decodes_nothing(ws, tmp_path, monkeypatch):
    _cool(monkeypatch)
    seen = []
    real_run = subprocess.run

    def spy(cmd, *a, **kw):
        if cmd and cmd[0] in ('ffprobe', 'ffmpeg') and '-version' not in cmd:     # engine_id's version query is no decode
            seen.append(cmd[0])
        return real_run(cmd, *a, **kw)
    monkeypatch.setattr(parallel.subprocess, 'run', spy)
    out = parallel.render_batch(_scenes(tmp_path), 'preview', ws, SMALL)
    assert out['complete'] and out['admission']['initial_quota'] == 200 and seen == []
    for w in out['windows']:
        record = json.loads((Path(w['clip']).parent / parallel.VERIFIED).read_text())
        assert record['sha256'] == parallel.digest(Path(w['clip'])) and record['frames'] > 0
    again = parallel.render_batch(_scenes(tmp_path), 'preview', ws, SMALL)
    assert again['complete'] and all(w['cache_hit'] for w in again['windows']) and seen == []


@needs_cgroup
def test_a_tampered_verification_record_is_refused_and_the_window_rendered_again(ws, tmp_path, monkeypatch):
    _cool(monkeypatch)
    first = parallel.render_batch(_scenes(tmp_path, 1), 'preview', ws, SMALL)
    record = Path(first['windows'][0]['clip']).parent / parallel.VERIFIED
    data = json.loads(record.read_text())
    record.write_text(json.dumps({**data, 'frames': data['frames'] + 1}))
    again = parallel.render_batch(_scenes(tmp_path, 1), 'preview', ws, SMALL)
    assert again['complete'] and again['windows'][0]['cache_hit'] is False


@needs_cgroup
def test_an_older_cache_entry_without_a_record_is_verified_inside_the_scope(ws, tmp_path, monkeypatch):
    _cool(monkeypatch)
    first = parallel.render_batch(_scenes(tmp_path, 2), 'preview', ws, SMALL)
    for w in first['windows']:
        (Path(w['clip']).parent / parallel.VERIFIED).unlink()          # as published by an older path
    again = parallel.render_batch(_scenes(tmp_path, 2), 'preview', ws, SMALL)
    assert again['complete'] and all(w['cache_hit'] for w in again['windows'])
    assert all((Path(w['clip']).parent / parallel.VERIFIED).is_file() for w in again['windows'])


@needs_cgroup
def test_99_c_held_for_one_second_stops_the_hma_batch_and_keeps_finished_work(ws, tmp_path, monkeypatch):
    _cool(monkeypatch, spike=lambda t: 99.2 if 2.0 <= t < 3.5 else 55.0)
    before = set(Path('/dev/shm').glob('scene91-*'))
    out = parallel.render_batch(_scenes(tmp_path, 10), 'preview', ws, SMALL)
    assert set(Path('/dev/shm').glob('scene91-*')) <= before      # killed windows' scratch is removed by the parent
    assert not out['complete'] and out['stopped'].startswith('overheat')
    left = subprocess.run(['pgrep', '-f', r'^\S*python\S* -m studio\.scene91\.parallel worker '], capture_output=True,
                          text=True, check=False).stdout
    assert left.strip() == ''
    for w in out['windows']:                                  # whatever was published is complete and verified
        if 'clip' in w:
            assert (Path(w['clip']).parent / parallel.VERIFIED).is_file()
    _cool(monkeypatch)
    rerun = parallel.render_batch(_scenes(tmp_path, 10), 'preview', ws, SMALL)
    assert rerun['complete']
    assert [w['cache_hit'] for w in rerun['windows']] == ['clip' in w for w in out['windows']]


@needs_cgroup
def test_a_brief_99_c_excursion_reduces_the_workload_and_the_batch_completes(ws, tmp_path, monkeypatch):
    _cool(monkeypatch, spike=lambda t: 99.4 if 1.5 <= t < 1.8 else 55.0)
    out = parallel.render_batch(_scenes(tmp_path, 6), 'preview', ws, SMALL)
    assert out['complete'] and any(e.get('cause') == 'excursion-99' for e in out['quota_events'])


@needs_cgroup
def test_a_single_reading_at_100_c_stops_the_hma_batch(ws, tmp_path, monkeypatch):
    fired = []

    def once(t):   # exactly one 100 C reading, whichever reader comes first after 1.5 s (a time window can be missed)
        if t >= 1.5 and not fired:
            fired.append(t)
            return 100.0
        return 55.0
    _cool(monkeypatch, spike=once)
    out = parallel.render_batch(_scenes(tmp_path, 10), 'preview', ws, SMALL)
    assert not out['complete'] and out['stopped'].startswith('overheat')
    assert out['emergency']['emergency_reading_at_fault'] == 100.0                  # the monitor's own record
    assert any(v == 100.0 for _, v in out['emergency']['readings_ge_99'])


@needs_cgroup
def test_a_contained_stage_runs_under_the_hma_controller_and_stops_on_an_emergency(tmp_path, monkeypatch, render_host):
    _cool(monkeypatch)
    telemetry, _ = hma.run_stage([sys.executable, '-c', 'import time; time.sleep(1.5)'], tmp_path, SMALL, timeout=30)
    assert telemetry['admission']['initial_quota'] == 200 and telemetry['samples']
    _cool(monkeypatch, spike=lambda t: 99.5 if t >= 1.5 else 55.0)                # held >= 99 C
    with pytest.raises(RuntimeError, match='overheat'):
        hma.run_stage([sys.executable, '-c', 'import time; time.sleep(20)'], tmp_path, SMALL, timeout=30)


@needs_cgroup
def test_a_sensor_that_fails_during_an_hma_batch_stops_it(ws, tmp_path, monkeypatch):
    _cool(monkeypatch, spike=lambda t: None if t >= 1.5 else 55.0)
    out = parallel.render_batch(_scenes(tmp_path, 10), 'preview', ws, SMALL)
    assert not out['complete'] and 'telemetry-loss' in out['stopped']


def test_asset_bytes_are_hashed_once_per_batch_and_a_changed_file_is_hashed_and_refused(tmp_path, monkeypatch):
    from studio.scene91 import assets, cinematic
    f = tmp_path / 'clip.bin'
    f.write_bytes(b'x' * 1000)
    good = assets.sha256(f)
    rec = {'id': 'a', 'path': f, 'sha256': good}
    monkeypatch.setattr(cinematic, 'load_assets', lambda store, refs: {'a': dict(rec)})
    monkeypatch.setattr(assets, 'rights_problem', lambda r: None)
    calls = []
    real = assets.sha256
    monkeypatch.setattr(assets, 'sha256', lambda p: calls.append(p) or real(p))
    memo = {}
    for _ in range(5):
        assets.verify(tmp_path, [{'id': 'a', 'sha256': good}], memo)
    assert len(calls) == 1
    f.write_bytes(b'y' * 1000)                                  # same size, new bytes and modification time
    os.utime(f, ns=(time.time_ns(), time.time_ns() + 10**9))
    with pytest.raises(PermissionError):
        assets.verify(tmp_path, [{'id': 'a', 'sha256': good}], memo)
    assert len(calls) == 2
