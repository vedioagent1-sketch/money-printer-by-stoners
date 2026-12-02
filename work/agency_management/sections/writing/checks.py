import re

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT



def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage not in (None, 'write') or (ctx.stage is None and not (ctx.folder / 'job.json').is_file()):
        return result
    job = ctx.record('job.json')
    script, title, fmt = job.get('script'), job.get('title'), job.get('format')
    for name, value in (('script', script), ('title', title), ('format', fmt)):
        if not isinstance(value, str) or not value.strip():
            issues.append(Problem('error', f'The {name} is missing', f'Fill in the {name} and write the job again.'))
    if fmt not in ('short', 'long'):
        issues.append(Problem('error', 'The video format is not short or long', 'Select a supported video format.'))
    if isinstance(script, str) and script.strip():
        count = len(script.split())
        if count < 20:
            issues.append(Problem('error', 'The script has fewer than 20 words', 'Write a complete narration.'))
        elif fmt in ('short', 'long'):
            low, high = (60, 220) if fmt == 'short' else (600, 1400)
            if not low <= count <= high:
                issues.append(Problem('warning', f'The script has {count} words, outside the suggested range', 'Check the narration length.'))
        if re.search(r'\bTODO\b|\[[^\[\]]*\]|\{\{|\bas\s+an\s+AI\b', script, re.I):
            issues.append(Problem('error', 'The script contains unfinished placeholders', 'Replace every placeholder with spoken narration.'))
    if isinstance(title, str) and len(title) > 100:
        issues.append(Problem('error', 'The title exceeds 100 characters', 'Shorten the title.'))
    hook = job.get('hook_text')
    if isinstance(hook, str) and len(hook) > 60:
        issues.append(Problem('warning', 'The opening text exceeds 60 characters', 'Shorten the opening text.'))
    tags = job.get('tags')
    if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
        issues.append(Problem('warning', 'The tags are not a list of words', 'Save the tags as text entries.'))
    elif sum(len(tag) for tag in tags) + max(0, len(tags)-1) > 500:
        issues.append(Problem('warning', 'The tags exceed 500 characters together', 'Remove unnecessary tags.'))
    if job.get('pilot') is True and job.get('post') is not False:
        issues.append(Problem('hold', 'A test video is marked for posting', 'Turn posting off for this test video.'))
    return CheckResult(result.section, tuple(issues))
