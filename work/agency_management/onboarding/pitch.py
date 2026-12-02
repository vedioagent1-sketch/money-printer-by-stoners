"""Pitch three episodes and check each one BEFORE a script is written or a voice recorded.

A pitch is only worth producing when three things hold, and each is checked against the real world, not assumed:

1. its central claim is backed by a source that actually opens;
2. the picture the first line names (the opening) exists and may be reused;
3. most of its evidence shots can be found.

Diagram shots count as feasible without a search: the factory draws them. Verdicts are ``ready`` / ``weak`` /
``reject`` with plain reasons; pitches are ranked by those checks only - there is no invented "viral score".
"""
from __future__ import annotations

import re
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Callable

from . import archive
from .catalog import BY_ID as FORMATS
from .models import ChannelProfile, now_iso

ROLES = ('evidence', 'illustration', 'diagram')

PROMPT = """You pitch episodes for a faceless YouTube channel.
Channel: {name} - niche "{niche}". Audience: {audience}. Promise: {promise}.
Series: {series}
Production format chosen: {format_name} ({length}). Pictures come from: {sources}.

Stay inside the channel niche for every pitch. Never substitute a neighbouring franchise.
Pitch THREE episodes. Each must answer a real question viewers bring, rest on facts you can cite from a source page you
actually opened (use web search), and open on ONE concrete picture that shows what the first spoken line names.
Shots: 3-6, the first is the opening. role = evidence (a real photo/document that must exist), illustration, or diagram
(drawn by the factory: maps, timelines, labelled mechanisms). Search words in "query" must find that exact picture in a
public archive (e.g. NASA image library, Wikimedia Commons).
Reply with ONLY this JSON:
{{"pitches": [{{"title": "<max 70 chars>", "viewer_question": "<the question as a viewer would type it>",
  "claim": "<the one central fact, one sentence>", "why": "<why this deserves production, one sentence>",
  "seconds": <20-75 for a Short, 300-480 for a long video>,
  "sources": [{{"url": "https://...", "title": "<page title>"}}],
  "shots": [{{"what": "<what the viewer sees>", "role": "evidence|illustration|diagram", "query": "<archive search words>"}}]}}]}}"""


@dataclass
class Shot:
    what: str
    role: str
    query: str
    found: int = 0
    best: dict | None = None


@dataclass
class Pitch:
    title: str
    viewer_question: str
    claim: str
    why: str
    seconds: int
    format_id: str
    sources: list[dict]
    shots: list[Shot]
    verdict: str = 'unchecked'          # ready | weak | reject
    reasons: list[str] = field(default_factory=list)
    sources_ok: int = 0
    checked_at: str = ''
    series_name: str = ''

    def to_dict(self) -> dict:
        return asdict(self)


class PitchError(ValueError):
    pass


def _txt(v, n):
    return re.sub(r'\s+', ' ', str(v or '')).strip()[:n]


def parse(raw: dict, format_id: str) -> list[Pitch]:
    """Validate the AI's pitches. Anything malformed is dropped; fewer than one usable pitch is an error."""
    fmt = FORMATS.get(format_id) or FORMATS['archive_short']
    lo, hi = (300, 480) if fmt.length == 'long' else (20, 75)
    out = []
    for p in (raw or {}).get('pitches') or []:
        if not isinstance(p, dict):
            continue
        shots = [Shot(_txt(s.get('what'), 160), s.get('role') if s.get('role') in ROLES else 'illustration', _txt(s.get('query'), 80))
                 for s in p.get('shots') or [] if isinstance(s, dict) and _txt(s.get('query'), 80)][:6]
        sources = [{'url': _txt(s.get('url'), 300), 'title': _txt(s.get('title'), 120)} for s in p.get('sources') or []
                   if isinstance(s, dict) and str(s.get('url', '')).startswith('https://')][:4]
        if not _txt(p.get('title'), 70) or not shots or not sources:
            continue
        try:
            seconds = max(lo, min(hi, int(p.get('seconds') or lo)))
        except (TypeError, ValueError):
            seconds = lo
        out.append(Pitch(_txt(p['title'], 70), _txt(p.get('viewer_question'), 160), _txt(p.get('claim'), 240),
                         _txt(p.get('why'), 240), seconds, fmt.id, sources, shots))
    if not out:
        raise PitchError('no usable pitch: each needs a title, a source link and at least one shot')
    return out[:3]


