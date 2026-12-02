"""documentary_v2 captions (Phase 8.4): cues follow speech groups (punctuation and pauses), not a fixed 13
characters; 2-5 words, at most two lines whose width is measured with the real font; reading speed is checked
(12-18 characters per second targeted, above 22 flagged - the spoken words are never changed to fit). Text is the
script's display spelling with the aligned timings, so burned captions and the .srt say exactly the same thing."""
from __future__ import annotations

from typing import Any, Callable

Measure = Callable[[str], float]           # pixel width of a text at the caption font size
END = ('.', '!', '?')
WEAK = {'a', 'an', 'the', 'of', 'in', 'on', 'at', 'to', 'for', 'and', 'or', 'but', 'with', 'from', 'by', 'as', 'its', 'their',
        'ein', 'eine', 'einen', 'einem', 'einer', 'der', 'die', 'das', 'den', 'dem', 'des', 'und', 'oder', 'mit', 'von', 'im',
        'in', 'am', 'zum', 'zur', 'für', 'auf', 'aus', 'bei', 'nach', 'vor', 'über', 'unter'}   # never end a cue on these
PAUSE = (',', ';', ':', '–', '—')
# auxiliaries: a cue never ends on them either - "and did / not fit", "could / absorb it" (26 Nov review D3/D4)
AUX = {'did', 'do', 'does', 'could', 'would', 'should', 'can', 'will', 'must', 'was', 'were', 'is', 'are', 'had', 'has',
       'have', 'not', 'been', 'be', 'war', 'waren', 'ist', 'sind', 'hat', 'hatte', 'hatten', 'konnte', 'konnten', 'wurde',
       'wurden', 'kann', 'muss', 'nicht'}


def ordinal(word: str) -> bool:
    """German day ordinal "24." - its dot is not a sentence end ("am 24. | April" split a date, Hubble DE 27 Nov)."""
    w = str(word).strip()
    return len(w) <= 3 and w.endswith('.') and w[:-1].isdigit()


def ends_sentence(word: str) -> bool:
    return str(word).strip().endswith(END) and not ordinal(word)


def weak(word: str) -> bool:
    w = str(word).strip().lower()
    if ordinal(w):
        return True                                  # "am 24." never ends a cue: the month follows
    return not w.endswith(END + PAUSE) and w.strip(',.;:') in WEAK | AUX
# words that usually START a phrase: a length break goes before them rather than anywhere
STARTERS = {
    'en': {'and', 'but', 'or', 'so', 'to', 'using', 'with', 'from', 'into', 'that', 'which', 'who', 'when', 'while',
           'because', 'after', 'before', 'until', 'for', 'by', 'on', 'in', 'at', 'as', 'than', 'then'},
    'de': {'und', 'aber', 'oder', 'denn', 'weil', 'dass', 'als', 'wenn', 'während', 'nachdem', 'bevor', 'bis', 'um',
           'mit', 'aus', 'für', 'von', 'nach', 'damit', 'sodass', 'obwohl', 'statt', 'doch'}}


def boundary_score(x: dict[str, Any], y: dict[str, Any] | None, lang: str) -> float:
    """How natural a caption break between word x and the following word y is (higher = better)."""
    tx = str(x['text']).strip()
    score = 0.0
    if tx.endswith(PAUSE):
        score += 3.0
    if weak(tx):
        score -= 4.0                                 # never "designed an | adapter" or "and did | not fit"
    if y is not None:
        ty = str(y['text']).strip().lower().strip(',.;:"“„')
        if ty in STARTERS.get(lang, set()):
            score += 2.0
        gap = float(y['start']) - float(x['end'])
        score += min(2.0, max(0.0, gap) * 8.0)       # a real pause in the aligned speech (0.25 s -> +2)
    return score


