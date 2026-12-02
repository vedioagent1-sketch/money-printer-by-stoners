"""Hardware-Managed Adaptive (HMA): opt-in production thermal and resource controller (owner authorization,
30 Nov 2026). Selected only by an explicit ParallelProfile with controller='hma'; SAFE / RESTRICTED are unchanged.

The hardware and firmware keep their own protection, untouched: Intel TCC at TjMax 100 C, HP DPTF passive 99 C /
critical 100 C, ACPI shutdown 128 C, thermald, all-core Turbo and the shipped power limits. No frequency caps.

Regulation (never terminates work): the signal is the 1 s mean of the fresh x86_pkg_temp sensor (supervisor.
fresh_package_temp; the coretemp hwmon value is cached for about 1 s) plus hardware package-throttle duty. The quota
moves in whole cores (100 % steps, 1..maximum/100) and the scope's CPU affinity follows it (distinct physical cores
first), because a quota alone limits average CPU time, not how many cores burst at once (measured: 1.0 CPU average
still held 95-96 C with 4 cores bursting). One core down when the 1 s mean is above 90 C or the hardware throttles
(at most every 3 s); one core up after 15 s with every 1 s mean <= 87 C and no throttling for 20 s. In-flight windows
always finish; admission of new windows follows the quota.

FINAL THERMAL POLICY (owner-approved 30 Nov 2026, "modified option B"; also docs/phase9/HMA_THERMAL_POLICY.md).
All conditions use the fresh 20 Hz sensor and monotonic elapsed time; critical readings are never averaged away.
* Regulation (reduces workload, never terminates): above an 85 C 1 s rolling mean, one core down (at most one step
  per second, never below one core); after stable 1 s means <= 82 C, one core up (progressive: a core count that
  overheated is not retried for 120 s).
* Brief excursion: any fresh reading >= 99 C immediately removes one core (at most one step per 2 s) and suspends the
  admission of new windows (in-flight windows finish) until no reading >= 99 C for 5 s and the 1 s mean <= 85 C.
* Emergency stop (whole scope, completed work stays cached), by the supervisor's independent 20 Hz monitor:
  - readings >= 99 C continuously for at least 1 s;
  - the 1 s rolling mean >= 95 C continuously for 3 s;
  - any single reading >= 100 C (independent instantaneous stop).
* Also emergency: coretemp critical alarm; hardware throttling > 20 % for 10 s at the one-core floor; NVMe >= 75 C,
  PCH >= 100 C, board sensor SEN2 >= 75 C; fresh-sensor loss or sampling gap; memory, swap, tasks and every
  containment limit.

Admission (continuous production, no mandatory cooldown): the measured fresh 1 s mean picks the starting workload -
2 cores below 70 C, 1 core from 70 C - and a start waits (measured, adaptive, no fixed period) only while the mean is
at or above 90 C."""
from __future__ import annotations

import math
import os
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from . import containment
from .supervisor import Emergency, Limits, Policy, fresh_package_temp, supervise

FLOOR = 100
INSTANT_STOP_C = 100            # any single fresh reading
HOLD_STOP_C = 99                # continuously, for HOLD_STOP_S
HOLD_STOP_S = 1.0
EXCURSION_C = 99                # a brief reading here: immediate core reduction + admission hold
EXCURSION_STEP_S = 2.0
HOLD_RELEASE_S = 5.0
SUSTAINED_STOP_C = 95           # 1 s rolling mean, continuously, for SUSTAINED_STOP_S
SUSTAINED_STOP_S = 3.0
DOWN_STEP_S = 1.0               # regulation: at most one core down per second while the mean is above 90 C
RETRY_AFTER_S = 120.0           # a core count that overheated is not retried for this long (progressive recovery)
REGULATE_ABOVE_C = 85            # owner decision 30 Nov 2026 (option A): was 90
RECOVER_AT_C = 82                # was 87
COMPONENT_LIMITS = (('nvme_c', 75), ('pch_c', 100), ('sen2_c', 75))
CORE_ORDER = (0, 1, 2, 3, 4, 5, 6, 7)        # distinct physical cores first, then their SMT siblings
CPU = Path('/sys/devices/system/cpu')


