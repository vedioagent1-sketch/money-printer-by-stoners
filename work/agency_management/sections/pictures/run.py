"""Execution entry points for the pictures section."""
from pathlib import Path

from sections.engine.context import Ctx, Hold, _pro_job
from sections.platform.paths import add_import_paths
from studio.state import read_json, write_json


def sources_id(ctx: Ctx) -> str:
    """Whose picture folder (work/sources/pro_<id>) the search uses. A "different visuals" copy searches in its main
    Short's folder: the same picture is then the same file, so the main Short's pictures (banned.json) are recognised."""
    return str(_pro_job(ctx).get('copy_of') or ctx.dir.name)


def visuals(ctx: Ctx) -> str:
    """Item 2: per-sentence stills + clips, ranked with SigLIP2 against must_show / must_not_show."""
    from studio.pro import visuals as vs
    add_import_paths()
    import comic_video as cv
    job, p = _pro_job(ctx), read_json(ctx.dir / 'plan.json')
    def progress(action: str, shot: int, query: str) -> None:
        from datetime import datetime
        try:
            write_json(ctx.dir / 'visual_activity.json', dict(action=action, shot=shot, query=query,
                       at=datetime.now().isoformat(timespec='seconds')))
        except OSError:
            pass  # An unavailable dashboard must never interrupt footage collection.
    banned = set(read_json(ctx.dir / 'banned.json', []) or [])   # review rejects, or a "visuals" copy's main pictures
    v = vs.build(job, p, sources_id(ctx), cv.FF, progress=progress, banned=banned)
    (ctx.dir / 'visuals.json').write_text(vs.dump(v), encoding='utf-8')
    from studio.pro import matchcheck                     # owner, 22 Nov: every picture must SHOW what its sentence says
    m = matchcheck.verify(ctx.dir, cv.FF)
    if job.get('recipe_id') in ('owner_demo', 'screen_tutorial') and m['cards']:
        raise Hold(f"Owner footage does not cover {m['cards']} sentence(s) after picture verification")
    return f"{v['on_topic']}; picture check: {m['kept']} kept, {m['rejected']} rejected, {m['cards']} sentences shown as text cards"


def first_line(ctx: Ctx) -> str:
    from studio.pro import plan as pl
    s = pl.sentences(_pro_job(ctx).get('script', ''))
    return str(s[0]) if s else ''


def opening(ctx: Ctx) -> str:
    """Owner rule (20 Nov): before rendering, frame 0 must show the exact thing the first spoken line talks about."""
    from studio.pro import opening as op
    job = _pro_job(ctx)
    archive_candidates = [
        path for path in job.get('images', [])
        if Path(path).name.startswith('shot01_') and not Path(path).stem.endswith('_card')
    ] if job.get('pilot') is True else []
    res = op.check(ctx.dir, first_line(ctx), extra=archive_candidates) if archive_candidates else op.check(ctx.dir, first_line(ctx))
    if res['ok']:
        return f"opening shows: {res.get('thing', '')[:80]} (tile {res['pick']} of {res['candidates']})"
    return f"OPENING NOT PROVEN - no candidate shows '{res.get('thing', '')[:60]}': {res.get('note', '')[:120]}"
