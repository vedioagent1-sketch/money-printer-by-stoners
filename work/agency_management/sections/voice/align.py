"""documentary_v2 alignment (Phase 8.5): Whisper words of the final narration (voice only, never the music mix) are
aligned to the expected tokens by edit distance, not by "word match". Accepted equivalences are explicit: number
forms (1970 / nineteen seventy), compounds written apart (spacesuit / space suit), German ordinal endings, and the
lexicon's own homophones (Haise / Hayes). Everything else is counted (substitution / deletion / insertion) and
flagged by segment, so repair can target the segment and the timings of the display words come from real speech.

Accuracy is a diagnostic. It never verifies pronunciation: critical lexicon words stay 'needs listening' however
well the transcript matches, and no flag here is ever turned into a pass for delivery or naturalness."""
from __future__ import annotations

import difflib
import re
from typing import Any

from . import lexicon

ALIGNER_REVISION = 7
REPAIR_SEVERITIES = ('critical', 'high')
FUNCTION_WORDS = {'the', 'a', 'an', 'and', 'or', 'of', 'to', 'in', 'on', 'uh', 'um', 'er', 'ah', 'so', 'is', 'it',
                  'der', 'die', 'das', 'und', 'oder', 'ein', 'eine', 'äh', 'ähm', 'im', 'am', 'zu'}


def koelner(word: str) -> str:
    """Kölner Phonetik (German sound code): words that sound alike get the same code ('Sweigert' / 'Zweigart')."""
    w = word.lower().replace('ä', 'a').replace('ö', 'o').replace('ü', 'u').replace('ß', 's')
    w = re.sub(r'[^a-z]', '', w)
    out = []
    for i, c in enumerate(w):
        prev = w[i - 1] if i else '#'                  # '#' never matches a letter set ('' in 'csz' is True)
        nxt = w[i + 1] if i + 1 < len(w) else '#'
        if c in 'aeijouy':
            code = '0'
        elif c == 'h':
            code = ''
        elif c == 'b' or (c == 'p' and nxt != 'h'):
            code = '1'
        elif c in 'dt':
            code = '8' if nxt in 'csz' else '2'
        elif c in 'fvw' or (c == 'p' and nxt == 'h'):
            code = '3'
        elif c in 'gkq':
            code = '4'
        elif c == 'c':
            if i == 0:
                code = '4' if nxt in 'ahkloqrux' else '8'
            else:
                code = '8' if prev in 'sz' or nxt not in 'ahkoqux' else '4'
        elif c == 'x':
            code = '8' if prev in 'ckq' else '48'
        elif c == 'l':
            code = '5'
        elif c in 'mn':
            code = '6'
        elif c == 'r':
            code = '7'
        elif c in 'sz':
            code = '8'
        else:
            code = ''
        out.append(code)
    joined = ''.join(out)
    dedup = ''.join(ch for k, ch in enumerate(joined) if k == 0 or ch != joined[k - 1])
    return dedup[:1] + dedup[1:].replace('0', '')


def soundex(word: str) -> str:
    w = re.sub(r'[^a-z]', '', word.lower())
    if not w:
        return ''
    codes = {**dict.fromkeys('bfpv', '1'), **dict.fromkeys('cgjkqsxz', '2'), **dict.fromkeys('dt', '3'), 'l': '4',
             **dict.fromkeys('mn', '5'), 'r': '6'}
    out, last = w[0], codes.get(w[0], '')
    for c in w[1:]:
        code = codes.get(c, '')
        if code and code != last:
            out += code
        if c not in 'hw':
            last = code
    return (out + '000')[:4]


def sounds_like(heard: str, targets: list[str], lang: str) -> bool:
    code = koelner if lang == 'de' else soundex
    h = code(heard)
    return bool(h) and any(h == code(t) for t in targets if t)


def _fold(tok: str, lang: str) -> str:
    if lang == 'de':
        tok = re.sub(r'(ten|ter|tes|tem)$', 'te', tok)
    return tok


UNITS = {'en': {'mm': 'millimeters', 'cm': 'centimeters', 'km': 'kilometers', 'kg': 'kilograms', 'm': 'meters'},
         'de': {'mm': 'Millimeter', 'cm': 'Zentimeter', 'km': 'Kilometer', 'kg': 'Kilogramm', 'm': 'Meter'}}