# ---------------------------------------------------------------- sensors (read-only sysfs)
def _zone(kind, root=Path('/sys/class/thermal')):
    for z in root.glob('thermal_zone*'):
        try:
            if (z / 'type').read_text().strip() == kind:
                return int((z / 'temp').read_text()) / 1000
        except (OSError, ValueError):
            continue
    return None


def _hwmon(name, root=Path('/sys/class/hwmon')):
    for h in root.glob('hwmon*'):
        try:
            if (h / 'name').read_text().strip() == name:
                return int((h / 'temp1_input').read_text()) / 1000
        except (OSError, ValueError):
            continue
    return None


def components():
    return {'nvme_c': _hwmon('nvme'), 'pch_c': _zone('pch_cannonlake'), 'sen2_c': _zone('SEN2'), 'sen1_c': _zone('SEN1')}


def critical_alarm(root=Path('/sys/class/hwmon')):
    for h in root.glob('hwmon*'):
        try:
            if (h / 'name').read_text().strip() == 'coretemp':
                return any(int(f.read_text()) for f in h.glob('temp*_crit_alarm'))
        except (OSError, ValueError):
            continue
    return False


def package_throttle_ms():
    try:
        return int((CPU / 'cpu0/thermal_throttle/package_throttle_total_time_ms').read_text())
    except (OSError, ValueError):
        return None


def cpus_for(percent):
    """Logical CPUs for a quota: one per 100 %, distinct physical cores first, limited to this machine's CPUs."""
    available = [c for c in CORE_ORDER if c in os.sched_getaffinity(0)] or sorted(os.sched_getaffinity(0))
    return set(available[:max(1, min(len(available), math.ceil(percent / 100)))])


def pin_scope(path, cpus):
    """Affinity for every thread in the scope subtree (own processes, no root); returns how many were set."""
    n = 0
    for threads in Path(path).rglob('cgroup.threads'):
        try:
            tids = threads.read_text().split()
        except OSError:
            continue
        for tid in tids:
            try:
                os.sched_setaffinity(int(tid), cpus)
                n += 1
            except (ProcessLookupError, PermissionError, OSError):
                continue
    return n


class FreshSampler(threading.Thread):
    """Fresh package temperature at `hz` (default 20) into a short history; started after the worker fork."""

    def __init__(self, sensor=None, hz=20, clock=time.monotonic, on_reading=None):
        super().__init__(daemon=True, name='hma-sampler')
        self.sensor, self.period, self.clock, self.on_reading = sensor, 1 / hz, clock, on_reading
        self.readings: deque = deque(maxlen=hz * 15)
        self.failures = 0
        self.last = None
        self.halt = threading.Event()

    def read(self):
        try:
            return (self.sensor or fresh_package_temp)()
        except (OSError, ValueError):
            return None

    def run(self):
        while not self.halt.is_set():
            now, v = self.clock(), self.read()
            if v is None or not math.isfinite(v) or not 0 < v < 125:
                self.failures += 1
            else:
                self.failures = 0
                self.readings.append((now, v))
                if self.on_reading:
                    self.on_reading(now, v)
            self.last = now
            self.halt.wait(self.period)

    def mean(self, now, span=1.0):
        vals = [v for t, v in self.readings if now - t <= span]
        return sum(vals) / len(vals) if vals else None

    def peak(self, now, span=1.0):
        return max((v for t, v in self.readings if now - t <= span), default=None)


