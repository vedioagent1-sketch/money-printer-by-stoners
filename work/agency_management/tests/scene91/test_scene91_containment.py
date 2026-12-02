"""Phase 9.1 final safety qualification (28 Nov 2026): whole-workload kernel containment in a delegated cgroup v2
systemd user scope. Synthetic workloads only, all small: at most ~200 MiB of memory in total, a few seconds of CPU at a
capped bandwidth, isolated temp data. Nothing reads or signals the live runner; cgroup.kill is only ever written to
the test's own scene91-* scope."""
import functools
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import textwrap
import time

import pytest

if sys.platform != 'linux':
    pytest.skip('experimental worker is Linux only', allow_module_level=True)
from studio.scene91 import containment
from studio.scene91 import run as run_mod
from studio.scene91.cache import Cache
from studio.scene91.containment import Budget, ContainmentUnavailable, Scope
from studio.scene91.supervisor import Reading, supervise

if containment.available():
    pytest.skip(f'no delegated cgroup: {containment.available()}', allow_module_level=True)

AGENCY = Path(__file__).resolve().parents[2]
CALM = Reading(65, 0, 0, 0, 1)


def calm(group, _):
    return CALM


def py(code):
    return [sys.executable, '-c', textwrap.dedent(code)]


def alive(pid):
    node = Path('/proc') / str(pid) / 'stat'
    try:
        return node.read_text().rsplit(')', 1)[1].split()[0] != 'Z'
    except OSError:
        return False


def gone(pid, within=3):
    end = time.monotonic() + within
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(.02)
    return False


def wait_for(path, within=10):
    end = time.monotonic() + within
    while not (path.exists() and path.read_text().strip()):
        assert time.monotonic() < end, f'{path} never written'
        time.sleep(.02)
    return path.read_text().strip()


def run_supervised(tmp_path, code, **kw):
    kw.setdefault('measure', calm)
    kw.setdefault('temperature', lambda: 65)
    kw.setdefault('interval', .05)
    kw.setdefault('timeout', 20)
    return supervise(py(code), tmp_path, **kw)


# --- the scope and its limits -----------------------------------------------------------------------------------

def test_the_worker_runs_in_its_own_limited_scope(tmp_path):
    out = tmp_path / 'scope.json'
    run_supervised(tmp_path, f'''
        import json
        rel = open('/proc/self/cgroup').read().strip().split('::')[1]
        d = '/sys/fs/cgroup' + rel
        read = lambda n: open(d + '/' + n).read().strip()
        json.dump({{'rel': rel, 'memory': read('memory.max'), 'swap': read('memory.swap.max'), 'cpu': read('cpu.max'),
                   'weight': read('cpu.weight'), 'pids': read('pids.max')}}, open({str(out)!r}, 'w'))''')
    got = json.loads(out.read_text())
    mine = open('/proc/self/cgroup').read().strip().split('::')[1]
    assert Path(got['rel']).name.startswith('scene91-') and got['rel'].endswith('.scope')
    assert got['rel'] != mine and not mine.startswith(got['rel'] + '/')     # not the supervisor's (or runner's) cgroup
    assert got['rel'].startswith('/' + str(containment.user_manager().relative_to(containment.CGROUP)) + '/')
    assert (got['memory'], got['swap'], got['cpu'], got['weight'], got['pids']) == \
        (str(1024**3), '0', '200000 100000', '20', '32')


def test_kill_never_touches_a_cgroup_that_is_not_its_scope(tmp_path):
    scope = Scope(unit='scene91-guard')
    scope.path = Path('/sys/fs/cgroup') / Path(open('/proc/self/cgroup').read().strip().split('::')[1].lstrip('/'))
    with pytest.raises(ContainmentUnavailable, match='not attached'):
        scope.kill()


# --- descendants in independent sessions -----------------------------------------------------------------------

def test_a_descendant_in_its_own_session_is_contained_and_killed(tmp_path):
    escapee = tmp_path / 'escapee.pid'
    with pytest.raises(RuntimeError, match='leaked descendants'):
        run_supervised(tmp_path, f'''
            import os, subprocess, sys
            p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
            open({str(escapee)!r}, 'w').write(str(p.pid))''')       # the worker exits 0, leaving the escapee
    pid = int(escapee.read_text())
    assert gone(pid), 'a setsid descendant survived the scope kill'


def test_a_double_forked_daemon_is_killed_on_a_fault(tmp_path):
    daemon = tmp_path / 'daemon.pid'
    readings = iter([CALM] * 3 + [Reading(96, 0, 0, 0, 1)] * 50)

    def measure(group, _):
        return next(readings) if daemon.exists() else CALM
    with pytest.raises(RuntimeError, match='overheat'):
        run_supervised(tmp_path, f'''
            import os, time
            if os.fork() == 0:
                os.setsid()
                if os.fork() == 0:
                    open({str(daemon)!r}, 'w').write(str(os.getpid()))
                    time.sleep(60)
                os._exit(0)
            time.sleep(60)''', measure=measure, interval=.02)
    pid = int(wait_for(daemon))
    assert gone(pid)


