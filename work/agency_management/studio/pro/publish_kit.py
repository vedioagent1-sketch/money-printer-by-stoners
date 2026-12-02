"""Publishing kit for every rendered video (owner's video-craft roadmap, 22 Nov): what a professional editor delivers
next to the MP4.

  subtitles.srt  - the narration as a subtitle file (search + accessibility; YouTube indexes it), from the same word
                   timings the burned-in captions use, with the script's spelling
  chapters       - long videos only: 0:00 + one chapter per story section, appended to the description (YouTube needs
                   0:00 first, at least 3 chapters, each at least 10 s); the same titles appear in the video as a
                   lower third when the chapter starts (board.py)
  CREDITS.md     - where every picture, clip, song and web page in the final cut came from, with its licence where the
                   source gives one. The answer to a copyright claim, ready before it comes.

Pure functions; render.py calls apply() after the render, inside the same process (word timings are cached there).
"""
import json
import re
from pathlib import Path
from urllib.parse import urlparse

MIN_CHAPTER = 40.0          # seconds; YouTube's own minimum is 10 s, 40 s keeps chapters meaningful
MAX_CHAPTERS = 8


# ---------------- subtitles ----------------
def _stamp(t):
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def srt(words, max_words=7, max_secs=3.2):
    """Subtitle blocks of up to `max_words` words / `max_secs` seconds, broken after sentence ends."""
    blocks, cur = [], []
    for w in words:
        cur.append(w)
        text = w['text'].strip()
        long_ = cur[-1].get('end', cur[-1]['start']) - cur[0]['start'] >= max_secs
        if len(cur) >= max_words or long_ or re.search(r'[.!?]["”]?$', text):
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    out = []
    for k, b in enumerate(blocks, 1):
        start = b[0]['start']
        end = max(b[-1].get('end') or b[-1]['start'] + .3, start + .5)
        if k < len(blocks):
            end = min(end, blocks[k][0]['start'])      # never overlap the next block
        text = re.sub(r'\s+', ' ', ''.join(w['text'] for w in b).replace('*', '')).strip()
        out.append(f'{k}\n{_stamp(start)} --> {_stamp(end)}\n{text}\n')
    return '\n'.join(out)


# ---------------- chapters ----------------
def _title(beat, sentence):
    t = (beat.get('title_words') or '').strip() or ' '.join(re.sub(r'[*"“”]', '', sentence).split()[:5])
    t = re.sub(r'[^\w\s\'&:-]', '', t).strip(' -:')
    return t[:1].upper() + t[1:] if t else ''


def chapters(plan_beats, starts, total, min_len=MIN_CHAPTER, max_n=MAX_CHAPTERS):
    """[(seconds, title)] for a long video, or [] when it is too short for 3 real chapters.
    starts[i] = when sentence i begins. A chapter starts on a sentence that has its own title words (the plan marks
    those as the story's turns) once the previous chapter has run `min_len`; the first chapter is the opening."""
    if total < 3 * min_len or not plan_beats:
        return []
    target = max(min_len, total / max_n)
    out = [(0.0, _title(plan_beats[0], plan_beats[0].get('text', '')) or 'Intro')]
    for i in range(1, len(plan_beats)):
        t = starts[i] if i < len(starts) else None
        if t is None or t - out[-1][0] < target or total - t < min_len * .5:
            continue
        nxt = [j for j in range(i, len(plan_beats)) if j < len(starts) and starts[j] - out[-1][0] < target * 1.6]
        marked = [j for j in nxt if (plan_beats[j].get('title_words') or '').strip()]
        j = marked[0] if marked else i            # prefer a story turn within reach, else this sentence
        title = _title(plan_beats[j], plan_beats[j].get('text', ''))
        if title and title.lower() not in {c[1].lower() for c in out}:
            out.append((starts[j], title))
        if len(out) >= max_n:
            break
    return out if len(out) >= 3 else []


def mmss(t):
    t = int(t)
    return f'{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}' if t >= 3600 else f'{t // 60}:{t % 60:02d}'


def chapter_text(chs):
    return '\n'.join(f'{mmss(t)} {title}' for t, title in chs)


def with_chapters(description, chs):
    """The description with a chapter list (replacing an earlier one, so a re-render never doubles it)."""
    base = re.split(r'\n*Chapters:\n', description or '')[0].rstrip()
    return f'{base}\n\nChapters:\n{chapter_text(chs)}' if chs else base


# ---------------- credits ----------------
def _record(path, name):
    """The source record of a downloaded file: stills (Source_Record.json) or stock clips (Footage_Record.json)."""
    for rec in ('Source_Record.json', 'Footage_Record.json'):
        f = Path(path).parent / rec
        try:
            for r in json.loads(f.read_text(encoding='utf-8')):
                if r.get('file') == name:
                    return r
        except (OSError, ValueError):
            continue
    return None


