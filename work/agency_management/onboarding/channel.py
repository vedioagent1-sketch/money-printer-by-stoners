"""Turn one sentence ("My niche is space history") into an editable channel plan.

One AI call drafts the plan; everything it returns is validated and normalised here, so a sloppy or hostile answer
cannot put unexpected fields, absurd numbers or unknown visual sources into the profile. The guesses the planner made
are returned as ``assumptions`` so the dashboard can show them for the owner to correct.
"""
from __future__ import annotations

import re
from typing import Callable

from .models import ChannelProfile, Series

VISUAL_SOURCES = {
    'archive': 'public archives: historical photographs, documents, official images',
    'stock': 'free stock footage and photos (Pexels, Pixabay)',
    'film': 'clips and stills from films, series or trailers (commentary)',
    'owner_footage': "the owner's own camera recordings",
    'screen': 'screen recordings of software',
    'diagram': 'diagrams, maps, timelines and charts drawn by the factory',
    'ai_image': 'AI-generated illustrations (labelled as such)',
}
LANGS = re.compile(r'^[a-z]{2}$')

PROMPT = """You plan faceless YouTube channels. A new owner wrote: "{niche}".
Design ONE channel for that niche that a small team with a laptop can run. Be concrete and honest; do not promise
growth. Reply with ONLY this JSON:
{{"name": "<channel name idea, max 40 chars>",
 "audience": "<who watches and what they already know, one sentence>",
 "promise": "<the channel's promise to the viewer, one sentence, specific>",
 "tone": "<voice and attitude, max 12 words>",
 "series": [{{"name": "<recurring series name>", "promise": "<what every episode delivers>", "format": "short|long",
             "example": "<one concrete episode title>"}}],
 "visual_sources": ["<ordered best-first, from: {sources}>"],
 "rules": ["<1-4 editorial rules specific to this niche, e.g. how to label reconstructions>"],
 "assumptions": ["<each guess you made about the owner that they should confirm, max 5>"]}}
Give 2-4 series. For visual_sources list ONLY the 1-4 sources this niche is really shown with, strongest first;
leave out anything the niche does not need (a history channel needs no screen recordings)."""
MAX_SOURCES = 4


class PlanError(ValueError):
    """The AI answer could not be turned into a usable plan."""


def clean_niche(text: str) -> str:
    niche = re.sub(r'^\s*(my\s+niche\s+is|niche\s*:)\s*', '', text or '', flags=re.I).strip().strip('."\'')
    if not 2 <= len(niche) <= 120:
        raise PlanError('Describe the niche in 2-120 characters, for example "space history".')
    return niche


def _text(value, limit: int) -> str:
    """Collapse whitespace and cap the length at a word boundary (a name cut mid-word looks broken)."""
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(' ', 1)[0] if ' ' in text[:limit + 1] else text[:limit]
    return cut[:limit].rstrip(' :;,.-–—')


def build_profile(niche: str, raw: dict, languages: list[str] | None = None) -> ChannelProfile:
    """Validate an AI draft into a ChannelProfile. Raises PlanError when the essentials are missing."""
    if not isinstance(raw, dict):
        raise PlanError('the planner did not return an object')
    series = []
    for item in raw.get('series') or []:
        if isinstance(item, dict) and _text(item.get('name'), 60) and _text(item.get('promise'), 200):
            series.append(Series(name=_text(item['name'], 60), promise=_text(item['promise'], 200),
                                 format='long' if str(item.get('format', '')).lower() == 'long' else 'short',
                                 example=_text(item.get('example'), 120)))
    sources = [s for s in dict.fromkeys(str(s).strip().lower() for s in raw.get('visual_sources') or []) if s in VISUAL_SOURCES][:MAX_SOURCES]
    promise = _text(raw.get('promise'), 240)
    if not promise or not series or not sources:
        raise PlanError('the plan needs a promise, at least one series and at least one usable visual source')
    langs = [l for l in (languages or ['en']) if LANGS.match(l)] or ['en']
    return ChannelProfile(
        niche=niche, name=_text(raw.get('name'), 40), audience=_text(raw.get('audience'), 240), promise=promise,
        tone=_text(raw.get('tone'), 100), languages=langs, series=series[:4], visual_sources=sources,
        shorts_per_day=1, long_per_week=1 if any(s.format == 'long' for s in series) else 0,
        rules=[_text(r, 200) for r in (raw.get('rules') or [])[:4] if _text(r, 200)],
        assumptions=[_text(a, 200) for a in (raw.get('assumptions') or [])[:5] if _text(a, 200)])


def propose(text: str, ask: Callable[[str], dict] | None = None, languages: list[str] | None = None) -> ChannelProfile:
    """Draft a channel plan for a niche. ``ask`` takes a prompt and returns parsed JSON (injected in tests)."""
    niche = clean_niche(text)
    if ask is None:
        from studio.pro.ai import ask as ai_ask
        ask = lambda prompt: ai_ask(prompt, effort='low')    # noqa: E731 - one cheap call, split across hosts by ai.ask
    prompt = PROMPT.format(niche=niche.replace('"', "'"), sources=', '.join(VISUAL_SOURCES))
    return build_profile(niche, ask(prompt), languages)
