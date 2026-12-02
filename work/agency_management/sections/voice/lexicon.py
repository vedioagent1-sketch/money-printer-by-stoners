"""documentary_v2 pronunciation (Phase 8.5): language lexicons and the spoken-text normalizer.

The displayed script is never changed. Every display word becomes one *piece* with its spoken form - the same word,
a lexicon respelling ("Haise" -> "Haze"), or a number/date read out ("1970" -> "nineteen seventy", "17. April" ->
"siebzehnten April"). Matching is whole-token and case-exact (a rule for "Haise" never touches "Haiselton"), the
longest entry wins, and each piece records the rule that changed it, so captions keep the display spelling, the
aligner knows what was actually said, and the evidence shows which rules applied.

Pronunciation status is honest: an entry is 'verified' only with a reference AND a human listening check of the
actual narration. Critical unverified entries that occur in a script are listed for listening - an ASR transcript
that "looks right" never upgrades them."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent / 'lexicons'
NORMALIZER_REVISION = 1
MONTHS = {
    'en': ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
           'November', 'December'),
    'de': ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November',
           'Dezember')}
DATIVE = {'am', 'vom', 'zum', 'seit', 'bis', 'ab', 'Am', 'Vom', 'Zum', 'Seit', 'Bis', 'Ab'}
# "der 3. Versuch" / "beim 2. Mal": a German ordinal after an article or preposition, not a sentence end
ORD_NOM = {'der', 'die', 'das'}
ORD_OBL = {'den', 'dem', 'des', 'am', 'im', 'zum', 'zur', 'vom', 'beim'}


def de_ordinal_context(prev: str, core: str, tail: str, nxt: str) -> str | None:
    """'te' / 'ten' when '<article> 3. <Noun>' is an ordinal, else None."""
    if re.fullmatch(r'\d{1,3}', core) and tail.startswith('.') and nxt[:1].isupper():
        if prev.lower() in ORD_NOM:
            return 'te'
        if prev.lower() in ORD_OBL:
            return 'ten'
    return None
ABBREVIATIONS = {'en': {'Dr.', 'Mr.', 'Mrs.', 'Ms.', 'St.', 'vs.', 'e.g.', 'i.e.', 'U.S.', 'Jr.', 'Sr.', 'No.'},
                 'de': {'z.B.', 'z. B.', 'Dr.', 'St.', 'u.a.', 'bzw.', 'ca.', 'Nr.', 'usw.', 'etc.', 'd.h.', 'Jh.'}}
_CORE = re.compile(r"^([^\w]*)(.*?)([^\w]*)$", re.UNICODE)


@lru_cache(maxsize=8)
def _load(lang: str) -> str:
    path = HERE / f'{lang}.json'
    return path.read_text(encoding='utf-8') if path.exists() else json.dumps({'lang': lang, 'revision': 0, 'entries': []})


def load(lang: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_load(lang))
    for e in data['entries']:
        e.setdefault('case', 'exact')
        e.setdefault('critical', False)
        e.setdefault('status', 'unverified')
        e.setdefault('asr_equivalents', [])
    return data


def split_core(token: str) -> tuple[str, str, str]:
    """'"Haise,"' -> ('"', 'Haise', ',"') - punctuation around a word, never inside it."""
    m = _CORE.match(token)
    assert m
    return m.group(1), m.group(2), m.group(3)


def _num(n: float | int, lang: str, to: str = 'cardinal') -> str:
    from num2words import num2words  # type: ignore[import-untyped]
    return str(num2words(n, lang=lang, to=to))


def _is_year(core: str) -> bool:
    return bool(re.fullmatch(r'(1[1-9]\d\d|20\d\d)', core))


def _number_piece(tokens: list[str], i: int, lang: str) -> tuple[str, str] | None:
    """Spoken form for a numeric token in context -> (spoken, rule) or None."""
    lead, core, tail = split_core(tokens[i])
    nxt = split_core(tokens[i + 1])[1] if i + 1 < len(tokens) else ''
    prev = split_core(tokens[i - 1])[1] if i > 0 else ''
    months = MONTHS.get(lang, ())
    if lang == 'de' and re.fullmatch(r'\d{1,2}', core) and tail.startswith('.') and nxt in months:
        word = _num(int(core), 'de', 'ordinal')                 # "17. April": siebzehnte / siebzehnten
        return word + ('n' if prev in DATIVE else ''), 'date_day_de'
    if lang == 'de' and de_ordinal_context(prev, core, tail, nxt):
        word = _num(int(core), 'de', 'ordinal')                 # "dritte"
        return word + ('n' if de_ordinal_context(prev, core, tail, nxt) == 'ten' else ''), 'ordinal_de'
    if lang == 'en' and re.fullmatch(r'\d{1,2}', core) and nxt in months:
        return ('' if prev.lower() == 'the' else 'the ') + _num(int(core), 'en', 'ordinal') + ' of', 'date_day_en'
    if lang == 'en' and re.fullmatch(r'\d{1,2}(st|nd|rd|th)', core):
        return _num(int(core[:-2]), 'en', 'ordinal'), 'ordinal_en'
    if _is_year(core):                          # 1100-2099 is read as a year ("nineteen seventy")
        return _num(int(core), lang, 'year'), 'year'
    if re.fullmatch(r'\d+', core):
        return _num(int(core), lang), 'cardinal'
    if re.fullmatch(r'\d+[.,]\d+', core):
        value = float(core.replace(',', '.')) if lang == 'de' or ',' not in core else float(core.replace(',', ''))
        return _num(value, lang), 'decimal'
    if re.fullmatch(r'\d+%', core):
        return _num(int(core[:-1]), lang) + (' Prozent' if lang == 'de' else ' percent'), 'percent'
    return None


def pieces(text: str, lang: str, lex: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """One piece per display token: {'display', 'spoken', 'rule', 'critical', 'entry'}; a multi-word lexicon entry
    puts its spoken form on the first token and '' on the others."""
    lex = lex or load(lang)
    tokens = text.split()
    entries = sorted(lex['entries'], key=lambda e: -len(str(e['display']).split()))
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(tokens):
        hit = None
        for e in entries:
            words = str(e['display']).split()
            span = tokens[i:i + len(words)]
            if len(span) < len(words):
                continue
            cores = [split_core(t)[1] for t in span]
            # a core like "Haise's" still matches "Haise" (possessive), nothing else does
            last = cores[-1][:-2] if cores[-1].endswith(("'s", '’s')) else cores[-1]
            cand = cores[:-1] + [last]
            same = cand == words if e['case'] == 'exact' else [c.lower() for c in cand] == [w.lower() for w in words]
            if same:
                hit = (e, span, cores[-1][len(last):])
                break
        if hit:
            e, span, poss = hit
            lead = split_core(span[0])[0]
            tail = split_core(span[-1])[2]
            changed = e['spoken'] != e['display']
            for k, tok in enumerate(span):
                out.append({'display': tok, 'spoken': (lead + e['spoken'] + poss + tail) if k == 0 else '',
                            'rule': f"lex:{e['display']}" if changed else None, 'critical': bool(e['critical']),
                            'entry': e['display'], 'status': e['status']})
            if len(span) > 1:                       # punctuation of the last token belongs to the spoken form
                out[-len(span)]['spoken'] = lead + e['spoken'] + poss + tail
            i += len(span)
            continue
        num = _number_piece(tokens, i, lang)
        if num:
            lead, core, tail = split_core(tokens[i])
            if num[1] in ('date_day_de', 'ordinal_de'):
                tail = tail[1:]                     # the ordinal dot is read, not a sentence end
            out.append({'display': tokens[i], 'spoken': lead + num[0] + tail, 'rule': num[1], 'critical': True,
                        'entry': None, 'status': 'normalized'})
        else:
            out.append({'display': tokens[i], 'spoken': tokens[i], 'rule': None, 'critical': False, 'entry': None,
                        'status': None})
        i += 1
    return out


def spoken(ps: list[dict[str, Any]]) -> str:
    return ' '.join(p['spoken'] for p in ps if p['spoken'])


def applied(ps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{'display': p['display'], 'spoken': p['spoken'], 'rule': p['rule']} for p in ps if p['rule']]


def needs_listening(ps: list[dict[str, Any]]) -> list[str]:
    """Critical lexicon words in this text that no human has verified (numbers are checked by alignment)."""
    seen: list[str] = []
    for p in ps:
        if p['entry'] and p['critical'] and p['status'] != 'verified' and p['entry'] not in seen:
            seen.append(p['entry'])
    return seen


def fingerprint_rules(ps: list[dict[str, Any]], lex: dict[str, Any]) -> list[str]:
    """Rule ids with their revisions: part of a segment's cache key (a changed respelling re-synthesizes)."""
    revs = {e['display']: e.get('revision', 1) for e in lex['entries']}
    return sorted({f"{p['rule']}@{revs.get(p['entry'], NORMALIZER_REVISION)}" for p in ps if p['rule']})


