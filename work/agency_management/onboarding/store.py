"""Versioned onboarding records on disk.

Layout (one folder per channel being designed; the device profile is shared by all of them):

    <data>/onboarding/device.json
    <data>/onboarding/evidence.json
    <data>/onboarding/channels/<slug>/{channel,answers,recommendation}.json
    <data>/onboarding/channels/<slug>/history/<record>.<timestamp>.json   # every previous version

Writes are atomic (temp file + replace) so a crash never leaves half a record, and every overwrite keeps the old
version, so a recommendation can always be traced back to the device scan and plan it was made from.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import TypeVar

from .catalog import Evidence
from .models import Answers, ChannelProfile, DeviceProfile, Recommendation, from_dict, to_dict

T = TypeVar('T')
AGENCY = Path(__file__).resolve().parents[1]
DEFAULT_DATA = AGENCY.parents[1] / 'outputs'


def slug(text: str) -> str:
    from sections.common import slug as make_slug
    return make_slug(text, separator='-', fallback='channel', trim_after_cut=True)


def _write(path: Path, data: dict, keep_history: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if keep_history and path.exists():
        stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        hist = path.parent / 'history' / f'{path.stem}.{stamp}.json'
        hist.parent.mkdir(exist_ok=True)
        hist.write_bytes(path.read_bytes())
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


class Store:
    def __init__(self, data_root: str | os.PathLike | None = None):
        self.root = Path(data_root or os.environ.get('FACTORY_DATA') or DEFAULT_DATA) / 'onboarding'

    # -- shared
    def read_json(self, name: str) -> dict | None:
        return _read(self.root / name)

    def write_json(self, name: str, data: dict) -> None:
        _write(self.root / name, data)

    @property
    def evidence(self) -> Evidence:
        return Evidence.load(self.root / 'evidence.json')

    def save_device(self, device: DeviceProfile) -> None:
        _write(self.root / 'device.json', to_dict(device))

    def device(self) -> DeviceProfile | None:
        data = _read(self.root / 'device.json')
        return from_dict(DeviceProfile, data) if data else None

    # -- per channel
    def channel_dir(self, key: str) -> Path:
        return self.root / 'channels' / slug(key)

    def channels(self) -> list[ChannelProfile]:
        base = self.root / 'channels'
        found = [_read(p / 'channel.json') for p in sorted(base.iterdir())] if base.exists() else []
        return [from_dict(ChannelProfile, d) for d in found if d]

    def save_channel(self, profile: ChannelProfile) -> str:
        profile.updated_at = dt.datetime.now().astimezone().isoformat(timespec='seconds')
        _write(self.channel_dir(profile.niche) / 'channel.json', to_dict(profile))
        return slug(profile.niche)

    def channel(self, key: str) -> ChannelProfile | None:
        data = _read(self.channel_dir(key) / 'channel.json')
        return from_dict(ChannelProfile, data) if data else None

    def save_answers(self, key: str, answers: Answers) -> None:
        _write(self.channel_dir(key) / 'answers.json', to_dict(answers))

    def answers(self, key: str) -> Answers:
        return from_dict(Answers, _read(self.channel_dir(key) / 'answers.json') or {})

    def save_recommendation(self, key: str, rec: Recommendation) -> None:
        _write(self.channel_dir(key) / 'recommendation.json', to_dict(rec))

    def recommendation(self, key: str) -> Recommendation | None:
        data = _read(self.channel_dir(key) / 'recommendation.json')
        return from_dict(Recommendation, data) if data else None

    def save_pitches(self, key: str, pitches: list) -> None:
        _write(self.channel_dir(key) / 'pitches.json', {'pitches': [p.to_dict() for p in pitches]})

    def pitches(self, key: str) -> list:
        from .pitch import Pitch, Shot
        data = _read(self.channel_dir(key) / 'pitches.json') or {}
        out = []
        for raw in data.get('pitches', []):
            raw = dict(raw)
            raw['shots'] = [Shot(**s) for s in raw.get('shots', [])]
            out.append(Pitch(**raw))
        return out

    def pilots(self, key: str) -> list[dict]:
        base = self.channel_dir(key) / 'pilots'
        found = [_read(p / 'pilot.json') for p in sorted(base.iterdir(), reverse=True)] if base.exists() else []
        return [d for d in found if d]

    def history(self, key: str) -> list[str]:
        h = self.channel_dir(key) / 'history'
        return sorted(p.name for p in h.glob('*.json')) if h.exists() else []