def normalize_words(words: list[str], lang: str) -> list[list[str]]:
    """Per input word, its lower-case comparison tokens; digits read as words using the NEXT word as context
    (years as years, '17th' / German '17. April' / 'der 3. Versuch' as ordinals)."""
    # ASR habits (pilots 26 Nov): decimals written apart ("2 .4") and units glued to numbers ("3mm"). The pieces are
    # joined back into the word before them, so every input word still gets exactly one entry (timings stay aligned).
    words = [str(w) for w in words]
    joined: list[str] = []
    for w in words:
        core = w.strip()
        if joined and re.fullmatch(r'[.,]\d+\w*[.,;:!?]?', core) and re.search(r'\d$', joined[-1].strip()):
            joined[-1] = joined[-1].strip() + core
            joined.append('')
        else:
            joined.append(w)
    words = [re.sub(r'^(\d+(?:[.,]\d+)?)(mm|cm|km|kg|m)\b', lambda m: f'{m.group(1)} {UNITS.get(lang, UNITS["en"])[m.group(2)]}', w.strip())
             for w in joined]
    out: list[list[str]] = []
    for i, raw in enumerate(words):
        toks: list[str] = []
        for part in str(raw).replace('–', ' ').replace('—', ' ').split():
            lead, core, tail = lexicon.split_core(part)
            if not core:
                continue
            nxt = lexicon.split_core(words[i + 1])[1] if i + 1 < len(words) else ''
            spoken: str | None = None
            if re.fullmatch(r'1[1-9]\d\d|20\d\d', core):
                spoken = lexicon._num(int(core), lang, 'year')
            elif re.fullmatch(r'\d{1,2}(st|nd|rd|th)', core):
                spoken = lexicon._num(int(core[:-2]), lang, 'ordinal')
            elif lang == 'de' and re.fullmatch(r'\d{1,3}', core) and tail.startswith('.') and nxt[:1].isupper():
                spoken = lexicon._num(int(core), lang, 'ordinal')
            elif re.fullmatch(r'\d+', core):
                spoken = lexicon._num(int(core), lang)
            elif re.fullmatch(r'\d+[.,]\d+', core):
                spoken = lexicon._num(float(core.replace(',', '.')), lang)
            ws = [re.sub(r"[^\w']", '', w) for w in (spoken or core).lower().replace('-', ' ').replace(',', ' ').split()]
            if spoken:                               # "one hundred and five" == "one hundred five"
                ws = [w for w in ws if w != 'and']
            toks += [w for w in ws if w]
        out.append(toks)
    return out


def normalize(text: str, lang: str) -> list[str]:
    return [t for ws in normalize_words(str(text).split(), lang) for t in ws]


ORDINAL = re.compile(r'(first|second|third|fifth|eighth|ninth|twelfth|\w+th|\w+ieth)$')


def fillers(toks: list[str], lang: str) -> list[bool]:
    """Spoken-date glue that a digit transcript omits: 'the' before and 'of' after a day ordinal followed by a
    month ('the seventeenth of April' == '17th April'). True = drop from the comparison."""
    months = {m.lower() for m in lexicon.MONTHS.get(lang, ())}
    drop = [False] * len(toks)
    if lang != 'en':
        return drop
    for i, t in enumerate(toks):
        if ORDINAL.match(t):
            j = i + 1
            if j < len(toks) and toks[j] == 'of' and j + 1 < len(toks) and toks[j + 1] in months:
                drop[j] = True
                j += 1
            if j < len(toks) and toks[j] in months and i and toks[i - 1] == 'the':
                drop[i - 1] = True
    return drop


def join_compounds(hyp: list[dict[str, Any]], vocabulary: set[str]) -> list[dict[str, Any]]:
    """'card board' heard for 'cardboard' (or 'Mond fähre' for 'Mondfähre'): two heard tokens that together are
    one expected word become that word (with the joint timing); nothing else is merged."""
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(hyp):
        if i + 1 < len(hyp) and hyp[i]['tok'] + hyp[i + 1]['tok'] in vocabulary and hyp[i]['tok'] not in vocabulary:
            out.append({**hyp[i], 'tok': hyp[i]['tok'] + hyp[i + 1]['tok'], 'end': hyp[i + 1]['end'],
                        'p': min(hyp[i]['p'], hyp[i + 1]['p'])})
            i += 2
            continue
        out.append(hyp[i])
        i += 1
    return out


