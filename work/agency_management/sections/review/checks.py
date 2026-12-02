from sections.base import CheckContext, CheckResult, Problem

from .contract import CONTRACT


def technical(ctx: CheckContext) -> CheckResult:
    qc = ctx.record('qc.json')
    upload = ctx.record('upload.json')
    if not qc or not upload:
        what = 'render finished without qc.json/upload.json'
    elif qc.get('pass') is not True or upload.get('ready') is not True:
        what = (f"QC failed: {qc.get('fail_reasons')} (LUFS {qc.get('integrated_lufs')}, peak {qc.get('true_peak')}, "
                f"stale {qc.get('longest_stale_sec')} s)")
    else:
        return CheckResult('review')
    return CheckResult('review', (Problem('error', what, 'Fix the technical export issue and render the video again.'),))


def _creative(ctx: CheckContext, probe_hash: object) -> list[Problem]:
    """Phase 8.7 gate for documentary_v2: the creative review of this exact export must have passed."""
    qc = ctx.record('creative_qc.json')
    if not qc:
        return [Problem('error', 'No creative review (creative_qc.json) for this export', 'Run the review stage.')]
    out = _hash_problems(probe_hash, qc.get('video_sha256'), 'Creative')
    score = qc.get('score')
    decision = score.get('decision') if isinstance(score, dict) else None
    if decision != 'PASS':
        out.append(Problem('hold', f'The creative review decided {decision or "nothing"}', 'Read creative_qc.json and repair or listen as it says.'))
    return out


def gate(ctx: CheckContext) -> CheckResult:
    if (ctx.folder / 'creative_profile.json').is_file():          # documentary_v2: creative_qc.json replaces review.json
        if not (ctx.folder / 'video.mp4').is_file():
            return CheckResult('review', applicable=False)
        tech = technical(ctx)
        probe_hash = ctx.record('media_probe.json').get('video_sha256')
        issues = list(tech.problems) + _hash_problems(probe_hash, ctx.record('qc.json').get('video_sha256'), 'Technical')
        if tech.ok and (ctx.stage == 'review' or (ctx.stage is None and (ctx.folder / 'creative_qc.json').is_file())):
            issues += _creative(ctx, probe_hash)
        return CheckResult('review', tuple(issues))
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    tech = technical(ctx)
    issues.extend(tech.problems)
    if not tech.ok:
        return CheckResult(result.section, tuple(issues))
    probe_hash = ctx.record('media_probe.json').get('video_sha256')
    issues.extend(_hash_problems(probe_hash, ctx.record('qc.json').get('video_sha256'), 'Technical'))
    requires_visual = ctx.stage == 'review' or any((ctx.folder / name).is_file()
                                                   for name in ('review.json', 'opening.json'))
    if not requires_visual:
        return CheckResult(result.section, tuple(issues))
    rounds = ctx.read('review.json')
    if not isinstance(rounds, list) or not rounds or any(not isinstance(round_, dict) for round_ in rounds):
        return CheckResult('review', (*issues, Problem('error', 'No valid rounds are recorded in review.json', 'Run the visual review and save its report.')))
    last = rounds[-1]
    issues.extend(_hash_problems(probe_hash, last.get('video_sha256'), 'Visual'))
    defects = last.get('defects')
    if not isinstance(defects, list) or any(not isinstance(item, dict) or
                                           item.get('severity') not in ('high', 'medium', 'low')
                                           for item in defects):
        return CheckResult('review', (*issues, Problem('error', 'The final review has missing or invalid defect entries', 'Run visual review again and save each defect with its severity.')))
    if last.get('opening_ok') is not True and last.get('opening_ok') is not False:
        return CheckResult('review', (*issues, Problem('error', 'The final review has no opening decision', 'Review whether the exported first frame shows the first spoken line.')))
    high = sum(item.get('severity') == 'high' for item in defects)
    fmt = ctx.record('pro_job.json').get('format') or ctx.record('job.json').get('format')
    limit = 4 if fmt == 'long' else 1
    if high > limit:
        issues.append(Problem('hold', f'{high} serious picture mismatches after {len(rounds)} review round(s) (limit {limit})',
                             'Replace the serious mismatches, render again, and review the updated video.'))
    if last.get('opening_ok') is False:
        issues.append(Problem('hold', 'The rendered opening does not show the first spoken line',
                             'Replace the opening with the exact subject and review the new export.'))
    return CheckResult('review', tuple(issues))


def _hash_problems(expected: object, actual: object, label: str) -> list[Problem]:
    if not isinstance(expected, str) or not expected or not isinstance(actual, str) or not actual:
        return [Problem('warning', f'{label} quality report has no video fingerprint to compare',
                        'Run media inspection and quality review on the current export.')]
    if expected != actual:
        return [Problem('error', 'the quality report belongs to an older render',
                        f'Rerun {label.lower()} quality review on the current video.')]
    return []
