"""Kernel containment of a whole render workload in a transient systemd *user* scope (Phase 9.1 final safety, 28 Nov).

The user's systemd manager has the cgroup v2 controllers cpu, memory and pids delegated to it, so an unprivileged
``systemd-run --user --scope`` creates a cgroup for the worker with no root access and no system-wide change. Every
descendant stays in that cgroup whatever it does with sessions or process groups (``setsid``, double fork), and the
kernel enforces, for the scope as a whole:

* memory.max / memory.swap.max - all memory of all processes, including page cache and the worker's tmpfs scratch
  (so the aggregate temporary storage written to /dev/shm is capped by the same budget; exceeding it OOM-kills inside
  the scope only, never elsewhere on the laptop);
* cpu.max - aggregate CPU *utilization* (bandwidth: quota per period over all processes);
* cpu.weight - the share under contention (the live runner keeps the default 100);
* pids.max - processes plus threads; fork beyond it fails;
* RuntimeMaxSec - systemd stops the scope by itself even when the supervisor is gone.

CPU *allocation* (which CPUs) is not delegated (no cpuset): the per-process affinity mask in supervisor.Limits is
only advisory, since a process may widen its own mask. CPU *time* is limited per process by RLIMIT_CPU (kernel) and
for the whole scope by a sampled budget over cpu.stat (program). The io controller is not delegated, so aggregate
writes to the real disk are only sampled (plus the per-file RLIMIT_FSIZE).

Not protected against: a hostile same-user process that migrates itself into another cgroup of the user's own
delegated subtree. The workload is trusted code; this contains accidents and runaway descendants."""
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import shutil
import time
import uuid

CGROUP = Path('/sys/fs/cgroup')
REQUIRED = {'cpu', 'memory', 'pids'}


class ContainmentUnavailable(RuntimeError):
    """No kernel containment: the caller must not run the workload (fail closed)."""


@dataclass(frozen=True)
class Budget:
    memory_max: int = 1024**3             # whole scope: RSS + page cache + tmpfs scratch
    swap_max: int = 0
    cpu_quota_percent: int = 200          # cpu.max: at most two CPUs' worth of bandwidth in aggregate
    cpu_weight: int = 20                  # below the runner's default 100 under contention
    tasks_max: int = 32                   # processes + threads in the scope
    runtime_max: int | None = None        # seconds; default: the supervisor's wall timeout + 30
    cpu_time_s: float | None = None       # sampled aggregate CPU-time budget; default: 2.5 x the wall timeout


def user_manager():
    uid = os.getuid()
    return CGROUP / 'user.slice' / f'user-{uid}.slice' / f'user@{uid}.service'


def available(run=shutil.which, root=CGROUP):
    """None when an unprivileged delegated scope can be created, else the reason."""
    try:
        if not (root / 'cgroup.controllers').is_file():
            return 'cgroup v2 is not mounted'
        delegated = set((user_manager() / 'cgroup.subtree_control').read_text().split())
    except OSError as exc:
        return f'user cgroup unreadable: {exc}'
    if not REQUIRED <= delegated:
        return f'controllers not delegated to the user manager: {sorted(REQUIRED - delegated)}'
    if not run('systemd-run'):
        return 'systemd-run not found'
    return None


class Scope:
    def __init__(self, budget=Budget(), unit=None):
        self.budget = budget
        self.unit = unit or f'scene91-{uuid.uuid4().hex[:12]}'
        self.path = None

    def wrap(self, command, runtime_max):
        b = self.budget
        props = [f'MemoryMax={b.memory_max}', f'MemorySwapMax={b.swap_max}', f'CPUQuota={b.cpu_quota_percent}%',
                 f'CPUWeight={b.cpu_weight}', f'TasksMax={b.tasks_max}', f'RuntimeMaxSec={int(b.runtime_max or runtime_max)}']
        return ['systemd-run', '--user', '--scope', '--quiet', '--collect', f'--unit={self.unit}',
                *[a for p in props for a in ('-p', p)], '--', *command]

    def attach(self, pid, deadline=5.0):
        """Wait until the worker runs inside its own scope (systemd-run moves itself there, then execs)."""
        end = time.monotonic() + deadline
        while time.monotonic() < end:
            try:
                state = (Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()[0]
                rel = (Path('/proc') / str(pid) / 'cgroup').read_text().strip().split('::', 1)[1]
            except (OSError, IndexError):
                state = 'Z'
            if state == 'Z':                       # systemd-run refused the scope and exited: the workload never ran
                raise ContainmentUnavailable('worker exited before entering its scope')
            path = CGROUP / rel.lstrip('/')
            if path.name == f'{self.unit}.scope':
                self.path = path
                return path
            time.sleep(.005)
        raise ContainmentUnavailable(f'worker did not enter scope {self.unit} within {deadline} s')

    def _file(self, name):
        # never touch any cgroup but this unit's own scope (the supervisor's cgroup is the desktop app's)
        if self.path is None or self.path.name != f'{self.unit}.scope':
            raise ContainmentUnavailable('scope not attached')
        return self.path / name

    def _read(self, name):
        """File text, or None once systemd is removing or has removed the scope (ENOENT, or ENODEV while dying)."""
        try:
            return self._file(name).read_text()
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ENODEV):
                return None
            raise

    def procs(self):
        return [int(p) for p in (self._read('cgroup.procs') or '').split()]

    def _keyed(self, name):
        return {k: int(v) for k, v in (line.split() for line in (self._read(name) or '').splitlines())}

    def _int(self, name):
        try:
            return int((self._read(name) or '0').split()[0])
        except ValueError:
            return 0

    def stats(self):
        cpu = self._keyed('cpu.stat')
        return {'memory_current': self._int('memory.current'), 'memory_peak': self._int('memory.peak'),
                'swap_current': self._int('memory.swap.current'), 'pids': self._int('pids.current'),
                'cpu_usec': cpu.get('usage_usec', 0), 'cpu_throttled_usec': cpu.get('throttled_usec', 0),
                'oom_kill': self._keyed('memory.events').get('oom_kill', 0),
                'pids_max_hits': self._keyed('pids.events').get('max', 0)}

    def kill(self, deadline=5.0):
        """cgroup.kill: SIGKILL every process in the scope, including ones in their own sessions; verify empty."""
        try:
            self._file('cgroup.kill').write_text('1')
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ENODEV):
                return
            raise
        end = time.monotonic() + deadline
        while self.procs():
            if time.monotonic() > end:
                raise RuntimeError(f'scope {self.unit} still has processes after cgroup.kill: {self.procs()}')
            time.sleep(.02)


def find(unit, root=None):
    """The live scope of a unit recorded by an earlier, interrupted run (None when systemd already removed it)."""
    if not unit or not unit.startswith('scene91-') or '/' in unit:
        return None
    for path in (root or user_manager()).rglob(f'{unit}.scope'):
        scope = Scope(unit=unit)
        scope.path = path
        return scope
    return None