def credit_line(path, trailer=None):
    """One line per used file. `trailer` = the trailer's record ({title, id, channel}) from trailers.fetch()."""
    p = Path(path)
    name = p.name
    try:
        side = json.loads(p.with_suffix('.json').read_text(encoding='utf-8'))
        if side.get('licence') and side.get('credit'):
            return f"{name}: {side.get('title', name)} - {side['credit']} - {side['licence']} {side.get('page', '')}".strip()
    except (OSError, ValueError):
        pass
    if name.startswith('trailer_'):
        if trailer and trailer.get('id'):
            return (f"{name}: shot from \"{trailer.get('title', 'official trailer')}\" ({trailer.get('channel') or 'studio'}), "
                    f"https://www.youtube.com/watch?v={trailer['id']} - film studio copyright, used for commentary")
        return f'{name}: shot from the official trailer - film studio copyright, used for commentary'
    if name.startswith('site_'):
        try:
            secs = json.loads((p.parent / 'site_sections.json').read_text(encoding='utf-8'))
            url = next(s['url'] for s in secs if Path(s['file']).name == name)
            return f'{name}: screenshot of {url}'
        except (OSError, ValueError, StopIteration):
            return f'{name}: screenshot of the website the video is about'
    if name.startswith('compare_'):
        return f'{name}: side-by-side made here from the two scenes compared'
    r = _record(p, name)
    if r and r.get('licence'):
        return f"{name}: {r.get('credit') or r.get('id')} - {r['licence']} - {r.get('source', '')}"
    if r and r.get('url'):
        return f"{name}: from {r.get('host') or urlparse(r['url']).netloc} - {r['url']} (licence not stated by the source)"
    return f'{name}: source not recorded'


def trailer_record(sources_root, subject):
    if not sources_root or not subject:
        return None
    slug = re.sub(r'[^a-z0-9]+', '_', subject.lower()).strip('_')[:60]       # trailers.slug
    try:
        return json.loads((Path(sources_root) / 'trailers' / f'{slug}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def credits(storyboard, music_credit, trailer=None, title=''):
    used = []
    for b in storyboard.get('beats', []):
        for k in ('image', 'clip', 'bg'):
            f = b.get(k)
            if f and f not in used and not b.get('graphic'):
                used.append(f)
    lines = [credit_line(f, trailer) for f in used]
    unknown = sum('source not recorded' in l or 'licence not stated' in l for l in lines)
    head = [f'# Credits - {title}'.rstrip(' -'), '',
            f'- Music: {music_credit or "none"}',
            '- Voice: narration made for this video (AI voice where the job says so; the AI label is on)',
            '- Animated cards (maps, counters, timelines, text): made here', '',
            f'## Pictures and clips in the final cut ({len(used)})', '']
    tail = ['', f'{unknown} item(s) have no stated licence: check these first if a claim arrives.'] if unknown else []
    return '\n'.join(head + [f'- {l}' for l in lines] + tail) + '\n', unknown


# ---------------- all of it ----------------
def sentence_starts(storyboard, n):
    """When each sentence begins in the final cut (the storyboard's shots carry their sentence number)."""
    starts = [None] * n
    for b in storyboard.get('beats', []):
        i = b.get('sent')
        if isinstance(i, int) and 0 <= i < n and (starts[i] is None or b['start'] < starts[i]):
            starts[i] = b['start']
    return starts


def apply(folder, job, plan, words, total, music_credit, sources_root=None):
    """Write subtitles.srt + CREDITS.md and put chapters into upload.json. Returns a short summary dict."""
    folder = Path(folder)
    sb = json.loads((folder / 'storyboard.json').read_text(encoding='utf-8'))
    (folder / 'subtitles.srt').write_text(srt(words), encoding='utf-8')
    text, unknown = credits(sb, music_credit, trailer_record(sources_root, job.get('subject')), job.get('title', ''))
    (folder / 'CREDITS.md').write_text(text, encoding='utf-8')
    chs = []
    if job.get('format') == 'long':
        chs = sb.get('chapters') or chapters(plan['beats'], sentence_starts(sb, len(plan['beats'])), total)
    up_f = folder / 'upload.json'
    up = json.loads(up_f.read_text(encoding='utf-8')) if up_f.exists() else {}
    if up:
        up['subtitles'] = str(folder / 'subtitles.srt')
        up['credits'] = str(folder / 'CREDITS.md')
        if chs:
            up['description'] = with_chapters(up.get('description', ''), [tuple(c) for c in chs])
            up['chapters'] = [list(c) for c in chs]
        up_f.write_text(json.dumps(up, indent=1, ensure_ascii=False), encoding='utf-8')
    return {'subtitle_blocks': srt(words).count('-->'), 'chapters': len(chs), 'credits_unknown': unknown}
