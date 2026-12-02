"""documentary_v2 narration segments (Phase 8.5): a bounded set of sentence segments per beat, each with its display
text, spoken text, applied pronunciation rules, neighbours, and a cache fingerprint over everything that changes the
audio (spoken text, language, model + revision, voice parameters, seed, rule revisions). Assembly uses controlled
gaps outside speech, so one repaired segment never moves the bytes of the others."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from . import lexicon

MIN_WORDS = {'en': 4, 'de': 6}        # shorter fragments make Chatterbox babble: join them to a neighbour in the beat
GAP_SECONDS = {'.': 0.30, '?': 0.36, '!': 0.36, ';': 0.24, ':': 0.24, ',': 0.16}
BEAT_EXTRA = 0.10                      # a beat boundary breathes a little longer
MAX_ATTEMPTS = 3                       # first take + at most two regenerations, then hold for listening/repair
# Apollo DE (27 Nov): both 21-word German takes failed (d03-01 cut off after "zwei Tage", d06-01 lost words) while the
# English voice read 20+ word sentences cleanly. A longer sentence is split at the comma nearest its middle.
MAX_WORDS = {'en': 40, 'de': 16}


def split_long(sentence: str, lang: str) -> list[str]:
    words = sentence.split()
    limit, least = MAX_WORDS.get(lang, 40), MIN_WORDS.get(lang, 4)
    if len(words) <= limit:
        return [sentence]
    cuts = [k + 1 for k, w in enumerate(words[:-1]) if w.endswith((',', ';', ':')) and k + 1 >= least
            and len(words) - (k + 1) >= least]
    if not cuts:
        return [sentence]
    # a colon / semicolon is a stronger pause than a comma: preferred when it is not much farther from the middle
    k = min(cuts, key=lambda c: abs(c - len(words) / 2) - (2.5 if words[c - 1].endswith((':', ';')) else 0))
    return split_long(' '.join(words[:k]), lang) + split_long(' '.join(words[k:]), lang)


def plan(beats: list[dict[str, Any]], lang: str, lex: dict[str, Any] | None = None,
         unit: str = 'sentence') -> list[dict[str, Any]]:
    """-> [{'id': 'b01-01', 'beat_id', 'display', 'spoken', 'rules', 'rule_keys', 'listen', 'prev', 'next', 'gap_after'}].

    unit 'sentence': short takes joined with fixed gaps (the original Chatterbox method).
    unit 'beat': one take per beat, so the voice keeps its own rhythm across sentences (paragraph-level voices,
    Phase 8.10: sentence stitching with fixed gaps and per-sentence levelling was a measured cause of the robotic sound).
    """
    if unit not in ('sentence', 'beat'):
        raise ValueError(f'unknown segment unit {unit!r}')
    lex = lex or lexicon.load(lang)
    raw: list[tuple[str, str]] = []
    for b in beats:
        if unit == 'beat':
            text = ' '.join(str(b['text']).split())
            if text:
                raw.append((str(b['id']), text))
            continue
        sents = [part for x in lexicon.sentences(str(b['text']).strip(), lang) for part in split_long(x, lang)]
        merged: list[str] = []
        for s in sents:
            if merged and (len(s.split()) < MIN_WORDS.get(lang, 4) or len(merged[-1].split()) < MIN_WORDS.get(lang, 4)):
                merged[-1] = merged[-1] + ' ' + s
            else:
                merged.append(s)
        raw += [(str(b['id']), s) for s in merged]
    out: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for k, (beat_id, text) in enumerate(raw):
        counts[beat_id] = counts.get(beat_id, 0) + 1
        ps = lexicon.pieces(text, lang, lex)
        last_char = text.rstrip('"”’\'')[-1:]
        gap = GAP_SECONDS.get(last_char, 0.2)
        if k + 1 < len(raw) and raw[k + 1][0] != beat_id:
            gap += BEAT_EXTRA
        out.append({'id': f'{beat_id}-{counts[beat_id]:02d}', 'beat_id': beat_id, 'display': text,
                    'spoken': lexicon.spoken(ps), 'pieces': ps, 'rules': lexicon.applied(ps),
                    'rule_keys': lexicon.fingerprint_rules(ps, lex), 'listen': lexicon.needs_listening(ps),
                    'prev': raw[k - 1][1] if k else '', 'next': raw[k + 1][1] if k + 1 < len(raw) else '',
                    'gap_after': round(gap if k + 1 < len(raw) else 0.0, 3)})
    joined = ' '.join(s['display'] for s in out)
    if joined.split() != ' '.join(str(b['text']) for b in beats).split():
        raise ValueError('segments do not reproduce the locked script word for word')
    return out


def fingerprint(seg: dict[str, Any], lang: str, voice: dict[str, Any], seed: int) -> str:
    """Cache key: changes when anything that shapes this segment's audio changes, and nothing else."""
    key = {'spoken': seg['spoken'], 'lang': lang, 'model': voice.get('model'), 'model_revision': voice.get('revision'),
           'params': voice.get('params', {}), 'reference': voice.get('reference_sha256'), 'seed': seed,
           'rules': seg.get('rule_keys', []), 'normalizer': lexicon.NORMALIZER_REVISION}
    return hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def expected_seconds(spoken: str, lang: str) -> tuple[float, float]:
    """Plausible duration window for a segment: shorter = words dropped, longer = babble / run-on."""
    words = len(spoken.split())
    chars = len(spoken)
    per = 0.30 if lang == 'en' else 0.34
    lo = max(0.6, words * per * 0.55)
    # Apollo DE pilot (27 Nov): an 8-word sentence (3.5 s of speech) ran on with 3 s of babble and still fitted the
    # old window (words * 0.55 + 1.4 s); measured pilot speech is 2.5-3.3 words/s in both languages
    hi = max(words * 0.5, chars / 12) + 0.8
    return round(lo, 2), round(hi, 2)


def layout(segs: list[dict[str, Any]], durations: dict[str, float], rate: int, lead: float = 0.0) -> list[dict[str, Any]]:
    """Exact sample offsets of every segment in the assembled narration (gaps are silence, outside speech)."""
    t = lead
    out = []
    for s in segs:
        start = int(round(t * rate))
        n = int(round(durations[s['id']] * rate))
        out.append({'id': s['id'], 'offset_samples': start, 'samples': n, 'start': round(start / rate, 4),
                    'end': round((start + n) / rate, 4)})
        t = (start + n) / rate + float(s['gap_after'])
    return out
