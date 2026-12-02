"""Learn from the channel's own results - fairly.

Rules this module enforces, because each is a common way to fool yourself with view counts:

* Compare videos at the SAME age (a 2-day-old Short is never judged against a 2-week-old one).
* Compare like with like: Shorts with Shorts, long videos with long videos.
* Report the sample size and say when it is too small to conclude anything.
* When videos differ in several creative variables at once, say that the difference cannot be credited to one.

Input rows come from the analytics reader (perf_snapshot) or YouTube's own export:
    {"id", "format": "short"|"long", "age_days": float, "views": int, "variables": {"look": "noir", "hook_type": ...}}
For Shorts the fair signal is views (and, where exported, "stayed to watch" / average view duration); for long
videos impressions, click-through and retention belong together - a row may carry them as extra numeric fields.
"""
from __future__ import annotations

import statistics
from collections import defaultdict

MIN_GROUP = 4          # below this a median says almost nothing


def same_age(rows: list[dict], age_days: float, tolerance: float = .5) -> list[dict]:
    return [r for r in rows if abs(float(r.get('age_days', -99)) - age_days) <= tolerance]


def compare(rows: list[dict], variable: str, age_days: float = 2, fmt: str = 'short', metric: str = 'views') -> dict:
    """Median ``metric`` per value of one creative ``variable``, among videos of one format at one age."""
    pool = [r for r in same_age(rows, age_days) if r.get('format') == fmt and metric in r
            and (r.get('variables') or {}).get(variable) is not None]
    groups = defaultdict(list)
    for r in pool:
        groups[str(r['variables'][variable])].append(r)
    table = []
    for value, rs in groups.items():
        vals = [float(r[metric]) for r in rs]
        table.append({'value': value, 'n': len(rs), 'median': statistics.median(vals),
                      'low': min(vals), 'high': max(vals)})
    table.sort(key=lambda t: -t['median'])
    notes = []
    small = [t['value'] for t in table if t['n'] < MIN_GROUP]
    if small:
        notes.append(f'too few videos to conclude for: {", ".join(small)} (need {MIN_GROUP}+ each)')
    confounded = _confounded(groups, variable)
    if confounded:
        notes.append('these groups also differ in ' + ', '.join(sorted(confounded)) +
                     f' - a difference cannot be credited to {variable} alone')
    verdict = None
    if len(table) >= 2 and not small and not confounded:
        best, rest = table[0], table[1]
        if best['low'] > rest['high']:
            verdict = f'{variable}={best["value"]} beat {rest["value"]} at {age_days:g} days (no overlap in range)'
        else:
            notes.append('ranges overlap - no clear winner yet')
    return {'variable': variable, 'format': fmt, 'age_days': age_days, 'metric': metric, 'groups': table,
            'verdict': verdict, 'notes': notes, 'videos': len(pool)}


def _confounded(groups: dict, variable: str) -> set[str]:
    """Other variables whose values are not shared across the compared groups (so they move together)."""
    others = defaultdict(lambda: defaultdict(set))
    for value, rs in groups.items():
        for r in rs:
            for k, v in (r.get('variables') or {}).items():
                if k != variable:
                    others[k][value].add(str(v))
    out = set()
    for k, by_group in others.items():
        sets = list(by_group.values())
        if len(sets) >= 2 and not set.intersection(*sets):
            out.add(k)
    return out


def rows_from_factory(snapshot: dict, jobs: list[dict]) -> list[dict]:
    """Join the analytics snapshot (perf_snapshot.json: title, views, publish date) with the factory's own job files
    (hook_type, ending_type, format) by title. Age is measured at the snapshot time, so comparisons stay same-age."""
    import datetime as dt
    import re
    taken = dt.datetime.fromisoformat(snapshot['at'])
    norm = lambda t: re.sub(r'#\w+|[^a-z0-9]', '', str(t).lower())          # noqa: E731
    by_title = {norm(j.get('title')): j for j in jobs}
    out = []
    for r in snapshot.get('rows') or []:
        job = by_title.get(norm(r.get('title')))
        if not job or not r.get('d'):
            continue
        age = (taken - dt.datetime.fromisoformat(r['d'])).total_seconds() / 86400
        out.append({'id': r.get('id'), 'format': job.get('format', 'short'), 'age_days': round(age, 2),
                    'views': int(r.get('v') or 0),
                    'variables': {k: job.get(k) for k in ('hook_type', 'ending_type') if job.get(k)}})
    return out


def lessons(results: list[dict], limit: int = 3) -> list[str]:
    """At most ``limit`` short lessons for the writer - only from comparisons that reached a verdict."""
    return [r['verdict'] for r in results if r.get('verdict')][:limit]