# ---------------------------------------------------------------- policy
class HardwareManagedPolicy(Policy):
    def __init__(self, maximum=400, initial=200, *, done_marker=None, clock=time.monotonic, sampler=None,
                 set_quota=None, find=containment.find, read_components=components, read_alarm=critical_alarm,
                 read_throttle=package_throttle_ms, pin=pin_scope, start_sampler=True, hold_file=None, guard=None):
        # base Policy keeps telemetry-loss (missing slow readings) and resource-breach; its single-reading
        # temperature rules are replaced by the fresh-sensor rules here and the supervisor's 99 C monitor
        # admission is decided by admit() on the fresh 1 s mean before the scope starts (not on one cached reading)
        super().__init__(overheat=math.inf, sustained=math.inf, sustained_samples=10**9, admission=math.inf,
                         throttle_rise=None)
        if maximum % 100 or initial % 100 or not FLOOR <= initial <= maximum:
            raise ValueError('HMA quotas are whole cores (multiples of 100 %)')
        self.maximum, self.quota = maximum, initial
        self.done_marker, self.clock, self.find, self.pin = done_marker, clock, find, pin
        self.sampler = sampler or FreshSampler(clock=clock, on_reading=self.reading)
        self.hold_file = Path(hold_file) if hold_file else None
        self.guard = guard                      # operating prerequisite, re-checked every second (production)
        self.hold_until = None
        self.last_excursion_cut = None
        self.hot_since = None
        self.ceiling = maximum                  # highest core count currently allowed by recovery
        self.ceiling_until = None
        self.lock = threading.RLock()
        self.start_sampler = start_sampler
        self.set_quota = set_quota or self.change_scope
        self.read_components, self.read_alarm, self.read_throttle = read_components, read_alarm, read_throttle
        self.unit = None
        self.means: deque = deque(maxlen=60)
        self.throttle: deque = deque(maxlen=30)
        self.changed = None
        self.last_regulation = None
        self.floor_since = None
        self.pinned = None
        self.pinned_threads = 0
        self.events: list = []
        self.state: dict = {}

    def change_scope(self, percent):
        scope = self.find(self.unit)
        if scope is None:
            raise RuntimeError('render scope disappeared')
        subprocess.run(['systemctl', '--user', 'set-property', '--runtime', f'{self.unit}.scope', f'CPUQuota={percent}%'],
                       check=True, timeout=0.75, capture_output=True)
        quota, period = map(int, (scope.path / 'cpu.max').read_text().split())
        if quota * 100 != period * percent:
            raise RuntimeError('kernel quota readback mismatch')
        self.pinned = sorted(cpus_for(percent))
        self.pinned_threads = self.pin(scope.path, set(self.pinned))

    def ended_normally(self):
        return self.done_marker is not None and self.done_marker.is_file() and self.find(self.unit) is None

    def _duty(self, now, span):
        pts = [(t, ms) for t, ms in self.throttle if now - t <= span + 0.5]
        if len(pts) < 2 or pts[-1][0] <= pts[0][0]:
            return 0.0
        return (pts[-1][1] - pts[0][1]) / ((pts[-1][0] - pts[0][0]) * 1000)

    def _hold(self, on):
        if self.hold_file is not None:
            if on:
                self.hold_file.touch()
            else:
                self.hold_file.unlink(missing_ok=True)

    def reading(self, now, value):
        """Every fresh reading (sampler thread, 20 Hz): a brief excursion >= 99 C reduces the workload at once and
        holds the admission of new windows."""
        if value < EXCURSION_C:
            return
        with self.lock:
            self.hold_until = now + HOLD_RELEASE_S
            self._hold(True)
            if self.unit is None or self.quota <= FLOOR:
                return
            if self.last_excursion_cut is not None and now - self.last_excursion_cut < EXCURSION_STEP_S:
                return
            self.last_excursion_cut = now
            self._remember_overheat(now, self.quota)
            self._change(now, self.quota - 100, 'excursion-99', value)

    def _remember_overheat(self, now, quota):
        """The core count `quota` overheated: recovery may not return to it for RETRY_AFTER_S."""
        self.ceiling = max(FLOOR, quota - 100)
        self.ceiling_until = now + RETRY_AFTER_S

    def _change(self, now, target, cause, temp):
        try:
            self.set_quota(target)
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
            self.events.append({'at': round(now, 3), 'error': str(exc), 'requested': target, 'cause': cause})
            return False
        self.events.append({'at': round(now, 3), 'old': self.quota, 'new': target, 'temp_c': round(temp, 2),
                            'cause': cause})
        self.changed, self.quota = now, target
        return True

    def _keep_pinned(self):
        if self.unit is None:
            return
        scope = self.find(self.unit)
        if scope is None:
            return
        if self.pinned is None:
            self.pinned = sorted(cpus_for(self.quota))
        self.pinned_threads = self.pin(scope.path, set(self.pinned))     # windows started since the last sample

    def reason(self, sample):
        if self.start_sampler and not self.sampler.is_alive() and not self.sampler.halt.is_set():
            self.sampler.start()                    # after the worker fork: no thread exists at preexec time
            time.sleep(0.1)
        now = self.clock()
        self._keep_pinned()
        base = super().reason(sample)
        if base:
            return base
        if self.guard is not None:
            problem = self.guard()
            if problem:
                return f'prerequisite-changed: {problem}'
        if self.sampler.failures >= 3 or (self.sampler.last is not None and now - self.sampler.last > 0.5):
            return 'telemetry-loss: fresh sensor'
        mean = self.sampler.mean(now)
        if mean is None:
            return 'telemetry-loss: fresh sensor'
        self.means.append((now, mean))
        ms = self.read_throttle()
        if ms is not None:
            self.throttle.append((now, ms))
        duty5, duty10 = self._duty(now, 5), self._duty(now, 10)
        comp = self.read_components()
        self.state = {'mean_c': round(mean, 2), 'peak_1s_c': self.sampler.peak(now), 'quota': self.quota,
                      'cpus': self.pinned, 'pinned_threads': self.pinned_threads,
                      'throttle_duty_5s': round(duty5, 4), 'throttle_duty_10s': round(duty10, 4), **comp}
        peak = self.sampler.peak(now)
        if peak is not None and peak >= INSTANT_STOP_C:            # backstop; the 20 Hz monitor acts first
            return f'overheat: fresh reading {peak} C'
        if mean >= SUSTAINED_STOP_C:                                # backstop on monotonic elapsed time
            self.hot_since = now if self.hot_since is None else self.hot_since
            if now - self.hot_since >= SUSTAINED_STOP_S:
                return f'sustained-heat: 1 s mean >= {SUSTAINED_STOP_C} C for {SUSTAINED_STOP_S:g} s'
        else:
            self.hot_since = None
        if self.read_alarm():
            return 'cpu-critical-alarm'
        for key, limit in COMPONENT_LIMITS:
            if comp.get(key) is not None and comp[key] >= limit:
                return f'component-heat: {key}={comp[key]}'
        if duty5 > 0:
            self.last_regulation = now
        if self.quota == FLOOR:
            self.floor_since = self.floor_since or now
            if now - self.floor_since >= 10 and duty10 > 0.20:
                return 'cooling-inadequate: throttling > 20 % at the one-core floor'
        else:
            self.floor_since = None
        with self.lock:
            held = self.hold_until is not None
            if held and now >= self.hold_until and mean <= REGULATE_ABOVE_C:
                self.hold_until = None
                self._hold(False)
                held = False
            self.state['admission_hold'] = held
            self.changed = self.changed or now
            target = self.quota
            if self.ceiling_until is not None and now >= self.ceiling_until:
                self.ceiling, self.ceiling_until = self.maximum, None
            if (mean > REGULATE_ABOVE_C or duty5 > 0.05) and now - self.changed >= DOWN_STEP_S:
                if self.quota > FLOOR:
                    self._remember_overheat(now, self.quota)
                target = max(FLOOR, self.quota - 100)
            elif (not held and now - self.changed >= 15 and self.quota < self.ceiling
                  and all(m <= RECOVER_AT_C for t, m in self.means if now - t <= 15)
                  and (self.last_regulation is None or now - self.last_regulation >= 20)):
                target = min(self.maximum, self.quota + 100)
            cause = 'regulate-down' if target < self.quota else 'recover'
            if target != self.quota and not self._change(now, target, cause, mean):
                if self.ended_normally():
                    self.events.append({'at': round(now, 3), 'scope_ended_after_completion': True})
                    return None
                return 'quota-control-failed'
        return None

    def close(self):
        self.sampler.halt.set()


