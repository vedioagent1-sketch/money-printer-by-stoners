"""Execution entry points for the writing section."""
import datetime as dt
import json
from pathlib import Path
from typing import Any

from sections.engine.context import Ctx, _tail
from sections.publish.run import extra_schedule, posted_extras_today
from studio import legacy
from studio.limits import is_limit, raise_if_limit
from studio.state import write_json


def write_day(ctx: Ctx) -> str:
    """daily_writer.main(<day>): Codex -> Claude -> reserve, variety check, long narration.
    A channel whose long videos are comic stories (recipe comic_story) gets a comic job on its long-video days instead:
    the engine researches, writes and draws it (studio/stages_comic.py), its chapters become the Shorts."""
    day = dt.date.fromisoformat(ctx.st['day'])
    import channel_rules
    plan = channel_rules.day_plan(day.strftime('%Y%m%d'), day, data=ctx.cfg.root)
    long_id, recipes = getattr(plan, 'long_id', None), getattr(plan, 'recipes', None) or {}
    if long_id and (recipes.get(long_id) or (None, None))[1] == 'comic_story':
        jobs_dir = ctx.cfg.daily / str(day) / 'jobs'
        have = [p for p in jobs_dir.glob('L*.json')] if jobs_dir.exists() else []
        if have:
            return f'comic job already written: {have[0].stem}'
        series = recipes[long_id][0]
        ids = comic_order(ctx.cfg, f'{series}: the next subject', 1, True, day=day)
        f = jobs_dir / f'{ids[0]}.json'
        spec = json.loads(f.read_text(encoding='utf-8'))
        spec.update(choose_subject=True, series=series)
        write_json(f, spec)
        return f'comic job {ids[0]} (the engine chooses the subject in the {series} series)'
    dw = legacy.daily_writer()
    dw.main(day, defer_long=ctx.cfg.get('pipelines', {}).get('youtube_long') == 'youtube_pro')
    jobs = list((ctx.cfg.daily / str(day) / 'jobs').glob('*.json'))
    if len(jobs) < channel_rules.day_plan(day.strftime('%Y%m%d'), day, data=ctx.cfg.root).count:
        log = Path(ctx.cfg.legacy_log)
        tail = log.read_text(encoding='utf-8').splitlines()[-6:] if log.exists() else []
        text = '\n'.join(tail)
        if is_limit(text):
            raise_if_limit('codex/claude', text, fallback_minutes=ctx.cfg.limit_wait_minutes or 60)
        raise RuntimeError(f'writer made {len(jobs)} of 6 jobs: ' + _tail(text, 500))
    return f'{len(jobs)} jobs'


def order(cfg: Any, topic: str, n: int = 2, post: bool = True, fmt: str = "short", seconds: int | None = None, style: str = "auto", look: str | None = None, profile: str | None = None, daily: bool = False) -> list[str]:
    """Special videos on a topic (YouTube only): Shorts or long videos, custom length/style/look.
    At most cfg.max_extra_posts posted per day (inauthentic-content rule); long videos at most 2 per order.
    ``profile="documentary_v2"`` (Phase 8, opt-in): a factual documentary Short written by the documentary writer."""
    if profile == 'comic_story_v1':                  # a daily long video (+ its Shorts), not a special extra
        return comic_order(cfg, topic, n, post)
    n = max(1, min(2 if fmt == 'long' else 5, int(n)))
    if post and len(posted_extras_today(cfg)) + n > cfg.max_extra_posts:
        raise ValueError(f'limit: at most {cfg.max_extra_posts} special videos posted per day on top of the daily 6')
    if profile:
        return documentary_order(cfg, topic, n, post, seconds, profile, daily=daily)
    dw = legacy.daily_writer()
    jobs = dw.write_extra(topic, n, fmt=fmt, seconds=seconds, style=style, look=look)
    for j, at in zip(jobs, extra_schedule(len(jobs), post)):
        f = cfg.extra / str(dt.date.today()) / 'jobs' / f"{j['id']}.json"
        spec = json.loads(f.read_text(encoding='utf-8-sig'))
        spec.update(post=post, publish_at=at)
        write_json(f, spec)
    return [j['id'] for j in jobs]


