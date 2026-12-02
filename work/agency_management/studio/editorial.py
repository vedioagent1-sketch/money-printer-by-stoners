"""Editorial hold: a video whose checks found a real problem is held before release - unless the owner releases
that exact export.

Applies to channels set up through Setup (their plan's ``editorial_hold``, on by default). The original installation,
which has no chosen plan, is not affected. A hold is cleared by a corrected render that passes review, or by the
owner's override recorded against the export's fingerprint: re-rendering creates a new export, and the old override
no longer applies to it.

    python -m studio release <video> --override "reason"     (records the owner's decision for the current export)
"""
from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

from . import release
from .state import read_json, write_json

OVERRIDE = 'editorial_override.json'


def active_plan_requires_hold(data_root: Path) -> bool:
    onb = Path(data_root) / 'onboarding'
    key = (read_json(onb / 'active.json') or {}).get('key')
    if not key:
        return False                                  # original installation: unchanged behaviour
    plan = read_json(onb / 'channels' / key / 'channel.json') or {}
    return bool(plan.get('editorial_hold', True))


def problems(folder: Path, pipeline_ids: set[str]) -> list[str]:
    """What the checks left unresolved in the FINAL state of this video."""
    out = []
    if 'opening' in pipeline_ids:
        opening = read_json(folder / 'opening.json') or {}
        if opening.get('ok') is False:
            out.append('opening not proven: ' + str(opening.get('note') or 'the first picture does not show the first line')[:160])
    if 'review' in pipeline_ids:
        rounds = read_json(folder / 'review.json') or []
        last = rounds[-1] if isinstance(rounds, list) and rounds else {}
        high = [d for d in last.get('defects') or [] if d.get('severity') == 'high']
        if high:
            out.append(f'{len(high)} serious picture problem(s) left after review, first: {str(high[0].get("note", ""))[:140]}')
    return out


def _sha256(video: Path) -> str:
    with video.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def overridden(folder: Path, video: Path) -> bool:
    """The owner's decision counts only for the exact export it was made for (full SHA-256). A decision recorded
    before full fingerprints existed no longer counts: the owner decides again for the current export."""
    o = read_json(folder / OVERRIDE) or {}
    return bool(o.get('video_sha256')) and video.is_file() and o['video_sha256'] == _sha256(video)


def override(folder: Path, video: Path, reason: str) -> dict:
    if not reason.strip():
        raise ValueError('say why this video may be released despite its problems')
    rec = {'fingerprint': release.fingerprint(video), 'video_sha256': _sha256(video),
           'reason': reason.strip()[:300], 'at': release.now()}
    previous = read_json(folder / OVERRIDE) or {}
    if 'script_authorization' in previous:
        rec['script_authorization'] = previous['script_authorization']
    write_json(folder / OVERRIDE, rec)
    return rec


def hold_reason(folder: Path, video: Path, pipeline_ids: set[str], data_root: Path) -> str | None:
    """None = may be released. Otherwise the reason it is held (shown on the dashboard)."""
    if not active_plan_requires_hold(data_root):
        return None
    found = problems(folder, pipeline_ids)
    launch = read_json(Path(data_root) / 'onboarding' / 'launch.json') or {}
    active = read_json(Path(data_root) / 'onboarding' / 'active.json') or {}
    if launch.get('approved') and launch.get('key') == active.get('key'):
        try:
            first_week = dt.datetime.now() < dt.datetime.fromisoformat(launch['at']) + dt.timedelta(days=7)
        except (KeyError, ValueError, TypeError):
            first_week = True
        if first_week:
            found.append('first week: owner approval required for this export')
    if not found or overridden(folder, video):
        return None
    return 'editorial hold - ' + '; '.join(found) + ' (fix and re-render, or: python -m studio release <video> --override "why")'
