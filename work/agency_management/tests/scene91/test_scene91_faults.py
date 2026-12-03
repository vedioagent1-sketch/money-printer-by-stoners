"""Phase 9.1 conditional-acceptance repairs (28 Nov 2026): fault injection for resource supervision and cache
durability. Every fault is synthetic and bounded (refused allocations, tiny files, one second of CPU); nothing here
loads the laptop, touches the live runner or simulates power loss."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import textwrap
import time

import pytest

if sys.platform != 'linux':
    pytest.skip('experimental worker is Linux only', allow_module_level=True)
from studio.scene91 import cache as cache_mod
from studio.scene91 import run as run_mod
from studio.scene91.cache import Cache
from studio.scene91.supervisor import Limits, Reading, group_members, package_temp, stop_group, supervise

AGENCY = Path(__file__).resolve().parents[2]
CALM = Reading(65, 0, 0, 0, 1)


def calm(group, _):
    return CALM


def _gone(pid, within=3):
    end = time.monotonic() + within
    while time.monotonic() < end:
        node = Path('/proc') / str(pid) / 'stat'
        try:
            state = node.read_text().rsplit(')', 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return True
        if state == 'Z':
            return True
        time.sleep(.02)
    return False


# --- kernel-enforced limits (distinct from the sampled Policy) ---------------------------------------------------

def test_worker_runs_under_kernel_limits(tmp_path):
    out = tmp_path / 'limits.json'
    code = textwrap.dedent(f'''
        import ctypes, json, os, resource
        flag = ctypes.c_int()
        ctypes.CDLL(None).prctl(2, ctypes.byref(flag), 0, 0, 0)        # PR_GET_PDEATHSIG
        open({str(out)!r}, 'w').write(json.dumps({{
            'as': resource.getrlimit(resource.RLIMIT_AS), 'fsize': resource.getrlimit(resource.RLIMIT_FSIZE),
            'cpu': resource.getrlimit(resource.RLIMIT_CPU), 'cpus': len(os.sched_getaffinity(0)),
            'nice': os.nice(0), 'pdeathsig': flag.value, 'pgid_is_pid': os.getpgid(0) == os.getpid()}}))''')
    before = os.nice(0)
    supervise([sys.executable, '-c', code], tmp_path, measure=calm, temperature=lambda: 65, interval=.01, timeout=5)
    got = json.loads(out.read_text())
    assert got['as'] == [4 * 1024**3] * 2 and got['fsize'] == [512 * 1024**2] * 2
    assert got['cpu'] == [15, 20]                                         # 3 x the 5 s wall timeout, hard +5
    assert got['cpus'] == min(2, len(os.sched_getaffinity(0)))
    assert got['nice'] >= min(19, before + 10) and got['pdeathsig'] == signal.SIGKILL and got['pgid_is_pid']
    assert os.nice(0) == before                                           # the supervisor itself is not lowered


def test_memory_exhaustion_is_refused_by_the_kernel_not_the_laptop(tmp_path):
    """The allocation is refused against a 512 MiB address-space limit; no memory is actually committed. The sampled
    RSS policy (3 GiB) never sees it - this is the OS backstop between samples."""
    code = 'bytearray(2 * 1024**3)'
    with pytest.raises(RuntimeError, match=r'worker failure \(exit 1\)'):
        supervise([sys.executable, '-c', code], tmp_path, measure=calm, temperature=lambda: 65, interval=.01,
                  timeout=10, limits=Limits(address_space=512 * 1024**2))


def test_oversized_output_is_stopped_by_the_file_size_limit(tmp_path):
    target = tmp_path / 'scene.mp4'
    code = f'open({str(target)!r}, "wb").write(b"0" * (3 * 1024**2))'
    # Python (and so the FFmpeg it starts, which inherits the disposition) ignores SIGXFSZ: the kernel refuses the
    # write with EFBIG and the worker exits 1. Either way nothing past the limit reaches the disk.
    with pytest.raises(RuntimeError, match=r'worker failure \(exit 1\)'):
        supervise([sys.executable, '-c', code], tmp_path, measure=calm, temperature=lambda: 65, interval=.01,
                  timeout=10, limits=Limits(file_size=1024**2))
    assert target.stat().st_size <= 1024**2


def test_runaway_cpu_is_stopped_by_the_cpu_time_limit(tmp_path):
    with pytest.raises(RuntimeError, match=r'worker failure \(exit -24\)'):       # SIGXCPU after 1 s of CPU
        supervise([sys.executable, '-c', 'while True: pass'], tmp_path, measure=calm, temperature=lambda: 65,
                  interval=.05, timeout=10, limits=Limits(cpu_seconds=1, cpus=1))


# --- termination, cleanup and forced termination of the supervisor ---------------------------------------------

def test_a_worker_that_ignores_sigterm_is_killed_and_the_group_verified_empty(tmp_path):
    code = 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'
    feed = iter([CALM, CALM, Reading(96, 0, 0, 0, 1)])
    started = []
    with pytest.raises(RuntimeError, match='overheat'):
        supervise([sys.executable, '-c', code], tmp_path, measure=lambda g, s: next(feed), temperature=lambda: 65,
                  interval=.2, timeout=10, on_start=started.append)
    assert group_members(started[0]) == [] and _gone(started[0], within=0.1)


def test_a_surviving_group_is_reported_not_ignored():
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
    with pytest.raises(RuntimeError, match='survived termination'):
        stop_group(child, members=lambda group: [group], grace=.1, deadline=.2)
    assert _gone(child.pid)


def test_supervisor_killed_with_sigkill_takes_its_worker_down(tmp_path):
    pid_file = tmp_path / 'worker.pid'
    program = textwrap.dedent(f'''
        import sys, time
        from studio.scene91.supervisor import Reading, supervise
        supervise([sys.executable, '-c', 'import time; time.sleep(60)'], __import__('pathlib').Path({str(tmp_path)!r}),
                  measure=lambda g, s: Reading(65, 0, 0, 0, 1), temperature=lambda: 65, interval=.05, timeout=60,
                  on_start=lambda pid: open({str(pid_file)!r}, 'w').write(str(pid)))''')
    boss = subprocess.Popen([sys.executable, '-c', program], cwd=AGENCY, env={**os.environ, 'PYTHONPATH': str(AGENCY)})
    end = time.monotonic() + 10
    while not pid_file.exists() or not pid_file.read_text():
        assert time.monotonic() < end and boss.poll() is None
        time.sleep(.02)
    worker = int(pid_file.read_text())
    boss.kill()
    boss.wait()
    assert _gone(worker), 'worker outlived its SIGKILLed supervisor'


def _workspace(tmp_path):
    ws = tmp_path / 'ws'
    ws.mkdir()
    (ws / '.scene91-isolated').touch()
    return ws


def test_recovery_after_forced_termination_requires_cooldown(tmp_path):
    ws = _workspace(tmp_path)
    (ws / run_mod.ACTIVE).write_text(json.dumps({'key': 'k', 'group': 999999}))
    assert run_mod.recover(ws, members=lambda g: []) == 'interrupted'
    assert (ws / run_mod.FAULT).exists() and not (ws / run_mod.ACTIVE).exists()
    assert run_mod.recover(ws) is None


def test_recovery_refuses_while_the_interrupted_worker_still_runs(tmp_path):
    ws = _workspace(tmp_path)
    (ws / run_mod.ACTIVE).write_text(json.dumps({'key': 'k', 'group': 4242}))
    with pytest.raises(RuntimeError, match='still running'):
        run_mod.recover(ws, members=lambda g: [4242], cmdline=lambda pid: f'python -m x {ws}/cache/k.stage-t'.encode())
    assert (ws / run_mod.ACTIVE).exists()
    # an unrelated process that happens to reuse the group id is not mistaken for the worker
    assert run_mod.recover(ws, members=lambda g: [4242], cmdline=lambda pid: b'/usr/bin/unrelated') == 'interrupted'


def test_render_after_an_interrupted_run_cools_down_before_any_encode(tmp_path, monkeypatch):
    ws = _workspace(tmp_path)
    (ws / run_mod.ACTIVE).write_text(json.dumps({'key': 'k', 'group': None}))
    calls = []

    def cooling():
        calls.append('cooldown')
        raise RuntimeError('thermal cooldown incomplete')
    monkeypatch.setattr(run_mod, 'cooldown', cooling)
    fixture = Path(__file__).with_name('fixtures') / 'linear.json'
    with pytest.raises(RuntimeError, match='cooldown'):
        run_mod.render(fixture, 'preview', ws, encode=lambda *a, **k: calls.append('encode'))
    assert calls == ['cooldown'] and (ws / run_mod.FAULT).exists()


# --- sensor failure -------------------------------------------------------------------------------------------

def test_package_sensor_failures_read_as_missing(tmp_path):
    hw = tmp_path / 'hwmon0'
    hw.mkdir()
    assert package_temp(tmp_path) is None                                  # no name file
    (hw / 'name').write_text('coretemp\n')
    (hw / 'temp1_label').write_text('Package id 0\n')
    (hw / 'temp1_input').write_text('garbled')
    assert package_temp(tmp_path) is None
    (hw / 'temp1_input').write_text('71000\n')
    assert package_temp(tmp_path) == 71.0


def test_a_sensor_read_error_mid_run_stops_the_worker(tmp_path):
    started = []

    def broken(group, staging):
        raise OSError('hwmon vanished')
    with pytest.raises(OSError, match='hwmon'):
        supervise([sys.executable, '-c', 'import time; time.sleep(60)'], tmp_path, measure=broken,
                  temperature=lambda: 65, interval=.01, timeout=5, on_start=started.append)
    assert _gone(started[0])


# --- cache durability and concurrency --------------------------------------------------------------------------

KEY = 'c' * 64
OK = (lambda: None, lambda p: p.read_bytes())


def test_publish_syncs_data_before_the_atomic_rename(tmp_path, monkeypatch):
    c = Cache(tmp_path, now=lambda: 0)
    token, stage = c.reserve(KEY)
    (stage / 'scene.mp4').write_bytes(b'clip')
    events = []
    real_fsync, real_sync, real_rename = os.fsync, cache_mod.sync_dir, os.rename
    monkeypatch.setattr(cache_mod.os, 'fsync', lambda fd: (events.append('fsync'), real_fsync(fd)))
    monkeypatch.setattr(cache_mod, 'sync_dir', lambda p: (events.append(f'sync:{Path(p).name[:6]}'), real_sync(p)))
    monkeypatch.setattr(cache_mod.os, 'rename', lambda a, b: (events.append('rename'), real_rename(a, b)))
    c.publish(KEY, token, *OK)
    # clip, manifest, staging directory (sync_dir's own fsync follows each sync) - then the rename, then the parent
    assert events[:7] == ['fsync', 'fsync', f'sync:{stage.name[:6]}', 'fsync', 'rename', f'sync:{tmp_path.name[:6]}', 'fsync']


@pytest.mark.parametrize('where', ['rename', 'digest'])
def test_a_fault_during_publish_commits_nothing(tmp_path, monkeypatch, where):
    now = [0]
    c = Cache(tmp_path, now=lambda: now[0])
    token, stage = c.reserve(KEY, ttl=1)
    (stage / 'scene.mp4').write_bytes(b'clip')

    def fault(*a):
        raise OSError(f'injected {where} failure')
    target = (cache_mod.os, 'rename') if where == 'rename' else (cache_mod, 'digest')
    with monkeypatch.context() as m:
        m.setattr(*target, fault)
        with pytest.raises(OSError, match='injected'):
            c.publish(KEY, token, *OK)
    assert not (tmp_path / KEY).exists() and c.adopt(KEY, *OK) is None
    now[0] = 5                                                             # the crashed writer's lease expires
    fresh, ready = c.reserve(KEY)
    assert not stage.exists() and ready.exists()                           # its staging is swept, never adopted
    c.cancel(KEY, fresh)


def test_process_killed_after_commit_before_lease_cleanup_is_adopted(tmp_path):
    program = textwrap.dedent(f'''
        import os
        from studio.scene91 import cache
        real = cache.sync_dir
        calls = []
        def crash_after_commit(path):
            real(path)
            calls.append(path)
            if len(calls) == 2:                                            # stage synced, then root synced after rename
                os._exit(9)
        cache.sync_dir = crash_after_commit
        c = cache.Cache({str(tmp_path)!r}, now=lambda: 0)
        token, stage = c.reserve({KEY!r})
        calls.clear()
        (stage / 'scene.mp4').write_bytes(b'committed')
        c.publish({KEY!r}, token, lambda: None, lambda p: p.read_bytes())''')
    run = subprocess.run([sys.executable, '-c', program], cwd=AGENCY, env={**os.environ, 'PYTHONPATH': str(AGENCY)})
    assert run.returncode == 9 and (tmp_path / f'{KEY}.lease').exists()      # lease left behind
    adopted = Cache(tmp_path, now=lambda: 0).adopt(KEY, *OK)
    assert adopted and adopted.read_bytes() == b'committed'


def test_truncated_entry_is_quarantined(tmp_path):
    c = Cache(tmp_path, now=lambda: 0)
    token, stage = c.reserve(KEY)
    (stage / 'scene.mp4').write_bytes(b'clip')
    c.publish(KEY, token, *OK)
    (tmp_path / KEY / 'manifest.json').unlink()
    assert c.adopt(KEY, *OK) is None and len(list(tmp_path.glob(f'{KEY}.invalid-*'))) == 1


def test_rights_revoked_at_publish_commits_nothing(tmp_path):
    c = Cache(tmp_path, now=lambda: 0)
    token, stage = c.reserve(KEY)
    (stage / 'scene.mp4').write_bytes(b'clip')

    def revoked():
        raise PermissionError('rights revoked')
    with pytest.raises(PermissionError):
        c.publish(KEY, token, revoked, OK[1])
    assert not (tmp_path / KEY).exists()
    c.cancel(KEY, token)
    assert not stage.exists() and not (tmp_path / f'{KEY}.lease').exists()


def test_a_live_lease_excludes_a_second_writer(tmp_path):
    c = Cache(tmp_path, now=lambda: 0)
    token, _ = c.reserve(KEY)
    with pytest.raises(RuntimeError, match='lease active'):
        Cache(tmp_path, now=lambda: 0).reserve(KEY)
    c.cancel(KEY, token)


def test_the_worker_lock_serialises_processes(tmp_path):
    held = tmp_path / 'held'
    program = textwrap.dedent(f'''
        import pathlib, time
        from studio.scene91.cache import Cache
        with Cache({str(tmp_path / 'cache')!r}).lock('worker'):
            pathlib.Path({str(held)!r}).write_text(str(time.monotonic()))
            time.sleep(1)''')
    other = subprocess.Popen([sys.executable, '-c', program], cwd=AGENCY, env={**os.environ, 'PYTHONPATH': str(AGENCY)})
    end = time.monotonic() + 10
    while not held.exists() or not held.read_text():
        assert time.monotonic() < end
        time.sleep(.01)
    with Cache(tmp_path / 'cache').lock('worker'):
        waited = time.monotonic() - float(held.read_text())
    other.wait()
    assert waited >= .9


def test_only_opt_in_policy_can_delegate_throttle_counter_response():
    from studio.scene91.supervisor import Policy, Reading

    def reading(temp, count):
        return Reading(temp, 0, 0, 0, 1, count, 0)

    legacy = Policy(overheat=85, throttle_rise=3)
    adaptive = Policy(overheat=92, throttle_rise=None)
    for policy in (legacy, adaptive):
        assert policy.reason(reading(65, 110994)) is None
    assert legacy.reason(reading(76, 110997)) == 'thermal-throttling'
    assert adaptive.reason(reading(76, 110997)) is None
    assert adaptive.reason(reading(92, 110997)) == 'overheat'
