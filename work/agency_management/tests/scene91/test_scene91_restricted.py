"""Phase 9.1 restricted rendering profile (owner-approved for isolated qualification, 28 Nov 2026). Opt-in only; the
default path is unchanged. Real renders here are 20-frame previews (about a second of one core)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

if sys.platform != 'linux':
    pytest.skip('experimental worker is Linux only', allow_module_level=True)
from studio.scene91 import containment, profiles
from studio.scene91 import run as run_mod
from studio.scene91.supervisor import cooldown, supervise

if containment.available():
    pytest.skip(f'no delegated cgroup: {containment.available()}', allow_module_level=True)

AGENCY = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_name('fixtures') / 'linear.json'


@pytest.fixture
def ws(tmp_path, monkeypatch, render_host):
    w = tmp_path / 'ws'
    w.mkdir()
    (w / '.scene91-isolated').touch()
    monkeypatch.setattr(run_mod, 'LOCK_DIR', tmp_path)
    return w


def recording_encode(seen):
    """The real contained encoder, with a fixed temperature so the test never depends on the laptop's heat."""
    def encode(command, staging, **kw):
        seen.append(kw)
        return supervise(command, staging, temperature=lambda: 50, interval=.05, **kw)
    return encode


def test_the_restricted_profile_has_exactly_the_approved_values():
    r = profiles.RESTRICTED
    assert (r.budget.cpu_quota_percent, r.budget.memory_max, r.budget.swap_max, r.budget.tasks_max) == (100, 1024**3, 0, 32)
    assert r.policy == {'overheat': 85, 'sustained': 80, 'sustained_samples': 10, 'admission': 60}
    assert (r.cooldown_below, r.cooldown_hold, r.escalation_stop_c, r.exclusive) == (60, 30, 80, True)


def test_no_production_path_selects_the_profile():
    for path in ('studio/__main__.py', 'studio/stages_v2.py', 'studio/pipeline.json', 'studio/runner.py'):
        text = (AGENCY / path).read_text()
        assert 'scene91' not in text and 'restricted' not in text.lower().replace('unrestricted', '')


def test_the_default_render_is_unchanged(ws):
    seen = []
    record = run_mod.render(FIXTURE, 'preview', ws, encode=recording_encode(seen))
    assert record['profile'] == 'default' and record['cooldown_before_s'] is None
    assert 'budget' not in seen[0] and 'policy' not in seen[0]                    # supervise's own defaults
    assert record['telemetry']['budget']['cpu_quota_percent'] == 200


def test_a_restricted_render_cools_down_first_and_runs_at_one_core(ws):
    seen, cools = [], []

    def cool(**kw):
        cools.append(kw)
        return 31.0
    record = run_mod.render(FIXTURE, 'preview', ws, encode=recording_encode(seen), profile=profiles.RESTRICTED, cool=cool)
    assert cools == [{'below': 60, 'hold': 30, 'timeout': 900}]
    assert record['profile'] == 'restricted' and record['cooldown_before_s'] == 31.0
    budget, policy = seen[0]['budget'], seen[0]['policy']
    assert budget.cpu_quota_percent == 100 and (policy.overheat, policy.sustained, policy.admission) == (85, 80, 60)
    assert record['telemetry']['budget']['cpu_quota_percent'] == 100
    hit = run_mod.render(FIXTURE, 'preview', ws, encode=recording_encode(seen), profile=profiles.RESTRICTED, cool=cool)
    assert hit['cache_hit'] and len(cools) == 1                                     # a cached scene needs no encode


def test_the_restricted_scope_gets_one_core_of_bandwidth(tmp_path, render_host):
    out = tmp_path / 'cpu'
    supervise([sys.executable, '-c', textwrap.dedent(f'''
        rel = open('/proc/self/cgroup').read().strip().split('::')[1]
        open({str(out)!r}, 'w').write(open('/sys/fs/cgroup' + rel + '/cpu.max').read())''')],
        tmp_path, temperature=lambda: 50, interval=.05, budget=profiles.RESTRICTED.budget)
    assert out.read_text().split() == ['100000', '100000']