def expected(segs: list[dict[str, Any]], lang: str, lex: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Expected token stream with its display word, plus the ASR-equivalence map (token -> canonical token)."""
    entries = {e['display']: e for e in lex['entries']}
    equiv: dict[str, str] = {}
    toks: list[dict[str, Any]] = []
    word_index = 0
    for s in segs:
        for p in s['pieces']:
            e = entries.get(p['entry']) if p['entry'] else None
            if (p['rule'] and not str(p['rule']).startswith('lex:')) or (e and e.get('kind') == 'term'):
                norm = normalize(p['spoken'], lang)          # numbers, dates, formulas: what was said
                if p['rule'] and not str(p['rule']).startswith('lex:'):
                    norm = [t for t in norm if t != 'and']   # "two thousand and six" == "2006" (ASR digits)
            else:
                norm = normalize(p['display'], lang)         # names: ASR writes the standard spelling
            if e:
                canon = normalize(e['display'], lang)
                for alt in list(e.get('asr_equivalents', [])) + [e['spoken']]:
                    a = normalize(alt, lang)
                    if len(a) == 1 and len(canon) == 1:
                        equiv[a[0]] = canon[0]
            for t in norm:
                toks.append({'tok': t, 'segment': s['id'], 'beat_id': s['beat_id'], 'word': word_index,
                             'critical': bool(p['critical']), 'entry': p['entry']})
            word_index += 1
    return toks, equiv


def segment_at(at: float, spans: dict[str, tuple[float, float]]) -> str:
    """The segment whose audio span contains time `at` (gaps belong to the segment before them)."""
    best = ''
    for sid, (s0, _s1) in sorted(spans.items(), key=lambda kv: kv[1][0]):
        if s0 <= at + 1e-6:
            best = sid
    return best


def align(segs: list[dict[str, Any]], asr_words: list[dict[str, Any]], lang: str, lex: dict[str, Any],
          spans: dict[str, tuple[float, float]], asr_language: tuple[str, float] | None = None) -> dict[str, Any]:
    """-> {'words': display words with start/end, 'accuracy', 'counts', 'flags', 'segments': per-segment status}."""
    exp, equiv = expected(segs, lang, lex)
    entries = {e['display']: e for e in lex['entries']}
    hyp: list[dict[str, Any]] = []
    for w, toks in zip(asr_words, normalize_words([str(w['text']).strip() for w in asr_words], lang)):
        for tok in toks:
            hyp.append({'tok': equiv.get(tok, tok), 'start': float(w['start']), 'end': float(w['end']),
                        'p': float(w.get('probability', 1.0))})
    hyp = [h for h, d in zip(hyp, fillers([h['tok'] for h in hyp], lang)) if not d]
    dropped = fillers([t['tok'] for t in exp], lang)
    exp = [t for t, d in zip(exp, dropped) if not d]
    hyp = join_compounds(hyp, {t['tok'] for t in exp})
    a = [_fold(t['tok'], lang) for t in exp]
    b = [_fold(t['tok'], lang) for t in hyp]
    S = D = I = 0
    flags: list[dict[str, Any]] = []
    for t in exp:
        t.update(start=None, end=None, matched=False)
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == 'equal':
            for k in range(i2 - i1):
                exp[i1 + k].update(start=hyp[j1 + k]['start'], end=hyp[j1 + k]['end'], matched=True, p=hyp[j1 + k]['p'])
        elif op == 'replace':
            same = ''.join(a[i1:i2]) == ''.join(b[j1:j2])
            s0, s1 = hyp[j1]['start'], hyp[j2 - 1]['end']
            n = i2 - i1
            for k in range(n):
                exp[i1 + k].update(start=s0 + (s1 - s0) * k / n, end=s0 + (s1 - s0) * (k + 1) / n, matched=same,
                                   p=min(h['p'] for h in hyp[j1:j2]))
            if not same:
                S += min(n, j2 - j1)
                D += max(0, n - (j2 - j1))
                I += max(0, (j2 - j1) - n)
                heard = ''.join(h['tok'] for h in hyp[j1:j2])
                for k in range(n):
                    t = exp[i1 + k]
                    flag = {'kind': 'substituted', 'segment': t['segment'], 'expected': t['tok'],
                            'heard': ' '.join(h['tok'] for h in hyp[j1:j2]), 'at': round(s0, 2),
                            'severity': 'critical' if t['critical'] else 'low'}
                    e = entries.get(t['entry']) if t['entry'] else None
                    if e and n == 1 and sounds_like(heard, [e['display'], e['spoken']] + list(e.get('asr_equivalents', [])), lang):
                        # the ASR spelled a name the way it sounded: only a listener can say whether it is right
                        flag.update(kind='name_spelling', severity='unverified', term=e['display'])
                        t['heard_alike'] = True                      # covered for timing; still waiting for a listener
                    flags.append(flag)
        elif op == 'delete':
            D += i2 - i1
            for t in exp[i1:i2]:
                flags.append({'kind': 'missing', 'segment': t['segment'], 'expected': t['tok'],
                              'severity': 'critical' if t['critical'] else 'low'})
        elif op == 'insert':
            I += j2 - j1
            extra = [h['tok'] for h in hyp[j1:j2]]
            near = {a[i1 - 1] if i1 else '', a[i1] if i1 < len(a) else ''}
            repeated = any(_fold(x, lang) in near for x in extra)
            # the extra words belong to the segment whose AUDIO they were heard in, not to the next scripted word:
            # a take that runs on after its sentence would otherwise send the re-take to its innocent neighbour
            seg = segment_at(hyp[j1]['start'], spans) or (exp[min(i1, len(exp) - 1)]['segment'] if exp else '')
            content = [h for h in hyp[j1:j2] if h['tok'] not in FUNCTION_WORDS and len(h['tok']) > 2]
            sure = [h for h in content if h['p'] >= 0.5]
            severity = ('high' if repeated or len(extra) >= 3 or sure       # a real extra word: re-take the segment
                        else 'medium' if content else 'low')               # unsure extra content word: listen
            flags.append({'kind': 'repeated' if repeated else 'inserted', 'segment': seg, 'heard': ' '.join(extra),
                          'at': round(hyp[j1]['start'], 2), 'probability': round(min(h['p'] for h in hyp[j1:j2]), 2),
                          'severity': severity})
    # stutters: a word heard twice in a row that the script does not repeat (independent of how difflib grouped it)
    scripted = {(x, y) for x, y in zip(a, a[1:]) if x == y}
    for j in range(1, len(b)):
        if b[j] == b[j - 1] and (b[j], b[j]) not in scripted and len(b[j]) > 1 or (b[j] == b[j - 1] == 'a'):
            at = hyp[j]['start']
            timed = [t for t in exp if t['start'] is not None]
            seg = min(timed, key=lambda t: abs(t['start'] - at))['segment'] if timed else ''
            if not any(f['kind'] == 'repeated' and f.get('at') == round(at, 2) for f in flags):
                flags.append({'kind': 'repeated', 'segment': seg, 'heard': f'{b[j]} {b[j]}', 'at': round(at, 2),
                              'severity': 'high'})
    n = max(1, len(exp))
    accuracy = round(1 - (S + D + I) / n, 4)
    # per segment: coverage, incomplete ending, dead air, critical words ASR is unsure about
    seg_rows = []
    for s in segs:
        seg_toks = [t for t in exp if t['segment'] == s['id']]
        got = [t for t in seg_toks if t['matched']]
        cover = len([t for t in seg_toks if t['matched'] or t.get('heard_alike')]) / max(1, len(seg_toks))
        if seg_toks and not seg_toks[-1]['matched'] and not any(f['kind'] == 'missing' and f['segment'] == s['id']
                                                        and f['severity'] == 'critical' for f in flags):
            flags.append({'kind': 'incomplete_ending', 'segment': s['id'], 'expected': seg_toks[-1]['tok'], 'severity': 'high'})
        if cover < 0.85:
            flags.append({'kind': 'low_coverage', 'segment': s['id'], 'coverage': round(cover, 3), 'severity': 'high'})
        for x, y in zip(got, got[1:]):
            if y['start'] - x['end'] > 1.2:
                flags.append({'kind': 'dead_air', 'segment': s['id'], 'at': round(x['end'], 2),
                              'seconds': round(y['start'] - x['end'], 2), 'severity': 'medium'})
        for t in seg_toks:
            if t['critical'] and t['matched'] and t.get('p', 1) < 0.5:
                flags.append({'kind': 'asr_uncertain', 'segment': s['id'], 'expected': t['tok'],
                              'probability': round(t['p'], 2), 'severity': 'medium'})
        for name in s.get('listen', []):
            flags.append({'kind': 'needs_listening', 'segment': s['id'], 'term': name, 'severity': 'unverified'})
        seg_rows.append({'id': s['id'], 'coverage': round(cover, 3),
                         'repair': any(f['segment'] == s['id'] and f['severity'] in REPAIR_SEVERITIES for f in flags)})
    if asr_language and (asr_language[0] != lang or asr_language[1] < 0.7):
        flags.append({'kind': 'language_mismatch', 'segment': '', 'detected': asr_language[0],
                      'probability': round(asr_language[1], 2), 'severity': 'critical'})
    words = display_words(segs, exp, spans)
    return {'aligner_revision': ALIGNER_REVISION, 'accuracy': accuracy,
            'counts': {'expected': len(exp), 'substituted': S, 'deleted': D, 'inserted': I},
            'flags': flags, 'segments': seg_rows, 'words': words}


def display_words(segs: list[dict[str, Any]], exp: list[dict[str, Any]], spans: dict[str, tuple[float, float]]) -> list[dict[str, Any]]:
    """Display spelling with speech timings. Words ASR missed are spread between their aligned neighbours inside the
    segment's own audio span (never across a gap) and marked aligned=False."""
    out: list[dict[str, Any]] = []
    index = 0
    for s in segs:
        lo, hi = spans[s['id']]
        rows = []
        for p in s['pieces']:
            toks = [t for t in exp if t['word'] == index]
            timed = [t for t in toks if t['start'] is not None and t['matched']]
            rows.append({'text': p['display'], 'segment': s['id'], 'beat_id': s['beat_id'],
                         'start': min(t['start'] for t in timed) if timed else None,
                         'end': max(t['end'] for t in timed) if timed else None, 'aligned': bool(timed)})
            index += 1
        # clamp into the segment, then fill gaps by character share
        for r in rows:
            if r['start'] is not None:
                r['start'], r['end'] = max(lo, min(hi, r['start'])), max(lo, min(hi, r['end']))
        k = 0
        while k < len(rows):
            if rows[k]['start'] is not None:
                k += 1
                continue
            j = k
            while j < len(rows) and rows[j]['start'] is None:
                j += 1
            t0 = rows[k - 1]['end'] if k else lo
            t1 = rows[j]['start'] if j < len(rows) else hi
            t1 = max(t1, t0)
            chars = [max(1, len(r['text'])) for r in rows[k:j]]
            t = t0
            for r, c in zip(rows[k:j], chars):
                d = (t1 - t0) * c / sum(chars)
                r['start'], r['end'] = round(t, 3), round(t + d, 3)
                t += d
            k = j
        for r in rows:
            r['start'], r['end'] = round(float(r['start']), 3), round(max(float(r['end']), float(r['start']) + 0.04), 3)
        out += rows
    return out


def approved(flag: dict[str, Any], listening: dict[str, Any], audio: dict[str, str]) -> bool:
    """An owner listening record clears a pronunciation flag for that exact segment take (audio hash) only."""
    term = str(flag.get('term') or flag.get('expected') or '')
    for r in (listening or {}).get('checks') or []:
        if (r.get('segment') == flag.get('segment') and r.get('audio_sha256') == audio.get(str(flag.get('segment')))
                and r.get('verdict') == 'ok' and str(r.get('term', '')).lower() in (term.lower(), '*')):
            return True
    return False


def unresolved(result: dict[str, Any], listening: dict[str, Any], audio: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
    """-> {'blocking': flags that hold the video, 'listen': pronunciation items still waiting for a listener}."""
    rejected = [r for r in (listening or {}).get('checks') or [] if r.get('verdict') == 'wrong'
                and r.get('audio_sha256') == audio.get(str(r.get('segment')))]
    block = [f for f in blocking(result) if not (f['kind'] in ('substituted', 'missing') and approved(f, listening, audio))]
    block += [{'kind': 'listener_rejected', 'segment': r['segment'], 'term': r.get('term'), 'severity': 'critical'} for r in rejected]
    listen = [f for f in result['flags'] if f['severity'] == 'unverified' and not approved(f, listening, audio)]
    return {'blocking': block, 'listen': listen}


def repair_targets(result: dict[str, Any]) -> list[str]:
    return [s['id'] for s in result['segments'] if s['repair']]


def blocking(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Flags that must be resolved before render (critical/high); 'unverified' listening items are not resolved by
    anything here - they travel to the creative review and the owner's listening check."""
    return [f for f in result['flags'] if f['severity'] in REPAIR_SEVERITIES]
