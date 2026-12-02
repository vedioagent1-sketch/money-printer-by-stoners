import re
from collections import Counter

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if (ctx.folder / 'directed_plan.json').is_file() or (ctx.folder / 'creative_profile.json').is_file():
        if ctx.stage not in (None, 'plan'):
            return result
        return CheckResult(result.section, tuple(_directed(ctx)))    # documentary_v2: shots by idea beats, not sentences
    if ctx.stage not in (None, 'plan', 'variety') or (ctx.stage is None and not (ctx.folder / 'plan.json').is_file()):
        return result
    beats = ctx.record('plan.json').get('beats')
    if not isinstance(beats, list) or not beats:
        issues.append(Problem('error', 'The plan has no shots', 'Create a shot plan for the narration.'))
    else:
        queries: Counter[str] = Counter()
        for index, beat in enumerate(beats, 1):
            if not isinstance(beat, dict):
                issues.append(Problem('error', f'Shot {index} is not a valid entry', 'Rebuild the shot plan.'))
                continue
            number = beat.get('i')
            if type(number) is not int or number != index:
                issues.append(Problem('error', f'Shot {index} has the wrong sequence number', 'Number shots consecutively starting at one.'))
            subject, query, alternatives = beat.get('must_show'), beat.get('still_query'), beat.get('queries')
            if not _text(subject):
                issues.append(Problem('error', f'Shot {index} has no required subject', 'Describe what the viewer must see.'))
            if not _text(query) and not (isinstance(alternatives, list) and any(_text(q) for q in alternatives)):
                issues.append(Problem('error', f'Shot {index} has no search query', 'Add at least one useful search query.'))
            if isinstance(query, str) and query.strip():
                queries[' '.join(query.casefold().split())] += 1
        script = ctx.record('pro_job.json').get('script')
        if isinstance(script, str):
            sentences = [s for s in re.split(r'(?<=[.!?])\s+', script.strip()) if s.strip()]
            if sentences and abs(len(beats)-len(sentences))/len(sentences) > .3:
                issues.append(Problem('warning', 'The shot count differs substantially from the sentence count', 'Check that every narration beat has suitable coverage.'))
        if queries and max(queries.values()) > 1 and max(queries.values())/len(beats) > .4:
            issues.append(Problem('warning', 'The plan may use repetitive pictures', 'Vary the picture searches.'))
    return CheckResult(result.section, tuple(issues))


def _directed(ctx: CheckContext) -> list[Problem]:
    """Phase 8.2 gate for a documentary_v2 plan: stable unique shot ids, every locked beat covered, bound to the
    locked script. The legacy sentence-count heuristic does not apply (one idea may span sentences)."""
    plan = ctx.record('directed_plan.json')
    shots = plan.get('shots')
    if not isinstance(shots, list) or not shots:
        return [Problem('error', 'The directed plan has no shots', 'Run the director for the locked script.')]
    out: list[Problem] = []
    ids = [s.get('shot_id') for s in shots if isinstance(s, dict)]
    if len(ids) != len(shots) or len(set(ids)) != len(ids) or not all(isinstance(i, str) and re.fullmatch(r'[bd]\d{2}-s\d{2}', i) for i in ids):
        out.append(Problem('error', 'Shot ids are missing, malformed or repeated', 'Give every shot a unique id like b01-s01 (German beats: d01-s01).'))
    beats = ctx.record('beats.json').get('beats')
    if isinstance(beats, list):
        wanted = {b.get('id') for b in beats if isinstance(b, dict)}
        covered = {s.get('beat_id') for s in shots if isinstance(s, dict)}
        if wanted - covered:
            out.append(Problem('error', 'Some locked beats have no shot: ' + ', '.join(sorted(map(str, wanted - covered))),
                               'Plan at least one shot for every beat.'))
    locked = ctx.record('editorial.json').get('inputs')
    want = locked.get('script_hash') if isinstance(locked, dict) else None
    inputs = plan.get('inputs')
    if not want or not isinstance(inputs, dict) or inputs.get('script_hash') != want:
        out.append(Problem('error', 'The directed plan does not belong to the locked script', 'Plan again after the editorial lock.'))
    return out