# ---------------------------------------------------------------- admission and contained stages
def measured_mean(sensor=None, seconds=1.0, hz=20):
    vals = []
    for _ in range(int(seconds * hz)):
        v = (sensor or fresh_package_temp)()
        if v is not None and math.isfinite(v) and 0 < v < 125:
            vals.append(v)
        time.sleep(1 / hz)
    if not vals:
        raise RuntimeError('fresh sensor unavailable before admission')
    return sum(vals) / len(vals)


def admit(maximum=400, sensor=None, limit_s=900, clock=time.monotonic, sleep=time.sleep):
    """Starting quota from the measured fresh 1 s mean (no fixed cooldown): 2 cores below 70 C, 1 core from 70 C.
    Above the 85 C regulation point the start waits, re-measuring every second, until the mean is at or below it
    (the controller would remove that load immediately anyway). Returns (quota, mean_c, waited_s)."""
    start = clock()
    while True:
        mean = measured_mean(sensor)
        if mean <= REGULATE_ABOVE_C:
            cores = 2 if mean < 70 else 1
            return min(maximum, cores * 100), round(mean, 2), round(clock() - start, 1)
        if clock() - start > limit_s:
            raise RuntimeError(f'HMA admission: 1 s mean {mean:.1f} C stayed above {REGULATE_ABOVE_C} C for {limit_s} s')
        sleep(1)


