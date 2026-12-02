"""Execution entry points for the review section."""
import hashlib
from pathlib import Path

from sections.edit.run import refresh_media_probe, render_pro
from sections.engine.context import Ctx, Hold, _pro_job
from sections.pictures.run import first_line, sources_id
from sections.platform.paths import add_import_paths
from studio.resources import Wait
from studio.state import read_json, write_json

HOLD_HIGH_SHORT = 1


def _sha256(path: Path) -> str:
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()
HOLD_HIGH_LONG = 4


def check_render(ctx: Ctx) -> tuple[bool, str]:
    from sections.base import CheckContext
    from sections.review.checks import technical
    result = technical(CheckContext(ctx.dir))
    return result.ok, result.problems[0].what if result.problems else ''


def review(ctx: Ctx) -> str:
    """Item 6: AI visual review of the finished video; HIGH defects -> ban those pictures, re-pick, re-render (max 2)."""
    from studio.pro import review as rv, visuals as vs
    add_import_paths()
    import comic_video as cv
    banned_f = ctx.dir / 'banned.json'
    banned = set(read_json(banned_f, []) or [])
    rounds = []
    # a long video re-renders for ~2 h per round: at most ONE fix round, so it never misses its 19:00 slot (21 Nov)
    last = 1 if _pro_job(ctx).get('format') == 'long' else 2
    for r in range(last + 1):
        video = ctx.dir / 'video.mp4'
        judged = _sha256(video)                                   # the exact export this round looks at
        res = rv.review(ctx.dir, cv.FF, first_line(ctx))
        if _sha256(video) != judged:
            raise RuntimeError('video.mp4 changed during the visual review - review it again')
        res['video_sha256'] = judged
        rounds.append(res)
        high = [d for d in res['defects'] if d.get('severity') == 'high' and d.get('file') and d.get('mode') not in ('card', 'graphic')]
        if not high or r == last:
            break
        banned |= {d['file'] for d in high}
        write_json(banned_f, sorted(banned))
        v = vs.build(_pro_job(ctx), read_json(ctx.dir / 'plan.json'), sources_id(ctx), cv.FF, banned=banned)
        (ctx.dir / 'visuals.json').write_text(vs.dump(v), encoding='utf-8')
        from studio.pro import matchcheck                         # re-picked pictures are checked like the first ones
        checked = matchcheck.verify(ctx.dir, cv.FF)
        if _pro_job(ctx).get('recipe_id') in ('owner_demo', 'screen_tutorial') and checked['cards']:
            raise Hold('Replacement recordings did not cover every spoken sentence')
        from studio.pro import opening as op                      # re-picked pictures: choose the opening again
        op.check(ctx.dir, first_line(ctx))
        render_pro(ctx)
        ok, err = check_render(ctx)
        if not ok:
            raise RuntimeError('re-render after review failed QC: ' + err)
        try:
            refresh_media_probe(ctx.dir)                          # the edit gate's measurement of the new export
        except FileNotFoundError as exc:
            raise Wait('FFprobe could not be started - install FFmpeg with FFprobe or correct its path') from exc
    write_json(ctx.dir / 'review.json', rounds)
    ctx.log('review_details.md', rv.report(rounds))
    left = [d for d in rounds[-1]['defects'] if d.get('severity') == 'high']
    op_ok = rounds[-1].get('opening_ok')
    # owner, 22 Nov (SilverSafe: 43 serious mismatches, still "finished"): too many serious mismatches = held, not posted
    limit = HOLD_HIGH_LONG if _pro_job(ctx).get('format') == 'long' else HOLD_HIGH_SHORT
    if len(left) > limit:
        raise Hold(f'{len(left)} serious picture mismatches after {len(rounds)} review round(s) (limit {limit}); '
                          f'first: {str(left[0].get("note", ""))[:160]} - see reports/review_details.md')
    return (f"{len(rounds)} review round(s); {len(banned)} pictures replaced; {len(left)} high defects left; "
            f"opening {'shows the first line' if op_ok else 'DOES NOT show the first line' if op_ok is False else 'not judged'}")
