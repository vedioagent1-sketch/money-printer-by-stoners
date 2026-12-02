from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT



def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    status = ctx.response_status
    if status is None:
        return CheckResult(result.section, applicable=False)
    if type(status) is not int or not 100 <= status <= 599:
        issues.append(Problem('error', 'The dashboard returned an invalid response', 'Check the local dashboard server.'))
    elif 500 <= status <= 599:
        issues.append(Problem('error', 'The dashboard crashed', 'Inspect the local server log and restart after fixing the problem.'))
    elif 400 <= status <= 499:
        issues.append(Problem('warning', 'The dashboard rejected the request', 'Check the page address and request.'))
    elif status != 200:
        issues.append(Problem('error', 'The dashboard did not return its normal page', 'Check the dashboard response.'))
    return CheckResult(result.section, tuple(issues))
