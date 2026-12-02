from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT



def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage is None and not (ctx.folder / 'state.json').is_file():
        return result
    state = ctx.record('state.json')
    status, pipeline, stages = state.get('status'), state.get('pipeline'), state.get('stages')
    if status not in ('pending', 'running', 'waiting', 'done', 'failed'):
        issues.append(Problem('error', 'The video has an invalid engine status', 'Rebuild the job state from its saved progress.'))
    if not isinstance(pipeline, list) or not isinstance(stages, dict):
        issues.append(Problem('error', 'The pipeline or stage records are missing', 'Restore the saved stage list and progress.'))
    else:
        for entry in pipeline:
            if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry.get('id') or entry.get('id') not in stages:
                issues.append(Problem('error', 'A pipeline step has no matching stage record', 'Restore the missing stage progress.'))
        for stage_id, detail in stages.items():
            if not isinstance(detail, dict):
                issues.append(Problem('error', 'A stage record is not readable', 'Restore the stage progress.'))
                continue
            stage_status = detail.get('status')
            if status == 'done' and stage_status not in ('done', 'skipped'):
                issues.append(Problem('error', 'The video is marked done with unfinished stages', 'Finish the remaining stages before marking it done.'))
            pid = detail.get('pid')
            if stage_status == 'running' and (type(pid) is not int or pid <= 0):
                issues.append(Problem('warning', f'Running stage {stage_id} has no process ID', 'Check whether the worker is still running.'))
            reason = detail.get('error')
            if stage_status == 'failed' and (not isinstance(reason, str) or not reason.strip()):
                issues.append(Problem('warning', f'Failed stage {stage_id} has no reason recorded', 'Record why the stage failed.'))
            attempts = detail.get('attempts')
            if type(attempts) is not int or attempts < 0:
                issues.append(Problem('warning', f'Stage {stage_id} has an invalid attempt count', 'Restore the retry count.'))
    return CheckResult(result.section, tuple(issues))
