"""Write the narration for a checked pitch - in the channel's voice, from the pitch's own facts and sources only."""
from __future__ import annotations

import re
from typing import Callable

from .models import ChannelProfile
from .pitch import Pitch

WORDS_PER_SECOND = 2.5          # Chatterbox narration measured at ~150 words a minute

PROMPT = """Write the narration for one faceless YouTube video.
Channel promise: {promise}. Tone: {tone}. Audience: {audience}.
Episode: "{title}" - the viewer's question: "{question}".
Central fact: {claim}
Sources (use ONLY facts these support): {sources}
Shots in order (the first is on screen when the first line is spoken): {shots}
Rules:
- {words_lo}-{words_hi} words, spoken English, short sentences. Every word is READ ALOUD by a voice.
- The FIRST sentence is said to the viewer and is about the very thing the opening shot shows ("{opening}"), named
  naturally - e.g. "This is the cabin where three astronauts died." It is never a description of a photo or shot.
- No stage directions, shot descriptions or camera notes anywhere ("Photo of", "Cut to", "Close-up", "We see",
  "Next, the ..."): the pictures change by themselves; the narration only talks about the subject.
- Never state a number, date or name the sources do not support. Mark 1-3 punch phrases with *stars*.
- End with a one-line question viewers can answer in a comment.
{rules}
Reply with ONLY this JSON:
{{"title": "<max 70 chars, no hashtags>", "hook_text": "<2-6 words for the opening card>", "script": "...",
  "description": "<2 short lines for the video description>", "tags": ["<5 search tags>"]}}"""


class ScriptError(ValueError):
    pass


def bounds(seconds: int) -> tuple[int, int]:
    target = seconds * WORDS_PER_SECOND
    return int(target * .8), int(target * 1.15)


# Sentences that are instructions to an editor, not words for a listener.
DIRECTION = re.compile(r'(?:^|(?<=[.!?]\s))(?:photo|image|picture|shot|footage|clip|close-up|closeup|cut to|we see|on screen|'
                       r'cutaway|title card|b-roll|camera|zoom|pan to|fade|next,? the)\b', re.I)


def check(data: dict, pitch: Pitch) -> dict:
    script = re.sub(r'\s+', ' ', str((data or {}).get('script', ''))).strip()
    lo, hi = bounds(pitch.seconds)
    n = len(re.sub(r'\*', '', script).split())
    if not lo <= n <= hi:
        raise ScriptError(f'script has {n} words, wants {lo}-{hi}')
    hit = DIRECTION.search(script)
    if hit:
        sentence = script[hit.start():].split('.')[0][:80]
        raise ScriptError(f'stage direction read aloud: "{sentence}" - talk about the subject, never describe the shot')
    # strip hashtags (#shorts), never a value that starts with # (#N/A, #REF!, #1)
    title = re.sub(r'\s+', ' ', re.sub(r'(?<!\S)#[A-Za-z]\w*(?=\s|$)', '', str(data.get('title') or pitch.title))).strip()[:70] or pitch.title
    tags = [re.sub(r'[^\w ]', '', str(t)).strip().lower() for t in (data.get('tags') or [])][:5]
    credits = '\n'.join(f'Source: {s["title"] or s["url"]} - {s["url"]}' for s in pitch.sources)
    pictures = sorted({f'{s.best["credit"]} ({s.best["licence"].split(";")[0]})' for s in pitch.shots if s.best})
    description = (str(data.get('description') or '').strip()[:400] + '\n\n' + credits +
                   ('\nPictures: ' + '; '.join(pictures) if pictures else '') + '\nAI narration.').strip()
    return {'title': title, 'hook_text': str(data.get('hook_text') or '')[:40], 'script': script,
            'description': description[:4500], 'tags': [t for t in tags if t]}


def write(profile: ChannelProfile, pitch: Pitch, ask: Callable[[str], dict] | None = None, attempts: int = 3) -> dict:
    if ask is None:
        from studio.pro.ai import ask as ai_ask
        ask = lambda prompt: ai_ask(prompt, effort='low')     # noqa: E731
    lo, hi = bounds(pitch.seconds)
    prompt = PROMPT.format(promise=profile.promise, tone=profile.tone or 'clear and curious', audience=profile.audience,
                           title=pitch.title, question=pitch.viewer_question, claim=pitch.claim,
                           sources='; '.join(f'{s["title"]} <{s["url"]}>' for s in pitch.sources),
                           shots=' | '.join(f'{i + 1}. {s.what} ({s.role})' for i, s in enumerate(pitch.shots)),
                           opening=pitch.shots[0].what, words_lo=lo, words_hi=hi,
                           rules='\n'.join(f'- {r}' for r in profile.rules))
    from .recipes import RECIPES
    prompt += '\n' + RECIPES[pitch.format_id].writing
    last = None
    for _ in range(attempts):
        try:
            return check(ask(prompt), pitch)
        except ScriptError as exc:
            last = exc
            prompt += f'\nYour previous answer was rejected: {exc}. Fix it.'
    raise last
