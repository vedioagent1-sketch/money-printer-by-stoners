from urllib.parse import urlsplit

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT


def _url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in ('http', 'https') and bool(parsed.hostname)
    except ValueError:
        return False


def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage not in (None, 'factcheck'):
        return result
    has_facts = (ctx.folder / 'factcheck.json').is_file()
    has_pro = (ctx.folder / 'pro_job.json').is_file()
    if ctx.stage is None and not has_facts:
        return result
    facts = ctx.record('factcheck.json')
    claims = facts.get('claims')
    if not isinstance(claims, list):
        issues.append(Problem('error', 'The fact report has no claim list', 'Run fact checking again.'))
    else:
        for claim in claims:
            if not isinstance(claim, dict) or not isinstance(claim.get('label'), str):
                issues.append(Problem('error', 'A fact report entry is incomplete', 'Save each claim and its label.'))
                continue
            if claim.get('label') == 'FACT':
                if claim.get('verified') is not True:
                    issues.append(Problem('hold', 'A claim is stated as fact but not verified', 'Verify it or rewrite it as uncertain.'))
                if not _url(claim.get('source')):
                    issues.append(Problem('warning', 'A factual claim has no web source', 'Record the original source.'))
        script = facts.get('script')
        if not isinstance(script, str):
            script = ctx.record('job.json').get('script')
        if not claims and isinstance(script, str) and len(script.split()) > 80:
            issues.append(Problem('warning', 'A long script has no recorded claims', 'Check whether any statements need evidence.'))
    if has_pro:
        corrected = facts.get('script')
        actual = ctx.record('pro_job.json').get('script')
        if not isinstance(corrected, str) or not isinstance(actual, str) or corrected != actual:
            issues.append(Problem('error', 'The corrected script differs from the production script', 'Use the fact-checked narration in the production job.'))
    elif ctx.stage == 'factcheck':
        issues.append(Problem('error', 'The corrected production job is missing', 'Save the fact-checked production job.'))
    return CheckResult(result.section, tuple(issues))
