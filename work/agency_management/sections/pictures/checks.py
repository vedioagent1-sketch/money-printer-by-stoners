from pathlib import Path

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT


def _path(folder: Path, value: str) -> Path | None:
    try:
        return (folder / value).resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _decisions(ctx: CheckContext) -> list[Problem]:
    """Phase 8.2/8.9 gate for documentary_v2: asset_decisions.json instead of the legacy plan/visuals pair - every
    beat realised, licensed bytes unchanged, every selected picture says what it depicts (honest label)."""
    from .assets_v2 import bytes_problem, depiction_problems
    dec = ctx.record('asset_decisions.json')
    shots = dec.get('shots')
    if not isinstance(shots, list) or not shots:
        return [Problem('error', 'asset_decisions.json has no shot decisions', 'Run the visuals stage for the directed plan.')]
    out: list[Problem] = []
    unfilled = dec.get('unfilled_beats')
    if isinstance(unfilled, list) and unfilled:
        out.append(Problem('hold', f"No licensed picture or planned graphic for beat(s) {', '.join(str(b) for b in unfilled)}",
                           'Replan those beats (asset_decisions.json lists every refused candidate and why).'))
    why = bytes_problem(dec)
    if why:
        out.append(Problem('error', why, 'Run the visuals stage again so the picture is verified anew.'))
    for row in shots:
        sel = row.get('selected') if isinstance(row, dict) else None
        if sel and depiction_problems({'depiction': sel.get('depiction'), 'on_screen_label': sel.get('context_label')}):
            out.append(Problem('error', f"{row.get('shot_id')}: the picture has no depiction / on-screen label",
                               'Run the visuals stage (label pass) so example or other-time pictures are labelled.'))
    if ctx.stage is None:
        from .provenance import problems
        out += problems(ctx.folder)
    return out


def gate(ctx: CheckContext) -> CheckResult:
    if (ctx.folder / 'creative_profile.json').is_file():          # documentary_v2: no legacy plan.json / visuals.json
        if ctx.stage not in (None, 'visuals'):
            return CheckResult('pictures')
        return CheckResult('pictures', tuple(_decisions(ctx)))
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage in (None, 'opening'):
        opening = ctx.record('opening.json')
        if opening.get('ok') is False:
            note = opening.get('note') or 'the first frame does not show the first line'
            issues.append(Problem('hold', f'Opening picture is unverified ({note})', 'Find the exact named image or rewrite the opening around a verified image.'))
        elif ctx.stage == 'opening' and opening.get('ok') is not True:
            issues.append(Problem('error', 'opening.json has no opening decision', 'Run the opening check again and save its decision.'))
    if ctx.stage in (None, 'visuals', 'opening') and (ctx.folder / 'visuals.json').is_file():
        beats = ctx.record('visuals.json').get('beats')
        plan_beats = ctx.record('plan.json').get('beats')
        banned = ctx.read('banned.json')
        rejected: set[Path] = set()
        if isinstance(banned, list):
            for path in banned:
                if not isinstance(path, str) or not path.strip():
                    issues.append(Problem('error', 'A rejected picture path is invalid', 'Save the rejected picture paths as text.'))
                else:
                    normalized = _path(ctx.folder, path)
                    if normalized is not None:
                        rejected.add(normalized)
        if not isinstance(beats, list) or not beats:
            issues.append(Problem('error', 'visuals.json has no shot entries', 'Run picture matching for the shot plan.'))
        else:
            if isinstance(plan_beats, list) and len(beats) != len(plan_beats):
                issues.append(Problem('error', 'The shot list and plan have different sentence counts', 'Match the pictures again using the current shot plan.'))
            for beat in beats:
                if not isinstance(beat, dict) or not any(beat.get(key) for key in ('still', 'still2', 'clip', 'nomatch', 'graphic')):
                    issues.append(Problem('error', 'At least one shot has neither a chosen picture nor a declared card', 'Choose a supported image or declare an editorial card for that sentence.'))
                    continue
                for key in ('still', 'still2', 'clip'):
                    value = beat.get(key)
                    if isinstance(value, str) and value.strip() and _path(ctx.folder, value) in rejected:
                        issues.append(Problem('hold', 'A chosen picture was already rejected in review', 'Replace the rejected asset with a verified alternative.'))
    if ctx.stage is None:              # the export's assets: licence, fictional material, illustrative labels (26 Nov)
        from .provenance import problems
        issues += problems(ctx.folder)
    return CheckResult(result.section, tuple(issues))
