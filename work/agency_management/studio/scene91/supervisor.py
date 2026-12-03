"""Independent Linux process-group supervisor for bounded conformance workloads.

Two kinds of protection, deliberately kept apart:
* sampled monitoring (``Policy``, about once a second): temperature, throttle count, group RSS, swap and staging disk
  use. A breach stops the whole process group, but a spike between two samples is not seen;
* kernel-enforced limits set in the worker before it executes (``Limits``), inherited by its FFmpeg child: address
  space, file size and CPU time per process, a CPU affinity mask, a lower priority, and death of the worker when its
  supervisor dies. These are per-process rlimits;
* kernel containment of the whole workload (``containment.Scope``, a delegated cgroup v2 systemd user scope): aggregate
  memory (including tmpfs scratch), CPU bandwidth, CPU weight and process count, membership that survives setsid, and
  cgroup.kill for cancellation. ``supervise`` refuses to start without it (fail closed)."""
import collections
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import math
import signal
import subprocess
import threading
import time

from . import containment


@dataclass(frozen=True)
class Reading:
    temperature: float | None
    rss: int
    swap: int
    disk: int
    members: int
    throttle: int = 0
    package_throttle_ms: int | None = None


def package_temp(root=Path('/sys/class/hwmon')):
    for hw in root.glob('hwmon*'):
        try:
            if (hw/'name').read_text().strip() != 'coretemp':
                continue
            for label in hw.glob('temp*_label'):
                if label.read_text().strip().startswith('Package id'):
                    return int(label.with_name(label.name.replace('_label','_input')).read_text())/1000
        except (OSError,ValueError):
            continue
    return None


def fresh_package_temp(root=Path('/sys/class/thermal')):
    """Package temperature from the x86_pkg_temp thermal zone, read from the hardware on every call. The coretemp hwmon
    value used by package_temp() is cached by the driver for about one second (measured 30 Nov 2026: updates at
    >= 1.01 s intervals, against 20-80 ms here), so it cannot serve a 10 Hz emergency monitor."""
    for zone in root.glob('thermal_zone*'):
        try:
            if (zone/'type').read_text().strip() == 'x86_pkg_temp':
                return int((zone/'temp').read_text())/1000
        except (OSError, ValueError):
            continue
    return None


@dataclass(frozen=True)
class Emergency:
    """Opt-in fast emergency monitor (Maximum Adaptive qualification). An independent thread reads a fresh sensor at
    `hz` and wakes the supervisor at once on: a reading at or above `ceiling` ('overheat'), `failures` consecutive
    missing or implausible readings ('emergency-telemetry-loss'), or a gap between readings longer than `max_gap_s`
    ('emergency-sampling-delay'). The supervisor then stops the whole scope exactly as for any other fault. Slower
    resource telemetry keeps its own interval."""
    hz: int = 10
    ceiling: float = 92
    failures: int = 3
    max_gap_s: float = 0.5
    sensor: object = None                  # None: fresh_package_temp (looked up at run time)
    # optional sustained rules, on monotonic elapsed time (HMA final policy, owner-approved 30 Nov 2026):
    hold_c: float | None = None            # stop when readings stay >= hold_c continuously for hold_s
    hold_s: float = 1.0
    mean_c: float | None = None            # stop when the rolling mean_window_s mean stays >= mean_c for mean_s
    mean_s: float = 3.0
    mean_window_s: float = 1.0


