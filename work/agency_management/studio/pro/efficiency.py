"""Phase 8.10c production efficiency report (owner, 27 Nov): how much work one video really took - AI calls per stage,
host and model, editorial rounds and revisions, the same script judged more than once, quota waits, manual
interventions, stage times and total time. Read-only over the video folder, the studio usage log and (optionally)
folders of preserved earlier holds. Writes efficiency.json and efficiency.md into the video folder.

    python -m studio.pro.efficiency <video folder> [--usage <usage.jsonl>] [--held-dir <dir> ...]
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import sys
from pathlib import Path


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _lines(path):
    out = []
    try:
        with open(path, encoding='utf-8') as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _held_rounds(folder, held_dirs):
    """Every editorial round on record: the current hold, the ledger and preserved earlier holds (deduplicated)."""
    files = [Path(folder) / 'editorial_held.json', Path(folder) / 'editorial.json']
    for d in held_dirs or []:
        files += sorted(Path(d).glob('*/editorial_held.json'))
    seen, rounds = set(), []
    for f in files:
        data = _read(f) or {}
        own = Path(f).parent == Path(folder)
        if data.get('job_id') != Path(folder).name and not (own and data.get('job_id') is None):
            continue
        for r in data.get('rounds') or []:
            key = (data.get('created_at'), r.get('attempt'), r.get('script_hash'))
            if key not in seen and r.get('score'):
                seen.add(key)
                rounds.append({'run': data.get('created_at'), 'attempt': r.get('attempt'), 'hash': r.get('script_hash'),
                               'total': r['score'].get('total'), 'critic': (data.get('reviewer') or {}).get('critic_prompt'),
                               'reused': bool(r.get('reused_from_ledger'))})
    for run in (_read(Path(folder) / 'editorial_ledger.json') or {}).get('runs') or []:
        for r in run.get('rounds') or []:
            key = (run.get('at'), r.get('attempt'), r.get('script_hash'))
            if key not in seen and r.get('score'):
                seen.add(key)
                rounds.append({'run': run.get('at'), 'attempt': r.get('attempt'), 'hash': r.get('script_hash'),
                               'total': r['score'].get('total'), 'critic': run.get('critic_revision'),
                               'reused': bool(r.get('reused_from_ledger'))})
    return rounds


def report(folder, usage=None, held_dirs=()):
    folder = Path(folder)
    vid = folder.name
    state = _read(folder / 'state.json') or {}
    if usage is None:
        usage = folder.parents[2] / '_studio' / 'usage.jsonl'
    calls = [c for c in _lines(usage) if c.get('video') == vid]
    by_stage = collections.Counter(c.get('stage') for c in calls)
    by_host = collections.Counter(f"{c.get('host')}:{c.get('model') or 'default'}" for c in calls)
    ai_s = collections.defaultdict(float)
    for c in calls:
        ai_s[c.get('stage')] += (c.get('ms') or 0) / 1000
    limits = [c for c in calls if c.get('limit')]
    failed = [c for c in calls if not c.get('ok') and not c.get('limit')]
    small = [c for c in calls if c.get('stage') == 'editorial' and (c.get('model') or '').endswith('haiku-5-5')
             and c.get('host') == 'claude']
    rounds = _held_rounds(folder, held_dirs)
    judged = collections.Counter((r['hash'], r['critic']) for r in rounds if not r['reused'])
    repeated = {f'{h[:10]} ({c})': n for (h, c), n in judged.items() if n > 1}
    runs = {r['run'] for r in rounds}
    interventions = _lines(folder / 'interventions.jsonl')
    stages = {}
    for sid, st in (state.get('stages') or {}).items():
        stages[sid] = {'status': st.get('status'), 'attempts': st.get('attempts'), 'last_active_s': st.get('active_s'),
                       'earlier_errors': len(st.get('history') or []), 'ai_calls': by_stage.get(sid, 0),
                       'ai_seconds': round(ai_s.get(sid, 0.0), 1)}
    created, updated = state.get('created'), state.get('updated')
    try:
        wall = (dt.datetime.fromisoformat(str(updated)) - dt.datetime.fromisoformat(str(created))).total_seconds()
    except (TypeError, ValueError):
        wall = None
    best = max((r['total'] for r in rounds), default=None)
    return {
        'video': vid, 'status': state.get('status'), 'created': created, 'updated': updated,
        'total_wall_hours': round(wall / 3600, 2) if wall is not None else None,
        'ai': {'calls': len(calls), 'by_stage': dict(by_stage), 'by_host_model': dict(by_host),
               'ai_seconds_by_stage': {k: round(v, 1) for k, v in ai_s.items()}, 'quota_limit_hits': len(limits),
               'failed_calls': len(failed), 'editorial_calls_on_smallest_model': len(small)},
        'editorial': {'runs': len(runs), 'critic_rounds': len(rounds),
                      'automatic_revisions': sum(1 for r in rounds if (r['attempt'] or 0) > 0),
                      'distinct_scripts_judged': len({r['hash'] for r in rounds}), 'best_score': best,
                      'same_script_judged_again': repeated, 'reused_from_ledger': sum(r['reused'] for r in rounds)},
        'interventions': {'total': len(interventions),
                          'by_kind': dict(collections.Counter(i.get('kind') for i in interventions)),
                          'by': dict(collections.Counter(i.get('by') for i in interventions))},
        'stages': stages,
        'unnecessary_repeats': {
            'same script judged again by the same critic revision': sum(n - 1 for n in judged.values() if n > 1),
            'editorial calls answered by the smallest model': len(small),
            'calls lost to quota limits': len(limits)},
    }


def markdown(r):
    a, e = r['ai'], r['editorial']
    out = [f"# Production efficiency - {r['video']}", '',
           f"Status {r['status']}; created {r['created']}, last update {r['updated']} "
           f"({r['total_wall_hours']} h wall time).", '',
           f"AI calls {a['calls']} ({a['quota_limit_hits']} quota-limit hits, {a['failed_calls']} failed).", '',
           '| stage | status | AI calls | AI seconds | earlier errors |', '|---|---|---|---|---|']
    out += [f"| {s} | {v['status']} | {v['ai_calls']} | {v['ai_seconds']} | {v['earlier_errors']} |"
            for s, v in r['stages'].items()]
    out += ['', 'By host and model: ' + ', '.join(f'{k} {v}' for k, v in a['by_host_model'].items()), '',
            f"Editorial: {e['runs']} runs, {e['critic_rounds']} critic rounds, {e['automatic_revisions']} automatic "
            f"revisions, {e['distinct_scripts_judged']} distinct scripts, best {e['best_score']}/100.",
            f"Interventions: {r['interventions']['total']} ({r['interventions']['by_kind']}).", '',
            'Unnecessary repeats: ' + '; '.join(f'{k}: {v}' for k, v in r['unnecessary_repeats'].items())]
    return '\n'.join(out) + '\n'


def main(argv):
    folder = Path(argv[0])
    usage = Path(argv[argv.index('--usage') + 1]) if '--usage' in argv else None
    held = [argv[i + 1] for i, a in enumerate(argv) if a == '--held-dir']
    r = report(folder, usage, held)
    (folder / 'efficiency.json').write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding='utf-8')
    (folder / 'efficiency.md').write_text(markdown(r), encoding='utf-8')
    print(markdown(r))


if __name__ == '__main__':
    main(sys.argv[1:])
