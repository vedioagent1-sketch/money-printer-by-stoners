"""Opt-in parallel window rendering (30 Nov 2026): one aggregate scope, adaptive admission, deterministic output,
partial-failure recovery, emergency stop, encoder cache identity and the controller end-of-run race."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio.scene91 import adaptive, containment, encoders, parallel
from studio.scene91 import run as run_mod
from studio.scene91.supervisor import supervise

FIXTURE = Path(__file__).with_name('fixtures') / 'linear.json'


# ---------------------------------------------------------------- controller end-of-run race (no cgroup needed)
def _sample(temp=88.0):
    return SimpleNamespace(temperature=temp, throttle=0, package_throttle_ms=0, rss=0, swap=0, disk=0)


def _policy(tmp_path, scope_present, marker):
    done = tmp_path / 'batch-done.json'
    if marker:
        done.write_text('{}')
    clock = iter(range(100, 10_000, 1))           # one sample per second (a gap over 2.5 s is telemetry delay)

    def fail(_percent):
        raise RuntimeError('render scope disappeared')
    p = adaptive.AdaptivePolicy(400, initial=300, clock=lambda: next(clock), set_quota=fail,
                                find=lambda unit: object() if scope_present else None, done_marker=done)
    p.unit = 'scene91-test'
    return p


def _drive_to_quota_change(p):
    for temp in (89, 89, 90, 90, 90, 90):          # hot: the policy wants to lower the quota
        r = p.reason(_sample(temp))
        if r or p.events:
            return r
    return None


def test_a_quota_change_after_completion_and_normal_scope_end_is_benign(tmp_path):
    p = _policy(tmp_path, scope_present=False, marker=True)
    assert _drive_to_quota_change(p) is None
    assert p.events[-1]['scope_ended_after_completion'] is True


@pytest.mark.parametrize('scope_present, marker', [(False, False), (True, True), (True, False)])
def test_any_other_quota_control_failure_still_stops_the_workload(tmp_path, scope_present, marker):
    p = _policy(tmp_path, scope_present=scope_present, marker=marker)
    assert _drive_to_quota_change(p) == 'quota-control-failed'
    assert 'scope_ended_after_completion' not in p.events[-1]


def test_the_emergency_ceiling_is_not_raised():
    with pytest.raises(ValueError):
        adaptive.AdaptivePolicy(400, ceiling=95, initial=300)


# ---------------------------------------------------------------- fast emergency monitor (no cgroup needed)
def _monitor(values, **kw):
    from studio.scene91.supervisor import Emergency, EmergencyMonitor
    it = iter(values)
    clock = iter([k * 0.1 for k in range(10_000)])
    return EmergencyMonitor(Emergency(sensor=lambda: next(it), **kw), clock=lambda: next(clock))


def test_the_fast_monitor_trips_on_a_single_reading_at_the_ceiling():
    m = _monitor([80, 85, 91.9, 92])
    assert [m.check() for _ in range(4)] == [None, None, None, 'overheat']
    assert m.tripped.is_set() and m.reading_at_fault == 92 and m.peak == 92


def test_sensor_failures_trip_only_after_consecutive_failures():
    m = _monitor([None, 70, None, float('nan'), 200])           # 70 resets the count; nan and 200 are implausible
    assert [m.check() for _ in range(5)] == [None, None, None, None, 'emergency-telemetry-loss']


def test_a_sampling_gap_or_a_stalled_monitor_is_a_fault():
    from studio.scene91.supervisor import Emergency, EmergencyMonitor
    m = EmergencyMonitor(Emergency(sensor=lambda: 60), clock=lambda: 0)
    assert m.check(now=0.0) is None and m.check(now=0.1) is None
    assert m.stalled(now=0.7)                                    # the supervisor sees a monitor that stopped reading
    assert m.check(now=0.8) == 'emergency-sampling-delay'


def test_the_fresh_sensor_reads_the_package_thermal_zone(tmp_path):
    from studio.scene91.supervisor import fresh_package_temp
    for k, (kind, milli) in enumerate([('acpitz', '40000'), ('x86_pkg_temp', '67000')]):
        z = tmp_path / f'thermal_zone{k}'
        z.mkdir()
        (z / 'type').write_text(kind + '\n')
        (z / 'temp').write_text(milli + '\n')
    assert fresh_package_temp(tmp_path) == 67.0
    assert fresh_package_temp(tmp_path / 'missing') is None


# ---------------------------------------------------------------- adaptive admission (no cgroup needed)
def _cgroup(tmp_path, quota, used, limit):
    (tmp_path / 'cpu.max').write_text(f'{quota} 100000')
    (tmp_path / 'memory.current').write_text(str(used))
    (tmp_path / 'memory.max').write_text(str(limit))
    return tmp_path


def test_admission_follows_quota_and_memory_and_never_stops_running_windows(tmp_path):
    gib = 1024**3
    assert parallel.allowed_workers(4, _cgroup(tmp_path, 400_000, 0, 3 * gib), gib // 2, 0) == 1     # always progress
    assert parallel.allowed_workers(4, _cgroup(tmp_path, 400_000, gib, 3 * gib), gib // 2, 1) == 4
    assert parallel.allowed_workers(4, _cgroup(tmp_path, 200_000, gib, 3 * gib), gib // 2, 1) == 2   # quota lowered
    assert parallel.allowed_workers(4, _cgroup(tmp_path, 100_000, gib, 3 * gib), gib // 2, 3) == 3   # keep in-flight
    assert parallel.allowed_workers(4, _cgroup(tmp_path, 400_000, 2.8 * gib, 3 * gib), gib // 2, 2) == 2  # memory


# ---------------------------------------------------------------- encoders and cache identity
def test_the_default_x264_arguments_are_unchanged_and_vaapi_has_its_own_cache_identity():
    assert encoders.args('x264', 'o.mp4') == ['-an', '-threads', '2', '-c:v', 'libx264', '-preset', 'veryfast', '-crf',
                                              '16', '-pix_fmt', 'yuv420p', '-f', 'mp4', '-n', 'o.mp4']
    assert encoders.device_args('x264') == [] and encoders.cache_identity('x264') == []
    assert encoders.cache_identity('vaapi') and encoders.device_args('vaapi')
    with pytest.raises(ValueError):
        encoders.args('nvenc', 'o.mp4')


def test_vaapi_without_a_qualified_driver_environment_is_refused_before_rendering(tmp_path):
    ws = tmp_path / 'ws'
    ws.mkdir()
    (ws / '.scene91-isolated').touch()
    profile = parallel.ParallelProfile(name='t', workers=2, budget=containment.Budget(), max_quota=200,
                                       initial_quota=100, window_memory=1, encoders=(('footage', 'vaapi'),))
    with pytest.raises(ValueError, match='VAAPI'):
        parallel.plan([FIXTURE], 'preview', ws, profile, materials={str(FIXTURE): 'footage'})


def test_no_production_path_selects_parallel_rendering():
    agency = Path(__file__).resolve().parents[2]
    for path in ('studio/__main__.py', 'studio/stages_v2.py', 'studio/runner.py', 'studio/scene91/episode.py',
                 'studio/scene91/run.py'):
        text = (agency / path).read_text().split('# ' + '-' * 64 + ' Hardware-Managed Adaptive episode path (opt-in)')[0]
        assert 'render_batch' not in text and 'MAXIMUM_ADAPTIVE' not in text    # the opt-in HMA episode path is excluded


# ---------------------------------------------------------------- real contained renders
needs_cgroup = pytest.mark.skipif(bool(containment.available()), reason='no delegated cgroup')


@pytest.fixture
def ws(tmp_path, monkeypatch, render_host):
    w = tmp_path / 'ws'
    w.mkdir()
    (w / '.scene91-isolated').touch()
    monkeypatch.setattr(run_mod, 'LOCK_DIR', tmp_path)
    return w


def _scenes(tmp_path, n=3):
    base = json.loads(FIXTURE.read_text())
    out = []
    for k in range(n):
        s = dict(base, seed=base.get('seed', 0) + k + 1, sceneId=f'w{k}')
        p = tmp_path / f'w{k}.json'
        p.write_text(json.dumps(s))
        out.append(p)
    return out


PROFILE = parallel.ParallelProfile(name='test', workers=2,
                                   budget=containment.Budget(memory_max=1024**3, cpu_quota_percent=200, tasks_max=80),
                                   max_quota=200, initial_quota=200, window_memory=64 * 1024**2, timeout_s=120)


def _encode(temps=None, sabotage=None):
    calls = iter(temps or [])

    def encode(command, staging, **kw):
        if sabotage:
            sabotage(staging)
        temperature = (lambda: next(calls, 50)) if temps else (lambda: 50)
        return supervise(command, staging, temperature=temperature, interval=.05, **kw)
    return encode


def _decoded(clip):
    return subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(clip), '-map', '0:v:0', '-f', 'hash', '-'],
                                   text=True).strip()


@needs_cgroup
def test_parallel_output_is_pixel_identical_to_serial_in_plan_order_and_reuses_the_cache(ws, tmp_path):
    scenes = _scenes(tmp_path)
    serial_ws = tmp_path / 'serial'
    serial_ws.mkdir()
    (serial_ws / '.scene91-isolated').touch()
    serial = [_decoded(run_mod.render(s, 'preview', serial_ws, encode=_encode())['clip']) for s in scenes]
    first = parallel.render_batch(scenes, 'preview', ws, PROFILE, encode=_encode())
    assert first['complete'] and [w['cache_hit'] for w in first['windows']] == [False] * 3
    assert [_decoded(w['clip']) for w in first['windows']] == serial
    again = parallel.render_batch(scenes, 'preview', ws, PROFILE, encode=_encode())
    assert again['complete'] and [w['cache_hit'] for w in again['windows']] == [True] * 3


def test_a_cpu_set_outside_this_process_is_refused(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(os, 'sched_getaffinity', lambda pid: {0}, raising=False)
    ws = tmp_path / 'ws'
    ws.mkdir()
    (ws / '.scene91-isolated').touch()
    profile = parallel.ParallelProfile(name='t', workers=1, budget=containment.Budget(), max_quota=100,
                                       initial_quota=100, window_memory=1, cpus=(4096,))
    with pytest.raises(ValueError, match='CPU set'):
        parallel.render_batch([FIXTURE], 'preview', ws, profile)


@needs_cgroup
def test_cpu_affinity_is_inherited_by_every_window_process(ws, tmp_path):
    import dataclasses
    import os
    cpu = min(os.sched_getaffinity(0))
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    out = parallel.render_batch(_scenes(tmp_path, 2), 'preview', ws, dataclasses.replace(PROFILE, cpus=(cpu,)),
                                encode=_encode(), evidence=evidence)
    assert out['complete']
    rows = [json.loads(line) for line in (evidence / parallel.RESULTS).read_text().splitlines()]
    assert len(rows) == 2 and all(r['affinity'] == [cpu] for r in rows if r['affinity'] is not None)
    assert any(r['affinity'] == [cpu] for r in rows)


@needs_cgroup
def test_a_sub_second_spike_between_slow_samples_stops_the_batch_at_once(ws, tmp_path, monkeypatch):
    import dataclasses
    import time

    from studio.scene91 import supervisor
    started = {}
    # 0.3 s above the ceiling, 0.4 s after the scope starts: between two 1 Hz resource samples
    monkeypatch.setattr(supervisor, 'fresh_package_temp',
                        lambda: 99.0 if started and 0.4 <= time.monotonic() - started['t'] < 0.7 else 50.0)

    def encode(command, staging, **kw):
        started['t'] = time.monotonic()
        return supervise(command, staging, temperature=lambda: 50, interval=1, **kw)
    profile = dataclasses.replace(PROFILE, emergency_hz=10)
    out = parallel.render_batch(_scenes(tmp_path, 8), 'preview', ws, profile, encode=encode)
    assert not out['complete'] and out['stopped'] == 'overheat: fast monitor read 99.0'
    assert time.monotonic() - started['t'] < 5
    left = subprocess.run(['pgrep', '-f', r'^\S*python\S* -m studio\.scene91\.parallel worker '], capture_output=True, text=True, check=False).stdout
    assert left.strip() == ''


@needs_cgroup
def test_publication_decodes_nothing_outside_the_scope(ws, tmp_path, monkeypatch):
    seen = []
    real_run = subprocess.run

    def spy(cmd, *a, **kw):
        if cmd and cmd[0] in ('ffprobe', 'ffmpeg') and '-version' not in cmd:     # engine_id's version query is no decode
            seen.append(cmd[0])
        return real_run(cmd, *a, **kw)
    monkeypatch.setattr(parallel.subprocess, 'run', spy)
    out = parallel.render_batch(_scenes(tmp_path, 2), 'preview', ws, PROFILE, encode=_encode())
    assert out['complete'] and seen == []                     # verified in the worker, inside the scope


@needs_cgroup
def test_an_emergency_during_publication_stops_publishing(ws, tmp_path, monkeypatch):
    import dataclasses
    import time

    from studio.scene91 import supervisor
    rendered = {}
    monkeypatch.setattr(supervisor, 'fresh_package_temp', lambda: 99.0 if rendered else 50.0)

    def encode(command, staging, **kw):
        out = supervise(command, staging, temperature=lambda: 50, interval=.05, **kw)
        rendered['done'] = True                                  # the scope has closed: publication begins
        time.sleep(0.3)
        return out
    out = parallel.render_batch(_scenes(tmp_path, 3), 'preview', ws, dataclasses.replace(PROFILE, emergency_hz=10),
                                encode=encode)
    assert not out['complete'] and out['stopped'].startswith('overheat during publication')
    assert out['emergency']['phase'] == 'publication' and out['emergency']['emergency_reading_at_fault'] == 99.0
    assert not any('clip' in w for w in out['windows'])          # nothing published after the emergency
    rendered.clear()
    rerun = parallel.render_batch(_scenes(tmp_path, 3), 'preview', ws, dataclasses.replace(PROFILE, emergency_hz=10),
                                  encode=_encode())
    assert rerun['complete']


@needs_cgroup
def test_a_failed_window_keeps_the_others_published_and_a_rerun_renders_only_the_missing_one(ws, tmp_path):
    scenes = _scenes(tmp_path)

    def break_second_window(batch):
        manifest = json.loads((Path(batch) / 'manifest.json').read_text())
        (Path(manifest['jobs'][1]['staging']) / 'scene.json').write_text('{}')     # compositor will refuse it
    out = parallel.render_batch(scenes, 'preview', ws, PROFILE, encode=_encode(sabotage=break_second_window))
    assert not out['complete'] and 'window failed' in out['stopped']
    # window 0 ran alongside the failing window 1 and is published; window 2 was never admitted after the failure
    assert 'clip' in out['windows'][0] and out['windows'][1].get('missing') and out['windows'][2].get('missing')
    rerun = parallel.render_batch(scenes, 'preview', ws, PROFILE, encode=_encode())
    assert rerun['complete'] and [w['cache_hit'] for w in rerun['windows']] == [True, False, False]


@needs_cgroup
def test_the_emergency_stop_ends_the_whole_batch_without_leaks_or_partial_publication(ws, tmp_path, monkeypatch):
    from studio.scene91 import supervisor
    readings = iter([50] * 3 + [99] * 500)
    monkeypatch.setattr(supervisor, 'package_temp', lambda: next(readings, 99))   # the sensor the sampling loop reads
    scenes = _scenes(tmp_path, 8)
    out = parallel.render_batch(scenes, 'preview', ws, PROFILE, encode=_encode())
    assert not out['complete'] and 'overheat' in out['stopped']
    left = subprocess.run(['pgrep', '-f', r'^\S*python\S* -m studio\.scene91\.parallel worker '], capture_output=True, text=True, check=False).stdout
    assert left.strip() == ''
    for w in out['windows']:
        if 'clip' in w:                                 # whatever was published is complete and decodable
            assert _decoded(w['clip'])