def url_opens(url: str, timeout: float = 15) -> bool:
    req = urllib.request.Request(url, headers={'User-Agent': archive.UA}, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 400
    except Exception:
        return False


def verify(p: Pitch, niche: str, opens: Callable[[str], bool] = url_opens,
           find: Callable[..., list] = archive.find, owner_clips: int = 0) -> Pitch:
    """Check sources and shots. For a format built on the owner's recordings, shots are covered by those recordings
    (counted, never searched for in archives) - and with no recordings the pitch cannot open on anything."""
    reasons = []
    own = FORMATS[p.format_id].needs_owner if p.format_id in FORMATS else ''
    p.sources_ok = sum(1 for s in p.sources if opens(s['url']))
    if not p.sources_ok:
        reasons.append('No source link opens - the central claim is unsupported')
    elif p.sources_ok < len(p.sources):
        reasons.append(f'{len(p.sources) - p.sources_ok} of {len(p.sources)} source links do not open')
    prefer_nasa = archive.is_space_topic(f'{niche} {p.title} {p.claim}')
    for s in p.shots:
        if s.role == 'diagram':
            s.found = 1                                   # drawn by the factory itself
            continue
        if own:
            s.found = owner_clips
            continue
        assets = find(s.query, prefer_nasa=prefer_nasa, limit=4)
        s.found = len(assets)
        s.best = assets[0].to_dict() if assets else None
    opening = p.shots[0]
    evidence = [s for s in p.shots if s.role == 'evidence']
    covered = sum(1 for s in evidence if s.found)
    if own and not owner_clips:
        reasons.append(f'Needs {own}: none supplied yet')
    elif not opening.found:
        reasons.append(f'Opening picture not found ("{opening.query}") - the first line could not be shown')
    if evidence and own:
        reasons.append(f'{covered and len(evidence)} of {len(evidence)} shots covered by your {owner_clips} recordings')
    elif evidence:
        reasons.append(f'{covered} of {len(evidence)} evidence shots found in public archives')
    missing = [s.what for s in p.shots if not s.found][:3]
    if missing:
        reasons.append('Missing: ' + '; '.join(missing))
    if not p.sources_ok or not opening.found:
        p.verdict = 'reject'
    elif evidence and covered / len(evidence) < .6:
        p.verdict = 'weak'
    else:
        p.verdict = 'ready'
    p.reasons, p.checked_at = reasons, now_iso()
    return p


def rank(pitches: list[Pitch]) -> list[Pitch]:
    order = {'ready': 0, 'weak': 1, 'reject': 2, 'unchecked': 3}
    coverage = lambda p: sum(1 for s in p.shots if s.found) / max(1, len(p.shots))
    return sorted(pitches, key=lambda p: (order[p.verdict], -p.sources_ok, -coverage(p)))


def propose(profile: ChannelProfile, format_id: str, ask: Callable[[str], dict] | None = None) -> list[Pitch]:
    fmt = FORMATS.get(format_id) or FORMATS['archive_short']
    if ask is None:
        from studio.pro.ai import ask as ai_ask
        ask = lambda prompt: ai_ask(prompt, tools=('WebSearch', 'WebFetch'), timeout=20 * 60)   # noqa: E731
    prompt = PROMPT.format(name=profile.name or profile.niche, niche=profile.niche, audience=profile.audience,
                           promise=profile.promise, series='; '.join(f'{s.name}: {s.promise}' for s in profile.series),
                           format_name=fmt.name, length=fmt.length, sources=', '.join(profile.visual_sources))
    from .recipes import RECIPES
    recipe = RECIPES[fmt.id]
    prompt += f"\nUse this production recipe: {recipe.writing} Sources: {recipe.sources}."
    if fmt.id in ('motion_graphics', 'animated_diagram', 'ai_image_story'):
        prompt += " Plan original diagram or labelled illustration shots as role=diagram. Cite real sources for the claims."
    if fmt.id in ('owner_demo', 'screen_tutorial'):
        prompt += " Every evidence shot must be visible in the owner's recordings."
    return parse(ask(prompt), fmt.id)