def test_only_one_restricted_render_at_a_time(ws, tmp_path):
    ready = tmp_path / 'held'
    holder = subprocess.Popen([sys.executable, '-c', textwrap.dedent(f'''
        import pathlib, time
        from studio.scene91 import run
        with run.exclusive({str(tmp_path)!r}):
            pathlib.Path({str(ready)!r}).write_text('1')
            time.sleep(30)''')], cwd=AGENCY, env={**os.environ, 'PYTHONPATH': str(AGENCY)})
    try:
        while not ready.exists():
            assert holder.poll() is None
        with pytest.raises(RuntimeError, match='another restricted scene render is running'):
            run_mod.render(FIXTURE, 'preview', ws, encode=lambda *a, **k: pytest.fail('must not encode'),
                           profile=profiles.RESTRICTED, cool=lambda **k: 0)
    finally:
        holder.kill()
        holder.wait()


def _fake(peaks):
    calls = []

    def render_one(path, mode, workspace):
        calls.append(path.name)
        peak = peaks[len(calls) - 1]
        if peak == 'fail':
            raise RuntimeError('sustained-heat')
        return {'cache_hit': peak is None, 'telemetry': {'samples': [{'temperature': peak}]} if peak else None}
    return render_one, calls


@pytest.mark.parametrize(('peaks', 'complete', 'started', 'stopped'), [
    ([62, 70, 74], True, 3, None),
    ([62, 80, 70], False, 2, 'peaked at 80'),
    ([62, 'fail', 70], False, 2, 'sustained-heat'),
    ([None, None, 66], True, 3, None),                                               # resumed: cached scenes skip
])
def test_a_scene_sequence_never_escalates(tmp_path, peaks, complete, started, stopped):
    render_one, calls = _fake(peaks)
    result = run_mod.render_sequence([tmp_path / f's{i}.json' for i in range(3)], 'delivery', tmp_path,
                                     profiles.RESTRICTED, render_one=render_one)
    assert result['complete'] is complete and len(calls) == started
    assert (stopped is None and result['stopped'] is None) or stopped in result['stopped']


def test_the_compositor_refuses_an_unauthorised_output_path(tmp_path):
    scene = tmp_path / 'scene.json'
    scene.write_text(FIXTURE.read_text())
    target = tmp_path / 'elsewhere' / 'scene.mp4'
    run = subprocess.run([sys.executable, '-m', 'studio.scene91.compositor', str(scene), str(target), 'preview'],
                         cwd=AGENCY, env={**os.environ, 'PYTHONPATH': str(AGENCY)}, capture_output=True, text=True)
    assert run.returncode == 2 and 'outside the authorised scratch' in run.stderr and not target.exists()


def test_disk_space_admission_fails_closed_before_any_encode(ws, monkeypatch):
    monkeypatch.setattr(run_mod, 'MIN_FREE_DISK', 1 << 60)
    with pytest.raises(RuntimeError, match='disk-space admission refused'):
        run_mod.render(FIXTURE, 'preview', ws, encode=lambda *a, **k: pytest.fail('must not encode'),
                       profile=profiles.RESTRICTED, cool=lambda **k: 0)
    assert not (ws / run_mod.ACTIVE).exists() and not list((ws / 'cache').glob('*.stage-*'))


def test_the_between_scene_cooldown_needs_thirty_seconds_below_sixty():
    now = [0.0]

    def sleep(s):
        now[0] += s
    temps = iter([64, 59, 59, 61] + [58] * 40)
    assert cooldown(temperature=lambda: next(temps), clock=lambda: now[0], sleep=sleep, below=60, hold=30) == 34.0
    with pytest.raises(RuntimeError, match='incomplete'):
        cooldown(temperature=lambda: 62, clock=lambda: now[0], sleep=sleep, below=60, hold=30, timeout=60)


def test_profile_changes_are_explicit():
    custom = profiles.restricted(cooldown_hold=45)
    assert custom.cooldown_hold == 45 and profiles.RESTRICTED.cooldown_hold == 30 and custom.budget == profiles.RESTRICTED.budget
    assert json.dumps(profiles.RESTRICTED.policy, sort_keys=True)