class EmergencyMonitor(threading.Thread):
    def __init__(self, config, clock=time.monotonic):
        super().__init__(daemon=True, name='scene91-emergency')
        self.config, self.clock = config, clock
        self.fault = None
        self.tripped = threading.Event()
        self.halt = threading.Event()
        self.peak = None
        self.samples = 0
        self.max_gap = 0.0
        self.last = None
        self.reading_at_fault = None
        self.failed = 0
        self.hold_since = None
        self.mean_since = None
        self.window: collections.deque = collections.deque()
        self.above = {90: 0.0, 95: 0.0, 99: 0.0}   # seconds spent at or above each level (time accounting)
        self.last_value = None
        self.prev_valid = None
        # the monitor's own evidence (not a separate sampler): the last 2 s of readings and every reading >= 99 C
        self.recent: collections.deque = collections.deque(maxlen=max(1, int(2 * config.hz)))
        self.hot_readings: list = []
        self.fault_at = None
        self.started = None

    def _trip(self, reason, value=None):
        if self.fault is None:
            self.fault, self.reading_at_fault = reason, value
            self.fault_at = self.prev_valid if self.prev_valid is not None else self.last
        self.tripped.set()

    def check(self, now=None):
        """One reading; returns the fault (also used by the supervisor to detect a stalled monitor)."""
        now = self.clock() if now is None else now
        if self.last is not None:
            gap = now - self.last
            self.max_gap = max(self.max_gap, gap)
            if gap > self.config.max_gap_s:
                self._trip('emergency-sampling-delay', round(gap, 3))
        self.last = now
        try:
            value = (self.config.sensor or fresh_package_temp)()
        except (OSError, ValueError):
            value = None
        self.started = now if self.started is None else self.started
        self.recent.append((round(now - self.started, 3), value))
        if value is not None and isinstance(value, (int, float)) and value >= 99 and len(self.hot_readings) < 2000:
            self.hot_readings.append((round(now - self.started, 3), value))
        if value is None or not math.isfinite(value) or not 0 < value < 125:
            self.failed += 1
            if self.failed >= self.config.failures:
                self._trip('emergency-telemetry-loss', value)
            return self.fault
        self.failed = 0
        self.samples += 1
        self.peak = value if self.peak is None else max(self.peak, value)
        if self.last_value is not None and self.prev_valid is not None:
            dt = now - self.prev_valid
            for level in self.above:
                if self.last_value >= level:
                    self.above[level] += dt
        self.last_value, self.prev_valid = value, now
        if value >= self.config.ceiling:
            self._trip('overheat', value)
        c = self.config
        if c.hold_c is not None:                  # a failed read never resets this; only a valid lower reading does
            if value >= c.hold_c:
                self.hold_since = now if self.hold_since is None else self.hold_since
                if now - self.hold_since >= c.hold_s:
                    self._trip(f'overheat: >= {c.hold_c:g} C held for {c.hold_s:g} s', value)
            else:
                self.hold_since = None
        if c.mean_c is not None:
            self.window.append((now, value))
            while self.window and now - self.window[0][0] > c.mean_window_s:
                self.window.popleft()
            mean = sum(v for _, v in self.window) / len(self.window)
            if mean >= c.mean_c:
                self.mean_since = now if self.mean_since is None else self.mean_since
                if now - self.mean_since >= c.mean_s:
                    self._trip(f'sustained-heat: {c.mean_window_s:g} s mean >= {c.mean_c:g} C for {c.mean_s:g} s',
                               round(mean, 2))
            else:
                self.mean_since = None
        return self.fault

    def stalled(self, now=None):
        now = self.clock() if now is None else now
        return self.last is not None and now - self.last > self.config.max_gap_s

    def run(self):
        period = 1 / self.config.hz
        while not self.halt.is_set() and self.fault is None:
            self.check()
            self.halt.wait(period)

    def summary(self):
        return {'emergency_hz': self.config.hz, 'emergency_samples': self.samples, 'emergency_peak_c': self.peak,
                'emergency_max_gap_s': round(self.max_gap, 3), 'emergency_fault': self.fault,
                'emergency_reading_at_fault': self.reading_at_fault,
                'fault_at_s': (round(self.fault_at - self.started, 3)
                               if self.fault_at is not None and self.started is not None else None),
                'readings_before_fault': list(self.recent) if self.fault else None,
                'readings_ge_99': self.hot_readings,
                'seconds_at_or_above_c': {str(k): round(v, 2) for k, v in self.above.items()}}


def snapshot(group, staging):
    rss=swap=members=0
    for node in Path('/proc').glob('[0-9]*'):
        try:
            state, _, pgrp, *_ = (node/'stat').read_text().rsplit(')',1)[1].split()
            if int(pgrp)!=group or state=='Z':
                continue
            members+=1
            for line in (node/'status').read_text().splitlines():
                if line.startswith('VmRSS:'):
                    rss+=int(line.split()[1])*1024
                elif line.startswith('VmSwap:'):
                    swap+=int(line.split()[1])*1024
        except (FileNotFoundError,ProcessLookupError):
            continue
    disk=sum(f.stat().st_size for f in staging.iterdir() if f.is_file())
    throttle=0
    for f in Path('/sys/devices/system/cpu/cpu0/thermal_throttle').glob('package_throttle_count'):
        throttle=int(f.read_text())
    return Reading(package_temp(),rss,swap,disk,members,throttle)


