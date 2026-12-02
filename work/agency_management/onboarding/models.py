"""Typed records shared by the onboarding flow, the dashboard and (later) the writer.

Every record is a plain dataclass that round-trips through JSON (``to_dict`` / ``from_dict``) and carries a
``schema`` version so a newer release can migrate files written by an older one. Nothing here touches the disk,
the network or an AI model: these are the nouns of the system, kept free of side effects so they are easy to test.
"""
from __future__ import annotations

import dataclasses
import datetime as _dt
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, TypeVar

SCHEMA = 1

T = TypeVar('T')


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec='seconds')


class Label(str, Enum):
    """The four honest answers to "can this installation make that kind of video?"."""

    WORKS_HERE = 'works_here'            # requirements met AND a finished sample proves it on this machine
    WORTH_TESTING = 'worth_testing'      # requirements met, but nothing has been produced here yet
    ONLINE_WITH_LIMITS = 'online_limits'  # possible only through a hosted service with quotas or queues
    MISSING = 'missing'                  # needs something this installation does not have

    @property
    def title(self) -> str:
        return {'works_here': 'Works here', 'worth_testing': 'Worth testing',
                'online_limits': 'Online with limits', 'missing': "Needs something you don't have"}[self.value]


# ----------------------------------------------------------------------------------------------- device profile
@dataclass
class Check:
    """One detected fact about the machine. ``ok`` is None when the fact is informational, not a requirement."""

    id: str
    name: str
    ok: bool | None
    detail: str = ''
    value: Any = None


@dataclass
class DeviceProfile:
    os: str
    cpu: str
    cores: int | None
    threads: int | None
    ram_gb: float | None
    gpus: list[str]
    cuda: bool
    disk_free_gb: float | None
    disk_path: str
    checks: list[Check] = field(default_factory=list)
    scanned_at: str = field(default_factory=now_iso)
    schema: int = SCHEMA

    def has(self, check_id: str) -> bool:
        return any(c.id == check_id and c.ok for c in self.checks)

    def check(self, check_id: str) -> Check | None:
        return next((c for c in self.checks if c.id == check_id), None)


# ---------------------------------------------------------------------------------------------- channel profile
@dataclass
class Series:
    """A recurring episode type, e.g. "One object, one decision" for a space-history channel."""

    name: str
    promise: str
    format: str = 'short'                 # short | long
    example: str = ''
    recipe_id: str = ''


@dataclass
class ChannelProfile:
    """Everything the factory needs to know about the channel it writes for. Replaces the hard-coded brief rules."""

    niche: str
    name: str = ''
    audience: str = ''
    promise: str = ''
    tone: str = ''
    languages: list[str] = field(default_factory=lambda: ['en'])
    series: list[Series] = field(default_factory=list)
    visual_sources: list[str] = field(default_factory=list)   # archive | stock | owner_footage | screen | film | ai_image | diagram
    shorts_per_day: int = 1
    long_per_week: int = 0
    rules: list[str] = field(default_factory=list)             # editorial rules specific to this channel
    editorial_hold: bool = True        # hold a video whose opening failed or that keeps a serious picture problem
    assumptions: list[str] = field(default_factory=list)       # what the planner guessed - shown so the owner can edit it
    schema: int = SCHEMA
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)


# ------------------------------------------------------------------------------------------ owner's preferences
@dataclass
class Answers:
    """The few questions that actually change the plan. ``None`` means "recommend it for me"."""

    owner_footage: bool | None = None       # can the owner supply their own recordings?
    priority: str | None = None             # quality | frequency
    online_tools: bool | None = None        # may free online tools (with quotas) be used?
    hours_per_day: float | None = None      # hours the machine may spend producing each day
    existing_channel: bool | None = None
    language: str | None = None
    footage_dir: str | None = None          # a folder of the owner's own recordings (owner-footage formats)


# ------------------------------------------------------------------------------------------- recommendation
@dataclass
class FormatOption:
    id: str
    name: str
    label: Label
    score: float
    reasons: list[str]
    limits: list[str]
    minutes_per_video: tuple[int, int] | None
    per_day_capacity: int | None
    evidence: str | None = None             # path to the sample that earned "Works here"


@dataclass
class Recommendation:
    niche: str
    start_with: str                         # FormatOption.id
    why: str
    options: list[FormatOption]
    cannot_promise: list[str]
    made_at: str = field(default_factory=now_iso)
    schema: int = SCHEMA


# ------------------------------------------------------------------------------------------------ (de)serialise
def to_dict(obj: Any) -> Any:
    """Dataclass -> JSON-ready dict (enums become their value, tuples become lists)."""
    if dataclasses.is_dataclass(obj):
        return {f.name: to_dict(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (list, tuple)):
        return [to_dict(x) for x in obj]
    if isinstance(obj, dict):
        return {k: to_dict(v) for k, v in obj.items()}
    return obj


def from_dict(cls: type[T], data: dict) -> T:
    """Build ``cls`` from a dict, ignoring unknown keys (forward compatible) and rebuilding nested records."""
    nested = {'checks': Check, 'series': Series, 'options': FormatOption}
    kwargs = {}
    names = {f.name: f for f in dataclasses.fields(cls)}
    for key, value in (data or {}).items():
        if key not in names:
            continue
        if key in nested and isinstance(value, list):
            value = [from_dict(nested[key], v) if isinstance(v, dict) else v for v in value]
        elif key == 'label':
            value = Label(value)
        elif key == 'minutes_per_video' and value is not None:
            value = tuple(value)
        kwargs[key] = value
    return cls(**kwargs)
