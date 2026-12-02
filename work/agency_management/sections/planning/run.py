"""Execution entry points for the planning section."""
from sections.engine.context import Ctx, _pro_job


def plan(ctx: Ctx) -> str:
    """Items 1 + 2: hook text, music mood, and a picture plan for every sentence (one Haiku call)."""
    from studio.pro import plan as pl, variety
    job = _pro_job(ctx)
    avoid = variety.used_moods(ctx.dir.parent, ctx.dir.name)
    p = pl.make(job, avoid)
    (ctx.dir / 'plan.json').write_text(pl.dump(p), encoding='utf-8')
    return f"hook '{p['hook_text']}', mood {p['mood']}, {len(p['beats'])} sentences planned"


def variety_check(ctx: Ctx) -> str:
    """Inline after render: the day's look/mood/pacing/opening must all differ (writes variety.md); notes only."""
    from studio.pro import variety
    probs = variety.check_day(ctx.dir.parent)
    return f'{len(probs)} variety notes (see ../variety.md)' if probs else 'varied'