@dataclass(frozen=True)
class Limits:
    address_space: int = 4*1024**3          # per process (RLIMIT_AS): an allocation beyond it fails in the worker
    file_size: int = 512*1024**2            # per file (RLIMIT_FSIZE): a larger write is stopped by SIGXFSZ
    cpu_seconds: int | None = None          # per process (RLIMIT_CPU); default 3 x the wall timeout
    cpus: int = 2                           # sched_setaffinity: at most this many logical CPUs
    nice: int = 10                          # below the live runner


PR_SET_PDEATHSIG=1


def _worker_setup(limits, cpu_seconds, parent):
    """Runs in the forked worker before exec (async-signal-safe enough for these few syscalls)."""
    import resource
    os.nice(limits.nice)
    resource.setrlimit(resource.RLIMIT_AS,(limits.address_space,limits.address_space))
    resource.setrlimit(resource.RLIMIT_FSIZE,(limits.file_size,limits.file_size))
    resource.setrlimit(resource.RLIMIT_CPU,(cpu_seconds,cpu_seconds+5))
    allowed=sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0,allowed[-limits.cpus:])
    if ctypes.CDLL(None,use_errno=True).prctl(PR_SET_PDEATHSIG,signal.SIGKILL,0,0,0):
        os._exit(70)
    if os.getppid()!=parent:              # the supervisor died before the death signal was armed
        os._exit(71)


def group_members(group):
    """Live (non-zombie) process ids in a process group, from /proc."""
    found=[]
    for node in Path('/proc').glob('[0-9]*'):
        try:
            state, _, pgrp, *_ = (node/'stat').read_text().rsplit(')',1)[1].split()
        except (FileNotFoundError,ProcessLookupError):
            continue
        if int(pgrp)==group and state!='Z':
            found.append(int(node.name))
    return found


class Policy:
    def __init__(self, overheat=95, sustained=90, sustained_samples=10, admission=75, throttle_rise=2):
        self.overheat, self.sustained, self.sustained_samples = overheat, sustained, sustained_samples
        self.admission, self.throttle_rise = admission, throttle_rise
        self.stale=0
        self.hot=0
        self.initial_throttle=None

    def reason(self, value):
        self.stale=self.stale+1 if value.temperature is None else 0
        self.hot=self.hot+1 if value.temperature is not None and value.temperature>=self.sustained else 0
        if self.initial_throttle is None:
            self.initial_throttle=value.throttle
        if value.temperature is not None and value.temperature>=self.overheat:
            return 'overheat'
        if self.stale>=2:
            return 'telemetry-loss'
        if value.rss>3*1024**3 or value.swap>256*1024**2 or value.disk>512*1024**2:
            return 'resource-breach'
        if self.throttle_rise is not None and value.throttle-self.initial_throttle>=self.throttle_rise:
            return 'thermal-throttling'
        if self.hot>=self.sustained_samples:
            return 'sustained-heat'
        return None


def signal_group(pid, sig):
    try:
        os.killpg(pid,sig)
    except ProcessLookupError:
        pass


def cooldown(temperature=package_temp, clock=time.monotonic, sleep=time.sleep, timeout=120, below=75, hold=30):
    """Require `hold` continuous seconds below `below` C (after a stopped workload, or between restricted scenes)."""
    started=clock()
    cool_since=None
    while clock()-started<timeout:
        value=temperature()
        now=clock()
        if value is None:
            raise RuntimeError('cooldown telemetry unavailable')
        if value>=below:
            cool_since=None
        elif cool_since is None:
            cool_since=now
        elif now-cool_since>=hold:
            return round(now-started,1)
        sleep(1)
    raise RuntimeError('thermal cooldown incomplete')


def _scope_reading(scope, staging, scratch):
    stats=scope.stats()
    disk=0
    for folder in (staging, scratch):
        if folder is not None:
            disk+=sum(f.stat().st_size for f in Path(folder).iterdir() if f.is_file())
    counters = Path('/sys/devices/system/cpu/cpu0/thermal_throttle')
    count = counters / 'package_throttle_count'
    throttle = int(count.read_text()) if count.is_file() else 0
    try:
        duration = int((counters / 'package_throttle_total_time_ms').read_text())
    except (OSError, ValueError):
        duration = None
    reading=Reading(package_temp(),stats['memory_current'],stats['swap_current'],disk,len(scope.procs()),throttle,duration)
    return reading,stats


