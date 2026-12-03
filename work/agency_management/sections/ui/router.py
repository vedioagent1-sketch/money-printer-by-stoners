"""Every dashboard route, its method and its access class, in one table.

The gateway in ``dashboard.H`` looks a request up here before any handler runs: an unknown path or method is refused
(404 / 405), a public route needs no session, everything else needs the owner's session, and every POST also needs
Origin + CSRF (sections/ui/security.py). The handlers themselves stay in ``routes_*.py`` / ``onboarding/web.py``.
``tests/sections/test_dashboard_security.py`` checks that this table and the handlers agree.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

VID = r'[SL]\d{8}(?:_\d+)?(?:_[A-Z]{2})?'
DAY = r'\d{4}-\d{2}-\d{2}'
SEG = r'[A-Za-z0-9_.-]+'


@dataclass(frozen=True)
class Route:
    method: str
    pattern: str
    access: str                 # public | page | api | media
    purpose: str

    def matches(self, method: str, path: str) -> bool:
        return self.method == method and re.fullmatch(self.pattern, path) is not None


ROUTES: tuple[Route, ...] = (
    # public: the login page and what it needs
    Route('GET', r'/login', 'public', 'login page'),
    Route('GET', r'/static/(?:login\.(?:js|css)|css/factory-brand\.css|favicon\.svg)', 'public', 'login page script, style and icon'),
    Route('POST', r'/api/v2/session/login', 'public', 'owner login (rate limited)'),
    # owner pages
    Route('GET', r'/', 'page', 'dashboard'),
    Route('GET', r'/index\.html', 'page', 'dashboard'),
    Route('GET', r'/static/' + SEG + r'(?:/' + SEG + r')*', 'page', 'dashboard scripts, styles and icons'),
    # v2
    Route('POST', r'/api/v2/session/logout', 'api', 'end the session'),
    Route('GET', r'/api/v2/session', 'api', 'session check'),
    Route('GET', r'/api/v2/releases', 'api', 'release queue'),
    Route('GET', r'/api/v2/assistant/claude', 'api', 'Assistant > Ask Claude: the conversation'),
    Route('POST', r'/api/v2/assistant/claude(?:/clear)?', 'api', 'Assistant > Ask Claude: send a message / clear'),
    Route('POST', r'/api/v2/releases/(?:decision|reconcile|replace)', 'api', 'release decisions (revision-checked)'),
    Route('GET', r'/api/v2/quality', 'api', 'recorded gate problems across videos'),
    Route('GET', r'/api/v2/jobs/detail', 'api', 'evidence, gate history and repair options of one video'),
    Route('POST', r'/api/v2/repairs', 'api', 'controlled repair (retry, rerun from a stage, re-probe, override)'),
    Route('POST', r'/api/v2/editorial/authorize', 'api', 'exceptional owner script sign-off'),
    Route('GET', r'/api/v2/voice', 'api', 'narration listening review of one video'),
    Route('GET', r'/api/v2/voice/audio', 'media', 'narration audio of one video (byte ranges)'),
    Route('POST', r'/api/v2/voice/(?:decision|regenerate)', 'api', 'owner listening verdict / new take of a segment'),
    Route('GET', r'/api/v2/(?:capabilities|catalog|hardware)', 'api', 'stored capability evidence, catalog, live hardware'),
    Route('POST', r'/api/v2/capabilities/(?:scan|benchmark)', 'api', 'owner-started scan / background benchmark'),
    Route('GET', r'/api/v2/operations/[0-9a-f]{12}', 'api', 'background operation status'),
    Route('GET', r'/api/v2/(?:engine|config|audit)', 'api', 'engine state, effective redacted configuration, history'),
    Route('POST', r'/api/v2/engine/control', 'api', 'start / pause / resume the engine'),
    Route('GET', r'/api/v2/production-floor', 'api', 'Factory Floor artwork and render evidence'),
    Route('GET', r'/api/v2/production-floor/image', 'media', 'owner-only generated artwork thumbnail'),
    Route('GET', r'/api/v2/render-profile', 'api', 'rendering profile, live HMA prerequisite and owner instructions'),
    Route('POST', r'/api/v2/render-profile', 'api', 'owner selects the rendering profile (HMA / SAFE / RESTRICTED-COOL)'),
    # legacy GET API
    Route('GET', r'/api/onboarding(?:/' + SEG + r'){0,2}', 'api', 'Setup state'),
    Route('GET', r'/api/platforms', 'api', 'platform settings and emergency stop state'),
    Route('GET', r'/api/writer', 'api', 'writer status'),
    Route('GET', r'/api/sections/' + SEG, 'api', 'section gate results'),
    Route('GET', r'/api(?:/' + SEG + r')*/(?:active|state|caps)', 'api', 'state / activity / production options'),
    Route('GET', r'/api/video/' + SEG, 'api', 'video detail'),
    # media
    Route('GET', r'/pilot-video/' + SEG + '/' + SEG, 'media', 'Setup pilot video'),
    Route('GET', r'/pilot-opening/' + VID, 'media', 'Owner-only qualified comic opening proof'),
    Route('GET', r'/setup-reference/' + SEG, 'media', 'Setup reference video'),
    Route('GET', r'/preset-media/(?:voices|styles)/' + SEG, 'media', 'voice and style preset previews'),
    Route('GET', r'/(?:screening|preview|flow)/' + SEG, 'media', 'screening, preview, flow'),
    Route('GET', r'/source-clip/' + SEG + '/' + SEG, 'media', 'source clip'),
    Route('GET', r'/source-image/' + SEG + '/' + SEG + '/' + SEG, 'media', 'source picture'),
    Route('GET', r'/download/' + SEG + '/' + SEG, 'media', 'download'),
    Route('GET', r'/(?:frame|sheet)/' + SEG + '/' + SEG, 'media', 'first frame / contact sheet'),
    # legacy POST
    Route('POST', r'/api/onboarding(?:/' + SEG + r'){1,2}', 'api', 'Setup actions'),
    Route('POST', r'/api/writer', 'api', 'write today\'s scripts now'),
    Route('POST', r'/api/platforms', 'api', 'platform settings'),
    Route('POST', r'/api/approve', 'api', 'approve / reject / revoke'),
    Route('POST', r'/api/publishing', 'api', 'emergency stop'),
    Route('POST', r'/api/extra', 'api', 'special order'),
    Route('POST', r'/api/extra_post', 'api', 'post a create-only special (release check applies)'),
)


def find(method: str, path: str) -> Route | None:
    return next((r for r in ROUTES if r.matches(method, path)), None)


def known_path(path: str) -> bool:
    return any(re.fullmatch(r.pattern, path) for r in ROUTES)
