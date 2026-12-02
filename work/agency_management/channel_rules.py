"""What the nightly writer must produce for one day, and the brief it writes from.

* **A channel plan chosen in Setup** (``outputs/onboarding/active.json`` names it): the brief is generated from that
  plan - niche, audience, promise, tone, series, rules - plus the factory's general craft rules. The number of Shorts
  comes from the plan, long videos from its weekly count, and no rule of any other channel applies.
* **No plan chosen yet** (a fresh install before Setup): nothing is written - an empty day. (Until 22 Nov this used the
  original channel's own ``Channel_Brief.md``, so a new installation would have written that channel's videos.)

The writer, the runner and the stages ask this module how many jobs a day has instead of assuming 6.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_SHORTS = 8          # made per day (owner, 22 Nov); how many are POSTED is separate (studio/platforms.py, slots.py)
MAX_LONG_PER_WEEK = 7   # 7 = one long video every day (a long render takes ~2 h)
DATA = Path(os.environ.get('FACTORY_DATA') or HERE.parents[1] / 'outputs')


@dataclass(frozen=True)
class DayPlan:
    brief: str
    short_ids: tuple[str, ...]
    long_id: str | None
    compare_id: str | None          # the Short that must carry a "compare" field (legacy channel only)
    source: str                     # 'plan:<key>' or 'legacy brief'

    recipes: dict = field(default_factory=dict)
    footage_dir: str | None = None

    @property
    def ids(self) -> tuple[str, ...]:
        return self.short_ids + ((self.long_id,) if self.long_id else ())

    @property
    def count(self) -> int:
        return len(self.ids)


def active_key(data: Path | None = None) -> str | None:
    f = (data or DATA) / 'onboarding' / 'active.json'
    try:
        return json.loads(f.read_text(encoding='utf-8')).get('key') or None
    except (FileNotFoundError, ValueError):
        return None


def _profile(key: str, data: Path | None = None):
    import sys
    from onboarding.store import Store
    return Store(data or DATA).channel(key)


CRAFT = """CRAFT RULES (every channel):
- The first sentence names exactly what the first picture shows, and holds the hook (3-8 words, specific name or number).
- One idea per Short; plain spoken sentences only - no headings, lists or stage directions.
- Every video adds something of ours: an argument, a comparison, a timeline, a real document or date. Never just narrate.
- Facts only from sources you checked; mark unproven ideas as theory. Never invent numbers, dates or quotes.
- Each Short of a day uses a different hook formula ("hook_type": statistic, mistake, contrarian, insider, question,
  impossible, receipt) and a different ending ("ending_type": debate, prediction, ranking, challenge, open-loop);
  with more Shorts than formulas, use every formula before repeating one.
- Titles: true, specific, under 60 characters, not the same words as the first line; Shorts titles end with " #Shorts".
- Mark 1-2 punch phrases per script with *STARS*.
LENGTHS: Shorts 50-75 spoken words. Long videos 1100-1250 spoken words, a new reveal every 60-90 seconds.
VISUAL FIELDS: "broll" = 5 (Short) or 12 (long) concrete stock-footage searches, 2-5 words, no names of people or films;
"subject" = optional image-search phrase for real photos of the topic; "cards" = 1 (Short) or 3-4 (long) evidence cards
{"text": "<=12 words", "stamp": "CONFIRMED" | "THEORY" | "DEBUNKED"}; "thumb_text" (long only) = 2-4 word hook.
PACKAGING: "comment_question" (max 90 chars, worded freshly), "description" (line 1 = the comment_question, then 3-4
hashtags, then one line of context, last line "AI narration."), "tags" = 6-10 lowercase search phrases."""


def word_range(recipe_id, fmt):
    from onboarding.recipes import RECIPES
    if fmt == "long":
        return 850, 1250
    if recipe_id == "film_commentary":
        return 45, 85
    lo, hi = RECIPES[recipe_id].seconds
    return int(lo * 2.2), int(hi * 2.8)


def brief_from_profile(p, recommended=None) -> str:
    from onboarding.recipes import RECIPES, for_series
    series = '\n'.join(f'  - {s.name} ({s.format}): {s.promise}' + (f' e.g. "{s.example}"' if s.example else '')
                       for s in p.series)
    series += '\n' + '\n'.join(f'{s.name}: {RECIPES[for_series(s, p, recommended)].writing}' for s in p.series)
    rules = '\n'.join(f'- {r}' for r in p.rules) or '- (none beyond the craft rules)'
    return (f'You write tomorrow\'s videos for the faceless YouTube channel "{p.name or p.niche}".\n'
            f'NICHE: {p.niche}\nAUDIENCE: {p.audience}\nPROMISE OF EVERY EPISODE: {p.promise}\nTONE: {p.tone}\n'
            f'LANGUAGE: {", ".join(p.languages)}\nSERIES (spread the day\'s Shorts across them):\n{series}\n'
            f'PICTURES COME FROM: {", ".join(p.visual_sources)}\nCHANNEL RULES:\n{rules}\n\n{CRAFT}')


def day_plan(tag: str, day: dt.date | None = None, data: Path | None = None) -> DayPlan:
    """The writer's contract for one day (``tag`` = YYYYMMDD)."""
    key = active_key(data)
    profile = _profile(key, data) if key else None
    if profile is None:
        return DayPlan('', (), None, None, 'no plan')      # nothing to write until the owner finishes Setup
    day = day or dt.datetime.strptime(tag, '%Y%m%d').date()
    shorts = tuple(f'S{tag}_{i}' for i in range(1, max(0, min(MAX_SHORTS, profile.shorts_per_day)) + 1))
    long_id = f'L{tag}' if day.weekday() < max(0, min(MAX_LONG_PER_WEEK, profile.long_per_week)) else None   # first N weekdays
    from onboarding.recipes import for_series
    from onboarding.store import Store
    store = Store(data or DATA)
    rec = store.recommendation(key)
    preferred = rec.start_with if rec else None
    assignments = {}
    for i, jid in enumerate(shorts + ((long_id,) if long_id else ())):
        fmt = 'long' if jid == long_id else 'short'
        choices = [s for s in profile.series if s.format == fmt] or profile.series
        if choices:
            series = choices[i % len(choices)]
            assignments[jid] = (series.name, for_series(series, profile, preferred))
    brief = brief_from_profile(profile, preferred)
    for jid, (name, recipe) in assignments.items():
        lo, hi = word_range(recipe, "long" if jid == long_id else "short")
        brief += f"\n{jid}: write for {name} ({recipe}), {lo}-{hi} spoken words. This job's length takes precedence."
    return DayPlan(brief, shorts, long_id, None, f'plan:{key}', assignments, store.answers(key).footage_dir)


def output_spec(plan: DayPlan) -> str:
    shorts = ', '.join(plan.short_ids) or 'none'
    return (f'\n\nOUTPUT: a JSON array of exactly {plan.count} objects - Shorts {shorts}'
            + (f' and the long video {plan.long_id}' if plan.long_id else ' (no long video today)') + '. Each: '
            '{"id","format":"short"|"long","hook_type","ending_type","title","script","comment_question","description",'
            '"tags":[...],"subject","broll":[...],"cards":[...]} (+ "thumb_text" for the long video).')
