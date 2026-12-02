import re

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT



def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage is None and not (ctx.folder / 'settings.json').is_file():
        return result
    settings = ctx.record('settings.json')
    for key in ('ffmpeg', 'ffprobe', 'font'):
        value = settings.get(key)
        if not isinstance(value, str) or not value.strip():
            issues.append(Problem('error', f'The {key} setting is missing', f'Select the installed {key} in local settings.'))
    if any(isinstance(value, str) and 'path/to' in value.casefold() for value in settings.values()):
        issues.append(Problem('error', 'An example value is left in settings', 'Replace example paths with real local settings.'))
    # one working key is enough (onboarding.device checks Pexels or Pixabay the same way)
    if not any(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{16,100}', value)
               for value in (settings.get('pixabay_key'), settings.get('pexels_key'))):
        issues.append(Problem('warning', 'No free stock-picture key: everyday pictures become text cards', 'Configure a valid free stock-picture key if available.'))
    return CheckResult(result.section, tuple(issues))
