"""performance.json (Phase 8.8): measured cost of one documentary_v2 video, assembled from what each step recorded -
never estimated. Engine stage times (active / waiting), voice synthesis and repairs, alignment, render, creative
review, cache hits, AI calls (manual relay answers counted separately from unattended calls). Memory in MB (MiB,
ru_maxrss/1024); disk in decimal GB."""
import json
from pathlib import Path

from .state import read_json, write_json


def build(folder: Path, studio_dir: Path | None = None) -> dict:
    folder = Path(folder)
    st = read_json(folder / 'state.json') or {}
    stages = {sid: {k: cur.get(k) for k in ('status', 'attempts', 'active_s', 'wait_reason', 'started', 'ended', 'error')
                    if cur.get(k) is not None}
              for sid, cur in (st.get('stages') or {}).items()}
    man = read_json(folder / 'narration_manifest.json') or {}
    rep = read_json(folder / 'voice_report.json') or {}
    align = read_json(folder / 'alignment.json') or {}
    tl = read_json(folder / 'timeline_v2.json') or {}
    cq = read_json(folder / 'creative_qc.json') or {}
    repairs = read_json(folder / 'creative_repairs.json') or {}
    segs = man.get('segments') or []
    voice = {**(man.get('performance') or {}),
             'segments_from_cache': sum(1 for s in segs if s.get('cache_hit')), 'segments_synthesized': sum(1 for s in segs if not s.get('cache_hit')),
             'first_pass': rep.get('first_pass'), 'repair_rounds': rep.get('repair_rounds'),
             'voice_stage_wall_seconds': rep.get('wall_seconds'), 'peak_rss_mb': rep.get('peak_rss_mb') or (man.get('performance') or {}).get('peak_rss_mb')}
    calls = []
    if studio_dir and (Path(studio_dir) / 'usage.jsonl').exists():
        for line in (Path(studio_dir) / 'usage.jsonl').read_text(encoding='utf-8').splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get('video') == folder.name:
                calls.append(r)
    ai = {'calls': len(calls), 'relay_calls': sum(1 for c in calls if c.get('relay')),
          'unattended_calls': sum(1 for c in calls if not c.get('relay')), 'limit_hits': sum(1 for c in calls if c.get('limit')),
          'seconds_unattended': round(sum(c.get('ms', 0) for c in calls if not c.get('relay')) / 1000, 1),
          'seconds_manual_relay': round(sum(c.get('ms', 0) for c in calls if c.get('relay')) / 1000, 1),
          'by_stage': {s: sum(1 for c in calls if c.get('stage') == s) for s in sorted({c.get('stage') for c in calls if c.get('stage')})}}
    from . import interventions
    manual = interventions.load(folder)
    people = {'interventions': len(manual), 'by_kind': {k: sum(1 for m in manual if m['kind'] == k) for k in sorted({m['kind'] for m in manual})},
              'list': manual}
    unattended = ai['relay_calls'] == 0 and not manual
    out = {'schema_version': 1, 'video': folder.name, 'stages': stages, 'manual': people,
           'unattended': unattended,
           'unattended_note': ('made without any manual step' if unattended else
                               f"needed {ai['relay_calls']} AI answer(s) typed through the manual relay and "
                               f"{len(manual)} manual intervention(s)"),
           'active_seconds_total': round(sum(float(s.get('active_s') or 0) for s in stages.values()), 1),
           'voice': voice, 'alignment': {**(align.get('performance') or {}), 'reused': bool(align.get('reused'))},
           'render': tl.get('performance'), 'review': {'collector_seconds': ((cq.get('evidence') or {}).get('collector_seconds')),
                                                       'repair_rounds': repairs.get('rounds') or []},
           'ai': ai, 'provenance': 'measured by each step where supported; Windows CPU excludes children'}
    write_json(folder / 'performance.json', out)
    return out
