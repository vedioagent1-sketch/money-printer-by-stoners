import re
import unicodedata
from datetime import datetime

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT



def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage not in (None, 'caption', 'adopt', 'package', 'schedule'):
        return result
    posted_file = (ctx.folder / 'tiktok.json').is_file()
    record = ctx.record('tiktok.json' if posted_file else 'upload.json')
    if not posted_file and not (ctx.folder / 'upload.json').is_file() and ctx.stage in (None, 'adopt'):
        return CheckResult(result.section, tuple(issues))      # "visuals" copies write their caption later
    # the posting code (tiktok_schedule.post_text) uses 'caption', then 'description'; tiktok.json keeps the posted text
    caption = record.get('title') if posted_file else (record.get('caption') or record.get('description'))
    if isinstance(caption, str):
        caption = caption.replace('| KI-Stimme', '').strip()
    if not isinstance(caption, str) or not caption.strip():
        issues.append(Problem('error', 'No caption saved', 'Write and save the German caption.'))
    else:
        if len(caption) > 2200:
            issues.append(Problem('error', 'The caption exceeds 2200 characters', 'Shorten the caption.'))
        tags = re.findall(r'#(\w+)', unicodedata.normalize('NFC', caption))
        if not 1 <= len(tags) <= 5:
            issues.append(Problem('error', 'The caption must have one to five hashtags', 'Add or remove hashtags.'))
        if any(re.search(r'[äöüÄÖÜßẞ]', tag) for tag in tags):
            issues.append(Problem('error', 'A hashtag contains an umlaut or sharp s', 'Use plain Latin spellings in hashtags.'))
    if posted_file and record.get('posted') is True:
        at = record.get('at')
        try:
            if not isinstance(at, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}', at):
                raise ValueError('invalid timestamp')
            datetime.strptime(at, '%Y-%m-%d %H:%M')
        except ValueError:
            issues.append(Problem('warning', 'The posted time is missing or invalid', 'Record the actual posting time.'))
    return CheckResult(result.section, tuple(issues))
