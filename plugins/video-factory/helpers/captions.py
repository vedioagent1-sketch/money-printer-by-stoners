"""Phrase-aware burned-in captions.

Input: word timings (faster-whisper `words`: text/start/end). Output: readable chunks that
- never end on a weak word ("a", "the", "of", ...) and never strand a lone word,
- break at punctuation and natural pauses first, then by length,
- re-join split tokens ("Spider" + "-Man" -> "SPIDER-MAN"),
- sit inside the Shorts safe zone (above the title/description overlay).
"""
import re

WEAK = set('a an the of to and but or nor so is are was were be in on at by for with from as into onto than that this these those his her its their our my your if then when while because'.split())
BREAK_PUNCT = re.compile(r'[.!?;:,—]$')
MAX_CHARS = 20          # one line of 66px Anton across a 1080px frame with margins
MIN_SECONDS = 0.45
PAUSE = 0.28


def clean_tokens(words):
    out = []
    for w in words:
        text = w['text'].strip()
        if not text:
            continue
        if out and (text[0] in "-'’" or out[-1]['text'].endswith('-')) and w['start'] - out[-1]['end'] < 0.15:
            out[-1] = {'text': out[-1]['text'] + text, 'start': out[-1]['start'], 'end': w['end']}
        else:
            out.append({'text': text, 'start': float(w['start']), 'end': float(w['end'])})
    return out


def bare(word):
    return re.sub(r'[^\w\']', '', word.lower())


def title(t):
    return len(t) > 1 and t[:1].isupper() and not t.isupper()


def best_break(cur, nxt, length, max_chars):
    """Index k to end the line at cur[:k]; cheapest damage wins, ties go to the longest line."""
    best = None
    for k in range(1, len(cur) + 1):
        head, tail = cur[:k], cur[k:] + [nxt]
        if length(head) > max_chars:
            break
        cost = 0.0
        if bare(head[-1]['text']) in WEAK:
            cost += 10                                     # never end on "a/the/of..."
        if title(head[-1]['text']) and title(tail[0]['text']) and not BREAK_PUNCT.search(head[-1]['text']):
            cost += 3                                      # don't split "Far | From Home"
        if length(tail) > max_chars:
            cost += 5                                      # next line would overflow too
        if best is None or cost <= best[0]:
            best = (cost, k)
    return best[1] if best else len(cur)


def chunk(words, max_chars=MAX_CHARS):
    tokens = clean_tokens(words)
    chunks, cur = [], []

    def length(ws):
        return sum(len(w['text']) for w in ws) + max(0, len(ws) - 1)

    for i, w in enumerate(tokens):
        if cur and length(cur + [w]) > max_chars:
            # Move trailing weak words forward so the line ends on a content word.
            k = best_break(cur, w, length, max_chars)
            chunks.append(cur[:k])
            cur = cur[k:]
        cur.append(w)
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        pause = nxt is not None and nxt['start'] - w['end'] >= PAUSE
        if (BREAK_PUNCT.search(w['text']) or pause) and bare(w['text']) not in WEAK:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)

    # Merge orphans (single short word) into a neighbour when it still fits.
    merged = []
    for c in chunks:
        if merged and (len(c) == 1 or len(merged[-1]) == 1) and length(merged[-1] + c) <= max_chars + 4 \
                and not re.search(r'[.!?]$', merged[-1][-1]['text']):
            merged[-1] = merged[-1] + c
        else:
            merged.append(c)
    # A lone word that ends a sentence is allowed to lean back if it fits with slack.
    final = []
    for c in merged:
        if final and len(c) == 1 and length(final[-1] + c) <= max_chars + 6:
            final[-1] = final[-1] + c
        else:
            final.append(c)

    events = []
    for c in final:
        start, end = c[0]['start'], max(c[-1]['end'], c[0]['start'] + MIN_SECONDS)
        events.append({'text': ' '.join(w['text'] for w in c).upper(), 'start': round(start, 3), 'end': round(end, 3)})
    for a, b in zip(events, events[1:]):  # no overlap, no flicker gaps under 120 ms
        if a['end'] > b['start'] or b['start'] - a['end'] < .12:
            a['end'] = b['start']
    return events


