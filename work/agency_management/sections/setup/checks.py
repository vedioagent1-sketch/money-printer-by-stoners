from pathlib import Path

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT



def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if (ctx.folder / 'test_video.json').is_file():
        test = ctx.record('test_video.json')
        state, attempt, tries, message = test.get('state'), test.get('attempt'), test.get('tries'), test.get('message')
        if state not in ('none', 'making', 'fixing', 'good', 'stuck', 'stopped'):
            issues.append(Problem('error', 'The test video state is invalid', 'Restore its current progress.'))
        if type(attempt) is not int or type(tries) is not int or not 0 <= attempt <= tries:
            issues.append(Problem('error', 'The test video attempt count exceeds its allowed tries or is invalid', 'Correct the test retry counts.'))
        if state == 'stuck' and (not isinstance(message, str) or not message.strip()):
            issues.append(Problem('error', 'The stuck test video has no explanation', 'Record what needs fixing.'))
    if (ctx.folder / 'channel.json').is_file():
        channel = ctx.record('channel.json')
        promise = channel.get('promise')
        if not isinstance(promise, str) or not promise.strip():
            issues.append(Problem('error', 'The channel has no promise to its viewers', 'Describe what viewers will get from the channel.'))
        for name in ('series', 'visual_sources'):
            values = channel.get(name)
            if not isinstance(values, list) or not values:
                issues.append(Problem('error', f'The channel has no {name.replace("_", " ")}', 'Select at least one option in channel setup.'))
        for name, maximum in (('shorts_per_day', 8), ('long_per_week', 7)):
            value = channel.get(name)
            if type(value) is not int or not 0 <= value <= maximum:
                issues.append(Problem('error', f'The channel {name.replace("_", " ")} is outside its allowed range', f'Select a whole number from 0 to {maximum}.'))
    return CheckResult(result.section, tuple(issues))


def held_test_reason(folder: Path) -> str:
    ctx = CheckContext(folder)
    opening = ctx.record('opening.json')
    if opening.get('ok') is False:
        return 'Pictures: the opening picture did not show what the narrator names.'
    review = ctx.read('review.json')
    last = review[-1] if isinstance(review, list) and review and isinstance(review[-1], dict) else {}
    defects = last.get('defects', [])
    high = sum(isinstance(item, dict) and item.get('severity') == 'high' for item in defects) if isinstance(defects, list) else 0
    if high:
        return f'Review: {high} serious picture mismatch' + ('es remain.' if high != 1 else ' remains.')
    if last.get('opening_ok') is False:
        return 'Review: the first frame did not show what the narrator names.'
    if ctx.record('qc.json').get('pass') is False:
        return 'Review: the export failed its technical quality checks.'
    return ''
