"""Opt-in rendering profiles (Phase 9.1, 28 Nov 2026). The owner approved the *restricted* profile for isolated
qualification only. Nothing selects it by default: ``run.render(..., profile=None)`` keeps the qualified default
behaviour, and no production code path imports this module.

Restricted profile (owner-approved values):
* one CPU core equivalent of aggregate bandwidth (cpu.max 100%) in the existing containment scope;
* the existing 1 GiB aggregate memory budget, no swap, 32 tasks, tmpfs scratch charged to the scope;
* one restricted scene render at a time for this user (an exclusive lock in the user's runtime directory);
* stop at 85 C; stop after 10 s (10 one-second samples) at or above 80 C;
* before every scene: 30 continuous seconds below 60 C (admission below 60 C);
* a scene sequence stops - no further scenes - once any scene peaked at or above 80 C."""
from dataclasses import dataclass, field, replace

from .containment import Budget


@dataclass(frozen=True)
class Profile:
    name: str
    budget: Budget
    policy: dict = field(default_factory=dict)            # supervisor.Policy keyword arguments
    cooldown_below: float = 60.0
    cooldown_hold: float = 30.0
    cooldown_timeout: float = 900.0
    escalation_stop_c: float = 80.0
    exclusive: bool = True


RESTRICTED = Profile(
    name='restricted',
    budget=Budget(memory_max=1024**3, swap_max=0, cpu_quota_percent=100, cpu_weight=20, tasks_max=32),
    policy={'overheat': 85, 'sustained': 80, 'sustained_samples': 10, 'admission': 60},
)


def restricted(**changes):
    """The restricted profile, optionally adjusted (tests, qualification harness). Values are never loosened silently:
    every field must be passed explicitly."""
    return replace(RESTRICTED, **changes)


# Phase 9.2 (28 Nov 2026): on this laptop a single core at full turbo spikes the package from ~53 C to 76-81 C within
# 5-13 s (background browser load on another core), tripping the 80 C escalation stop even for short segments. Lower
# instantaneous power is the only lever within authority, so this variant halves the CPU bandwidth. It is strictly
# tighter than the approved profile (every other value identical) and never selected by default.
RESTRICTED_COOL = replace(RESTRICTED, name='restricted-cool',
                          budget=replace(RESTRICTED.budget, cpu_quota_percent=50))