def stamp(seconds):
    cs = round(seconds * 100)
    return f'{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}'


def to_ass(events, width=1080, height=1920, font='Anton', size=66, safe_bottom=.70, primary='&H00FFFFFF'):
    """Bottom-centre caption whose baseline sits at `safe_bottom` of the height (clear of Shorts UI).
    `primary` = caption colour (ASS &HAABBGGRR), varied per video look."""
    margin_v = int(height * (1 - safe_bottom))
    head = ('[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 2\n[V4+ Styles]\n'
            'Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n'
            'Style: Caption,%s,%d,%s,&H0000E5FF,&H00101522,&H80000000,0,0,0,0,100,100,0,0,1,5,2,2,80,80,%d,1\n'
            '[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n') % (width, height, font, size, primary, margin_v)
    lines = [f'Dialogue: 2,{stamp(e["start"])},{stamp(e["end"])},Caption,,0,0,0,,{{\\fad(40,40)}}{e["text"]}' for e in events]
    return head + '\n'.join(lines) + '\n'


def to_srt(events):
    def t(s):
        ms = round(s * 1000)
        return f'{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}'
    return '\n'.join(f'{i}\n{t(e["start"])} --> {t(e["end"])}\n{e["text"].capitalize()}\n' for i, e in enumerate(events, 1))


def ass_color(rgb):
    r, g, b = rgb
    return f'&H00{b:02X}{g:02X}{r:02X}'


def pro_caption_file(cv, sb, total, tmp, W, H):
    from pathlib import Path
    words = cv.with_script_spelling(cv.spoken_words(sb['narration'], sb.get('lang', 'en')), sb.get('script'))
    events = chunk(words, max_chars=13 if H > W else 20)
    cards = [(b['start'], b['end']) for b in sb['beats'] if b.get('mode') == 'card']
    words_t = [w for w in clean_tokens(words)]
    accent = ass_color(cv.LOOK['accent'])
    white = cv.LOOK['caption']
    size = 104 if H > W else 70
    margin_v = int(H * (1 - (.70 if H > W else .88)))
    head = ('[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 2\n[V4+ Styles]\n'
            'Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,'
            'StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n'
            'Style: Caption,Anton,%d,%s,&H0000E5FF,&H00101010,&H90000000,0,0,0,0,100,100,1,0,1,7,3,2,70,70,%d,1\n'
            '[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n') % (W, H, size, white, margin_v)
    lines = []
    for e in events:
        if any(a - .05 < e['start'] < b for a, b in cards):
            continue
        toks = e['text'].split()
        # the words of this caption with their own timings (same order as chunk() produced them)
        ws = [w for w in words_t if e['start'] - .01 <= w['start'] < e['end'] + .01][:len(toks)]
        if len(ws) != len(toks):
            ws = [{'start': e['start'] + (e['end'] - e['start']) * k / len(toks)} for k in range(len(toks))]
        for k in range(len(toks)):
            s = max(ws[k]['start'], e['start'])
            en = ws[k + 1]['start'] if k + 1 < len(toks) else e['end']
            if en <= s:
                continue
            txt = ' '.join((f'{{\\c{accent}}}{t}{{\\c{white}}}' if j == k else t) for j, t in enumerate(toks))
            pop = '{\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}' if k == 0 else ''
            lines.append(f'Dialogue: 2,{stamp(s)},{stamp(en)},Caption,,0,0,0,,{pop}{txt}')
    path = Path(tmp) / 'caps.ass'
    path.write_text(head + '\n'.join(lines) + '\n', encoding='utf-8-sig')
    return str(path)