def test_supervisor_killed_with_active_session_descendants_is_recovered(tmp_path):
    unit_file, escapee = tmp_path / 'unit', tmp_path / 'escapee.pid'
    child = ("import subprocess, sys, time\n"
             "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)\n"
             f"open({str(escapee)!r}, 'w').write(str(p.pid))\n"
             "time.sleep(60)\n")
    program = textwrap.dedent(f'''
        import pathlib, sys
        from studio.scene91.supervisor import Reading, supervise
        supervise([sys.executable, '-c', {child!r}], pathlib.Path({str(tmp_path)!r}), measure=lambda g, s: Reading(65, 0, 0, 0, 1),
                  temperature=lambda: 65, interval=.05, timeout=60,
                  on_scope=lambda unit: open({str(unit_file)!r}, 'w').write(unit))''')
    boss = subprocess.Popen([sys.executable, '-c', program], cwd=AGENCY, env={**os.environ, 'PYTHONPATH': str(AGENCY)})
    pid = int(wait_for(escapee))
    unit = unit_file.read_text()
    boss.kill()
    boss.wait()
    time.sleep(.3)
    assert alive(pid), 'precondition: the session descendant outlives a SIGKILLed supervisor (pdeathsig is not inherited)'
    ws = tmp_path / 'ws'
    ws.mkdir()
    (ws / run_mod.ACTIVE).write_text(json.dumps({'key': 'k', 'group': None, 'unit': unit}))
    outcome = run_mod.recover(ws)
    assert outcome == f'interrupted: killed the leftover scope {unit}'
    assert gone(pid) and (ws / run_mod.FAULT).exists() and not (ws / run_mod.ACTIVE).exists()


# --- aggregate limits ------------------------------------------------------------------------------------------

@pytest.mark.kernel_oom
def test_descendants_collectively_over_the_memory_budget_are_oom_killed_in_the_scope(tmp_path):
    """Four children of 48 MiB each: every one is far below its 4 GiB rlimit and the 3 GiB sampled ceiling; only the
    scope's 128 MiB aggregate budget catches them, and the OOM kill happens inside the scope."""
    with pytest.raises(RuntimeError, match='memory-limit|worker failure') as fault:
        run_supervised(tmp_path, '''
            import subprocess, sys, time
            hog = 'import time; block = b"x" * (48 * 1024**2); time.sleep(30)'
            kids = [subprocess.Popen([sys.executable, '-c', hog]) for _ in range(4)]
            time.sleep(30)''', budget=Budget(memory_max=128 * 1024**2), interval=.05)
    report = fault.value.args[1]
    assert max(s['oom_kill'] for s in report) >= 1 or 'worker failure' in fault.value.args[0]
    assert max(s['memory_peak'] for s in report) <= 128 * 1024**2


@pytest.mark.kernel_oom
def test_aggregate_tmpfs_scratch_is_capped_by_the_scope_memory(tmp_path):
    scratch = Path(__import__('tempfile').mkdtemp(prefix='scene91-test-', dir='/dev/shm'))
    try:
        with pytest.raises(RuntimeError, match='memory-limit|worker failure'):
            run_supervised(tmp_path, f'''
                import time
                for i in range(4):                                   # 4 x 30 MiB, each below the per-file limit
                    with open(f'{scratch}/part{{i}}', 'wb') as f:
                        for _ in range(30):
                            f.write(b'0' * 1024**2)
                time.sleep(30)''', budget=Budget(memory_max=64 * 1024**2), scratch=scratch, interval=.05)
        assert sum(f.stat().st_size for f in scratch.iterdir()) < 64 * 1024**2
    finally:
        shutil.rmtree(scratch)


def test_the_process_count_limit_stops_a_fork_storm(tmp_path):
    count = tmp_path / 'count'
    with pytest.raises(RuntimeError, match='worker failure'):
        run_supervised(tmp_path, f'''
            import subprocess, sys
            kids = []
            try:
                for _ in range(40):
                    kids.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']))
            except OSError:
                open({str(count)!r}, 'w').write(str(len(kids)))
                raise SystemExit(3)''', budget=Budget(tasks_max=8))
    assert int(count.read_text()) < 8


def test_aggregate_cpu_bandwidth_is_capped_across_processes(tmp_path):
    """CPU utilization (cpu.max), not CPU time: three busy processes for 2 s under a 50% quota get about one CPU-second
    in total instead of six."""
    metrics = run_supervised(tmp_path, '''
        import subprocess, sys
        spin = 'import time\\nend = time.monotonic() + 2\\nwhile time.monotonic() < end: pass'
        for p in [subprocess.Popen([sys.executable, '-c', spin]) for _ in range(3)]:
            p.wait()''', budget=Budget(cpu_quota_percent=50), interval=.1)
    used = max(s['cpu_usec'] for s in metrics['samples']) / 1e6
    wall = metrics['elapsed_s']
    assert used <= 0.5 * wall * 1.25 + .2, (used, wall)
    assert max(s['cpu_throttled_usec'] for s in metrics['samples']) > 0