def emergency_config(profile):
    """The supervisor's independent 20 Hz emergency monitor for HMA: >= 100 C instantly; >= 99 C held 1 s; 1 s mean
    >= 95 C held 3 s; sensor loss or sampling gap."""
    return Emergency(hz=profile.emergency_hz, ceiling=INSTANT_STOP_C, hold_c=HOLD_STOP_C, hold_s=HOLD_STOP_S,
                     mean_c=SUSTAINED_STOP_C, mean_s=SUSTAINED_STOP_S, mean_window_s=1.0)


def run_stage(command, staging, profile, timeout=900, extra=None, on_scope=None, done_marker=None):
    """Run one computationally expensive stage (assembly, phone copy, soundtrack, verification) under the same HMA
    controller and budget as rendering: own supervised scope, adaptive cores, 99 C monitor, sustained and component
    stops. `done_marker`: a file the stage writes atomically on success; it lets the controller tell a scope that
    closed because the stage finished from a real quota-control failure (end-of-run race). Returns (telemetry, policy)."""
    import dataclasses
    initial, mean, waited = admit(profile.max_quota)
    policy = HardwareManagedPolicy(profile.max_quota, initial, done_marker=Path(done_marker) if done_marker else None,
                                   guard=profile.guard)
    budget = dataclasses.replace(profile.budget, cpu_quota_percent=initial)

    def scope(unit):
        policy.unit = unit
        if on_scope:
            on_scope(unit)
    try:
        telemetry = supervise(command, Path(staging), timeout=timeout, budget=budget, policy=policy,
                              limits=Limits(cpus=8, cpu_seconds=int(timeout * profile.max_quota / 100)),
                              on_scope=scope, emergency=emergency_config(profile),
                              **({'extra': extra} if extra else {}))
    finally:
        policy.close()
    telemetry['admission'] = {'initial_quota': initial, 'mean_c': mean, 'waited_s': waited}
    telemetry['quota_events'] = policy.events
    return telemetry, policy
