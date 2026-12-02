"""Adaptive CPU-quota thermal policy for one aggregate render scope (opt-in; Phase 9 performance, 30 Nov 2026).

Ported from the lab controller that qualified 4-worker rendering for 5 minutes (outputs/phase9-performance/
adaptive_trial.py), with one correction: the end-of-run race. When a batch finishes, its scope closes; a quota
change issued in that last second finds the scope gone. That is benign ONLY when both are independently true:
the scope no longer exists AND the batch worker wrote its completion marker. Any other quota-control failure still
stops the workload ('quota-control-failed').

The base Policy keeps every existing stop: emergency overheat, telemetry loss, resource breach, sustained heat."""
from __future__ import annotations

import math
import subprocess
import time
from collections import deque
from pathlib import Path

from . import containment
from .supervisor import Policy

FLOOR = 50
EMERGENCY_CHOICES = (92,)          # the 95 C ceiling is not qualified on hardware


class AdaptivePolicy(Policy):
    def __init__(self, maximum, ceiling=92, *, initial=None, clock=time.monotonic, set_quota=None,
                 find=containment.find, done_marker: Path | None = None):
        if ceiling not in EMERGENCY_CHOICES:
            raise ValueError('unsupported emergency ceiling')
        super().__init__(overheat=ceiling, sustained=ceiling - 3, sustained_samples=4, admission=76, throttle_rise=None)
        self.maximum = maximum
        self.quota = maximum if initial is None else initial
        if not FLOOR <= self.quota <= maximum:
            raise ValueError('invalid initial quota')
        self.unit = None
        self.clock = clock
        self.set_quota = set_quota or self.change_scope
        self.find = find
        self.done_marker = done_marker
        self.recent: deque = deque(maxlen=8)
        self.last_throttle = None
        self.last_duration = None
        self.last_regulation = None
        self.floor_since = None
        self.regulation: deque = deque()
        self.changed = None
        self.events: list = []

    def change_scope(self, percent):
        scope = self.find(self.unit)
        if scope is None:
            raise RuntimeError('render scope disappeared')
        subprocess.run(['systemctl', '--user', 'set-property', '--runtime', f'{self.unit}.scope', f'CPUQuota={percent}%'],
                       check=True, timeout=0.75, capture_output=True)
        quota, period = map(int, (scope.path / 'cpu.max').read_text().split())
        if quota * 100 != period * percent:
            raise RuntimeError('kernel quota readback mismatch')

    def ended_normally(self):
        """Independent evidence that the workload completed and its scope closed normally."""
        return (self.done_marker is not None and self.done_marker.is_file()
                and self.find(self.unit) is None)

    def reason(self, sample):
        now = self.clock()
        temp = sample.temperature
        if temp is None or not math.isfinite(temp) or not 0 < temp < 125:
            return 'telemetry-loss'
        if temp >= self.overheat:
            return 'overheat'
        if self.recent and not 0 < now - self.recent[-1][0] < 2.5:
            return 'telemetry-delay'
        reason = super().reason(sample)
        if reason:
            return reason
        if self.last_throttle is not None and sample.throttle < self.last_throttle:
            return 'throttle-counter-reset'
        throttle_rise = self.last_throttle is not None and self.last_throttle < sample.throttle
        self.last_throttle = sample.throttle
        duration = getattr(sample, 'package_throttle_ms', None)
        delta_ms = 0
        if duration is not None and self.last_duration is not None:
            if duration < self.last_duration:
                return 'throttle-duration-counter-reset'
            delta_ms = duration - self.last_duration
        self.last_duration = duration
        if throttle_rise or delta_ms > 0:
            self.last_regulation = now
        if self.quota == FLOOR:
            if self.floor_since is None:
                self.floor_since = now
            self.regulation.append((now, throttle_rise, delta_ms))
            while self.regulation[0][0] <= now - 10:
                self.regulation.popleft()
            if now - self.floor_since >= 10 and (
                    sum(ms for _, _, ms in self.regulation) >= 2000
                    or (temp >= 80 and sum(active for _, active, _ in self.regulation) >= 7)):
                return 'sustained-regulation-at-minimum'
        else:
            self.floor_since = None
            self.regulation.clear()
        self.recent.append((now, temp))
        if self.changed is None:
            self.changed = now
        last = list(self.recent)
        rise = temp - last[-3][1] if len(last) >= 3 else 0
        mean = sum(t for _, t in last) / len(last)
        hot = temp >= self.overheat - 3 or (temp >= 85 and rise >= 4 and mean >= 80) or mean >= 83
        target = self.quota
        if throttle_rise or delta_ms >= 250 or (hot and now - self.changed >= 2):
            target = max(FLOOR, self.quota - max(10, self.quota // 8))
        elif (len(last) == 8 and now - self.changed >= 20 and max(t for _, t in last) <= 84 and mean <= 78 and rise <= 1
              and (self.last_regulation is None or now - self.last_regulation >= 20)):
            target = min(self.maximum, self.quota + min(25, max(10, self.quota // 8)))
        if target != self.quota:
            try:
                self.set_quota(target)
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
                if self.ended_normally():
                    self.events.append({'at': round(now, 3), 'scope_ended_after_completion': True,
                                        'requested': target, 'error': str(exc)})
                    return None
                self.events.append({'at': round(now, 3), 'error': str(exc), 'temp': temp, 'requested': target})
                return 'quota-control-failed'
            self.events.append({'at': round(now, 3), 'old': self.quota, 'new': target, 'temp': temp,
                                'package_throttle_delta_ms': delta_ms, 'rolling_mean_c': round(mean, 3), 'rise_c': rise,
                                'cause': 'thermal-counter' if throttle_rise or delta_ms >= 250 else
                                ('thermal-trend' if target < self.quota else 'recovery')})
            self.changed, self.quota = now, target
        return None
