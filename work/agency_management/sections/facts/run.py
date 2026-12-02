"""Execution entry points for the facts section."""
from sections.engine.context import Ctx
import json

from studio.state import write_json


def factcheck(ctx: Ctx) -> str:
    """Item 5b: tag every claim, verify facts on the web, fix unsupported lines, CONFIRMED stamps only for facts."""
    from studio.pro import factcheck as fc
    job = ctx.job()
    res = fc.check(job)
    (ctx.dir / 'factcheck.json').write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding='utf-8')
    ctx.log('factcheck_claims.md', fc.report(res))       # (reports/factcheck.md is the runner's step report)
    new = fc.apply(job, res)
    write_json(ctx.dir / 'pro_job.json', new)
    f = new['factcheck']
    return f"{f['facts']} facts verified, {f['unverified']} not verifiable, {f['changed']} lines reworded"