def test_the_aggregate_cpu_time_budget_stops_the_scope(tmp_path):
    with pytest.raises(RuntimeError, match='cpu-time-budget'):
        run_supervised(tmp_path, 'while True: pass', budget=Budget(cpu_time_s=.5), interval=.05)


# --- containment failure and recovery --------------------------------------------------------------------------

def test_without_containment_nothing_runs(tmp_path):
    marker = tmp_path / 'ran'
    with pytest.raises(ContainmentUnavailable, match='not delegated'):
        run_supervised(tmp_path, f'open({str(marker)!r}, "w")', available=lambda: "controllers not delegated: ['memory']")
    assert not marker.exists()


def test_a_scope_that_cannot_be_created_fails_closed_before_the_workload_runs(tmp_path):
    marker = tmp_path / 'ran'
    with pytest.raises(ContainmentUnavailable, match='before entering its scope'):
        run_supervised(tmp_path, f'open({str(marker)!r}, "w")', budget=Budget(cpu_weight=0))   # systemd rejects it
    assert not marker.exists()


def test_render_fails_closed_and_requires_cooldown_when_containment_is_missing(tmp_path, monkeypatch):
    ws = tmp_path / 'ws'
    ws.mkdir()
    (ws / '.scene91-isolated').touch()
    fixture = Path(__file__).with_name('fixtures') / 'linear.json'
    encode = functools.partial(supervise, available=lambda: 'systemd-run not found', temperature=lambda: 60)
    with pytest.raises(ContainmentUnavailable):
        run_mod.render(fixture, 'preview', ws, encode=encode)
    assert (ws / run_mod.FAULT).exists() and (ws / run_mod.ACTIVE).exists()
    assert not list((ws / 'cache').glob('*/scene.mp4'))
    calls = []

    def cooling():
        calls.append('cooldown')
        raise RuntimeError('thermal cooldown incomplete')
    monkeypatch.setattr(run_mod, 'cooldown', cooling)
    with pytest.raises(RuntimeError, match='cooldown'):                 # the next run recovers, then cools down first
        run_mod.render(fixture, 'preview', ws, encode=lambda *a, **k: calls.append('encode'))
    assert calls == ['cooldown'] and not (ws / run_mod.ACTIVE).exists()


def test_recovery_fails_closed_when_a_leftover_scope_cannot_be_emptied(tmp_path):
    ws = tmp_path / 'ws'
    ws.mkdir()
    (ws / run_mod.ACTIVE).write_text(json.dumps({'unit': 'scene91-stuck', 'group': None}))

    class Stuck:
        def procs(self):
            return [4242]

        def kill(self):
            raise RuntimeError('scope scene91-stuck still has processes after cgroup.kill: [4242]')
    with pytest.raises(RuntimeError, match='still has processes'):
        run_mod.recover(ws, find=lambda unit: Stuck())
    assert (ws / run_mod.ACTIVE).exists() and not (ws / run_mod.FAULT).exists()


# --- cancellation during cache publication ---------------------------------------------------------------------

@pytest.mark.parametrize('point', ['before_commit', 'after_commit'])
def test_a_publisher_killed_mid_publication_leaves_a_consistent_cache(tmp_path, point):
    key = 'd' * 64
    ready = tmp_path / 'ready'
    program = textwrap.dedent(f'''
        import os, pathlib, time
        from studio.scene91 import cache
        real_sync, real_rename = cache.sync_dir, os.rename
        def pause():
            pathlib.Path({str(ready)!r}).write_text('1')
            time.sleep(30)
        if {point!r} == 'before_commit':
            def rename(a, b):
                pause()
                real_rename(a, b)
            cache.os.rename = rename
        else:
            def rename(a, b):
                real_rename(a, b)
                pause()
            cache.os.rename = rename
        c = cache.Cache({str(tmp_path / 'cache')!r}, now=lambda: 0)
        token, stage = c.reserve({key!r})
        (stage / 'scene.mp4').write_bytes(b'complete clip')
        c.publish({key!r}, token, lambda: None, lambda p: p.read_bytes())''')
    publisher = subprocess.Popen([sys.executable, '-c', program], cwd=AGENCY, env={**os.environ, 'PYTHONPATH': str(AGENCY)})
    wait_for(ready)
    publisher.send_signal(signal.SIGKILL)                         # cancellation with no chance to clean up
    publisher.wait()
    later = Cache(tmp_path / 'cache', now=lambda: 1000)              # the dead publisher's lease has expired
    adopted = later.adopt(key, lambda: None, lambda p: p.read_bytes())
    if point == 'before_commit':
        assert adopted is None and not (tmp_path / 'cache' / key).exists()
        token, stage = later.reserve(key)
        assert [p.name for p in (tmp_path / 'cache').glob(f'{key}.stage-*')] == [stage.name]   # old staging swept
        later.cancel(key, token)
    else:
        assert adopted is not None and adopted.read_bytes() == b'complete clip'