def comic_order(cfg: Any, topic: str, n: int = 1, post: bool = True, day: dt.date | None = None) -> list[str]:
    """comic_story_v1: one long illustrated video per id about `topic` (its chapters become Shorts later, in the
    engine). Saved with the Daily jobs, so posting follows the owner's YouTube posting times. The engine researches
    and writes it (studio/stages_comic.py) - nothing is written here but the order."""
    topic = ' '.join(str(topic or '').split())
    if not 3 <= len(topic) <= 200:
        raise ValueError('topic: 3-200 characters')
    day = day or dt.date.today()
    jobs_dir = cfg.daily / str(day) / 'jobs'
    dw = legacy.daily_writer()
    ids = dw.reserve_ids(jobs_dir, 'L', day.strftime('%Y%m%d'), 1, max(1, min(2, int(n))))
    for jid in ids:
        write_json(jobs_dir / f'{jid}.json', {'id': jid, 'format': 'long', 'profile': 'comic_story_v1', 'topic': topic,
                                              'title': topic[:100], 'topic_kind': 'illustrated',
                                              'recipe_id': 'ai_image_story', 'post': post,
                                              'created': dt.datetime.now().isoformat(timespec='seconds')})
    return [str(i) for i in ids]


def documentary_order(cfg: Any, topic: str, n: int, post: bool, seconds: int | None, profile_name: str,
                      daily: bool = False) -> list[str]:
    """documentary_v2 special order: one validated documentary job per id (P1 writer), saved with its profile.
    daily=True (owner's explicit choice, e.g. Phase 8 pilots) saves it with the Daily jobs of the configured root, so the
    engine also makes its language copy; otherwise it is a special (Extra) video, YouTube only."""
    from sections.setup import profile as profiles
    from . import documentary
    if profiles.requested({'profile': profile_name}) != profiles.DOCUMENTARY_V2:
        raise ValueError(f'unknown profile {profile_name}')
    lo, hi = profiles.PROFILES[profiles.DOCUMENTARY_V2]['target_seconds']
    secs = max(lo, min(hi, int(seconds or (lo + hi) // 2)))
    dw = legacy.daily_writer()
    day = dt.date.today()
    base = cfg.daily if daily else cfg.extra
    other = (cfg.extra if daily else cfg.daily) / str(day)
    jobs_dir = base / str(day) / 'jobs'
    # an id is unique across Daily AND Extra of the day (26 Nov: a Daily pilot got the id of an Extra video)
    ids = [j for j in dw.reserve_ids(jobs_dir, 'S', day.strftime('%Y%m%d'), 6, n + 6)
           if not (other / 'jobs' / f'{j}.json').exists() and not (other / j).exists()][:n]
    recent = [str(json.loads(f.read_text(encoding='utf-8-sig')).get('title') or '') for f in sorted(cfg.extra.glob('*/jobs/*.json'))[-30:]]
    out = []
    style = _channel_style(cfg)
    writing_profile = _channel_writing_profile(cfg)
    for jid, at in zip(ids, extra_schedule(n, post)):
        job = documentary.write(topic, jid, secs, 'en', recent, style=style, creative_profile=writing_profile)
        job.update(post=post, publish_at=at, out_dir=str(base / str(day)), extra_topic=topic)
        documentary.save(job, jobs_dir)
        out.append(jid)
    return out


def _channel_writing_profile(cfg: Any) -> str | None:
    """The active channel's explicitly chosen creative writing profile (Phase 9.2 P1), or None (documentary writer)."""
    try:
        from onboarding import service
        from onboarding.store import Store
        from sections.setup import presets
        store = Store(cfg.root)
        key = service.active(store)
        prefs = presets.current(store.channel_dir(key)) if key else None
        wp = presets.resolve(prefs).get('writing_profile') if prefs and int(prefs.get('version', 0)) > 0 else None
        return str(wp) if wp else None
    except (OSError, ValueError):
        return None


def _channel_style(cfg: Any) -> str:
    """The active channel's chosen style as a writing brief (Phase 8.10), or '' when none is saved."""
    try:
        from onboarding import service
        from onboarding.store import Store
        from sections.setup import presets
        store = Store(cfg.root)
        key = service.active(store)
        prefs = presets.current(store.channel_dir(key)) if key else None
        return str(presets.resolve(prefs)['writing_brief']) if prefs and int(prefs.get('version', 0)) > 0 else ''
    except (OSError, ValueError):
        return ''
