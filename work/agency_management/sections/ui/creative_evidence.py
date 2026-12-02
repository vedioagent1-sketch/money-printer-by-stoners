"""documentary_v2 evidence for the dashboard (Phase 8.8): read-only, from the files the steps wrote - no check or AI
call runs on a request, no file path or secret is returned. Shows current vs stale vs missing evidence."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def summary(folder: Path) -> dict[str, Any] | None:
    snap = _read(folder / 'creative_profile.json')
    if not snap:
        return None                                   # legacy video: nothing new is shown
    from sections.review import creative_v2
    qc = _read(folder / creative_v2.FILE)
    video = folder / 'video.mp4'
    if not qc:
        state = 'missing'
    elif not video.is_file() or qc.get('video_sha256') != creative_v2.sha_file(video):
        state = 'stale'
    else:
        now = creative_v2.fingerprints(folder)
        state = 'stale' if any(now.get(k) != v for k, v in (qc.get('inputs') or {}).items()) else 'current'
    sc = qc.get('score') or {}
    review = None
    if qc:
        review = {'state': state, 'decision': sc.get('decision'), 'total': sc.get('total'), 'pass_mark': sc.get('pass_mark'),
                  'ratings': sc.get('ratings'), 'unverified': sc.get('unverified') or [], 'hard_failures': sc.get('hard_failures') or [],
                  'listening': sc.get('listening'), 'created_at': qc.get('created_at'),
                  'reviewer': (qc.get('reviewer') or {}).get('independence'),
                  'defects': [{k: d.get(k) for k in ('id', 'start', 'end', 'shot_id', 'beat_id', 'severity', 'root_cause', 'what', 'fix_hint')}
                              for d in (qc.get('review') or {}).get('defects') or []],
                  'repair_plan': qc.get('repair_plan')}
    listen: list[dict[str, Any]] = []
    if (folder / 'narration_manifest.json').exists():
        from studio.listen import pending
        listen = [{k: i[k] for k in ('segment', 'term', 'severity', 'heard_by_asr', 'from', 'to')} for i in pending(folder)]
    loc = _read(folder / 'localization.json')
    tl = _read(folder / 'timeline_v2.json')
    perf = _read(folder / 'performance.json')
    return {'profile': {'id': snap.get('profile_id'), 'revision': snap.get('profile_revision'), 'locale': snap.get('locale')},
            'review': review or {'state': 'missing'},
            'listening': listen,
            'timeline': {'metrics': tl.get('metrics'), 'exceptions': tl.get('exceptions') or []} if tl else None,
            'localization': {'map': loc.get('map') or [], 'hook': loc.get('hook_text'), 'new_facts': loc.get('new_facts') or []} if loc else None,
            'performance': {'render': perf.get('render'), 'voice_wall_seconds': (perf.get('voice') or {}).get('voice_stage_wall_seconds'),
                            'voice_segments_from_cache': (perf.get('voice') or {}).get('segments_from_cache'),
                            'ai': perf.get('ai')} if perf else None}