def layout(text: str, measure: Measure, max_w: float) -> list[str] | None:
    """One line if it fits, else the most balanced two-line break that fits; None when two lines cannot hold it."""
    if measure(text) <= max_w:
        return [text]
    words = text.split()
    best: list[str] | None = None
    score = float('inf')
    for k in range(1, len(words)):
        a, b = ' '.join(words[:k]), ' '.join(words[k:])
        wa, wb = measure(a), measure(b)
        # a line never ends on "a" / "the" / "der" when another break fits ("CARDBOARD, A / SPACESUIT HOSE")
        penalty = max_w if words[k - 1].lower().strip(',.;:') in WEAK else 0.0
        if wa <= max_w and wb <= max_w and abs(wa - wb) + penalty < score:
            best, score = [a, b], abs(wa - wb) + penalty
    return best


def cues(words: list[dict[str, Any]], measure: Measure, max_w: float, min_words: int = 2, max_words: int = 5,
         cps_flag: float = 22.0, lang: str = 'en') -> list[dict[str, Any]]:
    """words: [{'text', 'start', 'end'}] in order with display spelling. -> [{'text', 'lines', 'start', 'end', 'cps',
    'flag'}] contiguous in speech order (a cue lasts until the next one starts, or until its last word ends + 0.3 s).
    Sentence ends and pauses close a cue; when a cue fills up without one, the break goes to the most natural
    boundary inside it (punctuation, a measured pause, the start of a phrase - never after an article)."""
    out: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []

    def soft_close(nxt: dict[str, Any] | None) -> None:
        best_k, best = len(cur), boundary_score(cur[-1], nxt, lang)
        for k in range(min_words, len(cur)):
            sc = boundary_score(cur[k - 1], cur[k], lang) - 0.4 * abs(k - len(cur) / 2) * 0.5
            if sc > best + 0.25:                      # only move the break for a clearly better boundary
                best_k, best = k, sc
        out.append({'words': cur[:best_k]})
        rest = cur[best_k:]
        cur.clear()
        cur.extend(rest)

    def close() -> None:
        if cur:
            out.append({'words': list(cur)})
            cur.clear()
    for i, w in enumerate(words):
        candidate = cur + [w]
        text = ' '.join(str(x['text']).strip() for x in candidate)
        if cur and (len(candidate) > max_words or layout(text, measure, max_w) is None):
            soft_close(w)
        cur.append(w)
        t = str(w['text']).strip()
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (float(nxt['start']) - float(w['end'])) if nxt else 0.0
        if ends_sentence(t) or (len(cur) >= min_words and (t.endswith(PAUSE) or (gap > 0.35 and not weak(t)))):
            close()
        elif len(cur) >= max_words:
            soft_close(nxt)
    close()
    # a lone last word joins the cue before it when the two still fit
    if len(out) > 1 and len(out[-1]['words']) == 1:
        merged = out[-2]['words'] + out[-1]['words']
        if len(merged) <= max_words + 1 and layout(' '.join(str(x['text']).strip() for x in merged), measure, max_w):
            out[-2:] = [{'words': merged}]
    result = []
    for k, c in enumerate(out):
        ws = c['words']
        text = ' '.join(str(x['text']).strip() for x in ws)
        start = float(ws[0]['start'])
        end = float(out[k + 1]['words'][0]['start']) if k + 1 < len(out) else float(ws[-1]['end']) + 0.3
        end = max(end, start + 0.4)
        chars = len(text.replace(' ', ''))
        cps = round(chars / max(0.01, end - start), 1)
        result.append({'text': text, 'lines': layout(text, measure, max_w) or [text], 'start': round(start, 3),
                       'end': round(end, 3), 'cps': cps, 'flag': 'fast' if cps > cps_flag else ''})
    return result


def srt(cue_list: list[dict[str, Any]]) -> str:
    def stamp(t: float) -> str:
        ms = int(round(max(0.0, t) * 1000))
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'
    return '\n'.join(f"{k}\n{stamp(c['start'])} --> {stamp(c['end'])}\n" + '\n'.join(c['lines']) + '\n'
                     for k, c in enumerate(cue_list, 1))