def supervise(command, staging, measure=snapshot, temperature=None, interval=1, timeout=90, limits=Limits(),
              on_start=None, members=group_members, budget=containment.Budget(), policy=None, extra=None, scratch=None,
              on_scope=None, available=containment.available, emergency=None):
    """Return telemetry. Admission, missing containment and any fault fail closed; caller owns unpublished staging."""
    if os.name!='posix' or not Path('/proc/self/stat').exists():
        raise RuntimeError('Linux process-group telemetry unavailable')
    why=available()
    if why:
        raise containment.ContainmentUnavailable(f'kernel containment unavailable: {why}')
    policy=policy or Policy()
    temperature = temperature or package_temp
    start_temp=temperature()
    if start_temp is None or start_temp>=policy.admission:
        raise RuntimeError(f'thermal admission refused: {start_temp}')
    env=dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')
    cpu_seconds=limits.cpu_seconds or int(timeout*3)
    cpu_budget=budget.cpu_time_s or timeout*2.5
    scope=containment.Scope(budget)
    if on_scope:
        on_scope(scope.unit)
    parent=os.getpid()
    child=subprocess.Popen(scope.wrap(command,timeout+30),start_new_session=True,env=env,
                           preexec_fn=lambda: _worker_setup(limits,cpu_seconds,parent))
    started=time.monotonic()
    report=[]
    monitor=None
    real_measure=measure is snapshot
    if members is group_members:          # the scope's members once it exists; before that, the process group
        members=lambda pid: scope.procs() if scope.path is not None else group_members(pid)
    try:
        scope.attach(child.pid)
        if on_start:
            on_start(child.pid)
        if emergency is not None:
            monitor=EmergencyMonitor(emergency)
            if monitor.check() is not None:                 # a hot or unreadable sensor refuses before rendering starts
                raise RuntimeError(monitor.fault, report)
            monitor.start()
        while True:
            if real_measure:
                value,stats=_scope_reading(scope,staging,scratch)
            else:
                value,stats=measure(child.pid,staging),scope.stats()
            elapsed=time.monotonic()-started
            report.append({'seconds':round(elapsed,3),**value.__dict__,**stats,**(extra() if extra else {})})
            fault=policy.reason(value)
            if monitor is not None:
                report[-1].update(emergency_peak_c=monitor.peak, emergency_max_gap_s=round(monitor.max_gap,3))
                if monitor.fault or monitor.stalled():
                    fault=monitor.fault or 'emergency-sampling-delay'
                    if monitor.reading_at_fault is not None:
                        fault=f'{fault}: fast monitor read {monitor.reading_at_fault}'
            if stats['oom_kill']:
                fault='memory-limit: OOM kill inside the scope'
            elif stats['cpu_usec']>cpu_budget*1e6:
                fault='cpu-time-budget'
            if fault or elapsed>timeout:
                raise RuntimeError(fault or 'wall-timeout', report)
            if child.poll() is not None:
                if child.returncode or members(child.pid):
                    raise RuntimeError(f'worker failure (exit {child.returncode}) or leaked descendants',report)
                return {'start_c':start_temp,'samples':report,'elapsed_s':round(elapsed,3),'scope':scope.unit,
                        **({'emergency':monitor.summary()} if monitor else {}),
                        'limits':{**limits.__dict__,'cpu_seconds':cpu_seconds},
                        'budget':{**budget.__dict__,'cpu_time_s':cpu_budget,'runtime_max':budget.runtime_max or timeout+30}}
            if monitor is not None:
                monitor.tripped.wait(interval)             # wakes at once on an emergency
            else:
                time.sleep(interval)
    except BaseException as exc:
        stop_group(child,members,scope=scope)
        if monitor is not None and isinstance(exc, RuntimeError) and len(exc.args) == 2 and isinstance(exc.args[1], list):
            exc.args[1].append({'emergency': monitor.summary()})
        raise
    finally:
        if monitor is not None:
            monitor.halt.set()


def stop_group(child, members=group_members, grace=2, deadline=5, scope=None):
    """SIGTERM the group, then SIGKILL every process of the scope (cgroup.kill, which also reaches descendants in
    their own sessions) or, without a scope, of the group; then verify that nothing is left."""
    signal_group(child.pid,signal.SIGTERM)
    try:
        child.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    if scope is not None and scope.path is not None:
        scope.kill(deadline)
    signal_group(child.pid,signal.SIGKILL)
    child.wait()
    end=time.monotonic()+deadline
    while members(child.pid):
        if time.monotonic()>end:
            raise RuntimeError(f'process group {child.pid} survived termination: {members(child.pid)}')
        time.sleep(.02)