# ---------------------------------------------------------------- sentences
def sentences(text: str, lang: str) -> list[str]:
    """Sentence split that keeps German dates ("17. April 1970"), ordinals and abbreviations whole."""
    tokens = text.split()
    out: list[str] = []
    cur: list[str] = []
    months = MONTHS.get(lang, ())
    for i, tok in enumerate(tokens):
        cur.append(tok)
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ''
        if not nxt:
            break
        core = split_core(tok)[1]
        ends = tok.endswith(('.', '!', '?', '."', '!"', '?"', '.”', '?”', '!”'))
        if not ends:
            continue
        if tok in ABBREVIATIONS.get(lang, set()) or (lang == 'de' and re.fullmatch(r'\d{1,2}', core)
                                                      and split_core(nxt)[1] in months):
            continue
        if lang == 'de' and de_ordinal_context(split_core(tokens[i - 1])[1] if i else '', core, split_core(tok)[2], nxt):
            continue
        if re.fullmatch(r'[A-Z]\.', tok):            # initials: "J. Swigert"
            continue
        if not (nxt[:1].isupper() or nxt[:1].isdigit() or nxt[:1] in '"“„'):
            continue
        out.append(' '.join(cur))
        cur = []
    if cur:
        out.append(' '.join(cur))
    return out
