"""Long-form comic story episode -> one 16:9 long video + one vertical Short per chapter (same pictures, clips
and voice; renderer: ffrender.py). Format after the reference channels (Rover Explains "The ENTIRE History of ...",
Born in Lore "... Entire Life in 10 Minutes"): ONE character's whole story in chapters, cuts every 2-3 s, clean
pictures with chapter cards and NO burned-in captions (subtitles: renders/long.en.srt, uploaded to YouTube).
Shorts keep the word-by-word red-box captions.

  python longform.py <lf dir> narrate     # per-chapter narration (Kokoro, local), paced 1.15x, word timings
  python longform.py <lf dir> render      # renders/long.mp4, renders/short-<chapter>.mp4, publish drafts

<lf dir>/script.json (written by the episode run):
{"title": "5 Heroes Made by One Mistake", "comic": "Marvel, 1962-64", "description": "2-3 sentences",
 "tags": [...], "spoken": {"Wong-Chu": "Wong Chu"},
 "chapters": [{"id": "c1", "title": "Spider-Man", "hook": "He Let a Thief Walk. It Cost Him Everything.",
               "ref": "Amazing Fantasy #15 (1962)", "text": "<narration, 110-170 words, starts with a hook line>",
               "art": ["A1", "A2", "A3"], "callouts": [{"word": "thief", "text": "THIEF", "color": "#E3342F"}],
               "creators": "Stan Lee and Steve Ditko", "owner": "Marvel"}]}
Pictures: art/inbox/<key>.png (landscape 3:2). Animation clips (optional): animation-test/mp4/<key>.mp4 (used instead
of the still for that picture's first shot).
"""
import difflib
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
F = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(F / 'work' / 'agency_management'))
import ffrender  # noqa: E402

PACE = 1.15
WHISPER = F / 'work/comic_pipeline/models/whisper/models--Systran--faster-whisper-small.en/snapshots'
MOVES = ['in', 'left', 'out', 'right', 'up']
DISCLOSURE = ('The artwork is original illustration; no comic panels or film footage are used.\n\n'
              'Made with AI assistance: AI-generated illustrations and animation, and a synthetic narration voice.')


def load(ep):
    return json.loads((Path(ep) / 'script.json').read_text())


def sentences(text):
    return [s for s in re.split(r'(?<=[.!?])\s+', text.strip()) if s]


def _norm(t):
    return re.sub(r'[^a-z0-9]', '', t.lower())


def script_words(text, heard):
    """The script's own words (correct spelling) with Whisper's timings, matched in order."""
    toks = text.split()
    a, b = [_norm(t) for t in toks], [_norm(w['word']) for w in heard]
    out = [None] * len(toks)
    for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            w = heard[blk.b + k]
            out[blk.a + k] = {'word': toks[blk.a + k], 'start': w['start'], 'end': w['end']}
    # words Whisper heard differently: spread them between their timed neighbours
    for i, w in enumerate(out):
        if w is None:
            prev = next((out[j]['end'] for j in range(i - 1, -1, -1) if out[j]), 0.0)
            nxt_i = next((j for j in range(i + 1, len(out)) if out[j]), None)
            nxt = out[nxt_i]['start'] if nxt_i is not None else prev + 0.4
            gap = (nxt_i - i + 1) if nxt_i is not None else 2
            s = prev + (nxt - prev) / gap * 0.5
            out[i] = {'word': toks[i], 'start': round(s, 3), 'end': round(s + max(0.12, (nxt - prev) / gap * 0.8), 3)}
    return out


def narrate(ep):
    from studio.scene91 import episode
    ep = Path(ep)
    sc = load(ep)
    for ch in sc['chapters']:
        d = ep / 'narration' / ch['id']
        d.mkdir(parents=True, exist_ok=True)
        lines = []
        for i, s in enumerate(sentences(ch['text'])):
            spoken = s
            for k, v in sc.get('spoken', {}).items():
                spoken = spoken.replace(k, v)
            lines.append({'id': f'L{i + 1}', 'text': spoken, 'gapBefore': 0.0 if i == 0 else 0.15})
        (d / 'raw').mkdir(exist_ok=True)
        episode.narrate({'voice': 'kokoro_michael', 'lines': lines, 'tailSeconds': 0.6}, d / 'raw')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(d / 'raw' / 'narration.wav'),
                        '-af', f'atempo={PACE}', '-ar', '48000', str(d / 'narration.wav')], check=True)
        heard = episode.align(d, next(WHISPER.iterdir()))           # on the paced audio: timings are final
        words = script_words(ch['text'], heard)
        (d / 'words.json').write_text(json.dumps(words, indent=1))
        dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0',
                                    str(d / 'narration.wav')], capture_output=True, text=True).stdout)
        (d / 'chapter.json').write_text(json.dumps({'duration': round(dur, 3), 'words': len(words)}))
        print(ch['id'], round(dur, 1), 's', len(words), 'words')


def shots_for(ep, ch, words, dur, offset=0.0, max_len=3.6):
    """Each picture covers consecutive sentences; long spans are split into several moves (shots <= ~3.6 s)."""
    sents = sentences(ch['text'])
    bounds, i = [], 0
    for s in sents:                                  # sentence start times from the word list
        n = len(s.split())
        bounds.append(words[i]['start'] if i < len(words) else dur)
        i += n
    bounds = [0.0] + bounds[1:] + [dur]
    # only pictures that exist (a refused or failed picture is skipped; the chapter's other pictures cover its time)
    art = [k for k in ch['art'] if (Path(ep) / 'art' / 'inbox' / f'{k}.png').is_file()]
    if not art:
        raise RuntimeError(f"chapter {ch['id']} has no picture")
    if len(art) <= len(sents):                   # a picture covers whole sentences
        per = len(sents) / len(art)
        starts = [bounds[min(len(bounds) - 1, round(ai * per))] for ai in range(len(art))]
    else:                                        # more pictures than sentences: split the spoken words evenly
        starts = [words[min(len(words) - 1, round(ai * len(words) / len(art)))]['start'] if words else dur * ai / len(art)
                  for ai in range(len(art))]
        starts[0] = 0.0
    shots, k = [], 0
    for ai, key in enumerate(art):
        s0 = starts[ai]
        s1 = starts[ai + 1] if ai < len(art) - 1 else dur
        if s1 - s0 < 0.5:
            continue
        clip = Path(ep) / 'animation-test' / 'mp4' / f'{key}.mp4'
        still = Path(ep) / 'art' / 'inbox' / f'{key}.png'
        n = min(4, max(1, round((s1 - s0) / max_len + 0.49)))     # at most 4 cuts on one picture (judge-video)
        # one picture, several shots: cut between a wide view and a close-up on the figure, each moving one way,
        # never the same view sliding back and forth (owner, 2 Dec 2026: "still image bouncing left right")
        plan = [('wide', ('in', 'out')[ai % 2]), ('close', 'in'), ('medium', ('left', 'right')[ai % 2]), ('close', 'out'),
                ('wide', ('right', 'left')[ai % 2])]
        for j in range(n):
            a = s0 + (s1 - s0) * j / n
            b = s0 + (s1 - s0) * (j + 1) / n
            src = clip if (j == 0 and clip.is_file()) else still
            frame, move = plan[j % len(plan)]
            shots.append({'src': str(src), 'start': round(a + offset, 3), 'end': round(b + offset, 3),
                          'move': move, 'frame': frame})
            k += 1
    return shots


def callouts_for(ch, words, offset=0.0):
    out = []
    for c in ch.get('callouts', []):
        w = next((w for w in words if _norm(w['word']) == _norm(c['word'])), None)
        if w:
            out.append({'text': c['text'], 'at': round(w['start'] + offset, 3), 'dur': 1.2, 'color': c.get('color', '#E3342F')})
    return out


def render(ep):
    ep = Path(ep)
    sc = load(ep)
    r = ep / 'renders'
    r.mkdir(exist_ok=True)
    long_words, long_shots, long_titles, parts = [], [], [], []
    t = 0.0
    shorts, chapter_shots = [], {}
    for ch in sc['chapters']:
        d = ep / 'narration' / ch['id']
        words = json.loads((d / 'words.json').read_text())
        dur = json.loads((d / 'chapter.json').read_text())['duration']
        # the Short: this chapter alone
        spec = {'layout': 'short', 'out': str(r / f'short-{ch["id"]}.mp4'), 'narration': str(d / 'narration.wav'),
                'words': words, 'shots': shots_for(ep, ch, words, dur),
                'titles': [{'text': ch['hook'], 'start': 0.0, 'end': min(3.2, dur), 'pos': 'top'}],
                'callouts': callouts_for(ch, words)}
        ffrender.render(spec)
        ffrender.srt(words, r / f'short-{ch["id"]}.srt')
        chapter_shots[ch['id']] = {'duration': dur, 'shots': spec['shots'], 'titles': spec['titles'],
                                   'callouts': spec['callouts'], 'start_in_long': round(t, 3)}
        shorts.append(ch)
        # the long video: chapters back to back, a title card at each chapter
        long_words += [{**w, 'start': round(w['start'] + t, 3), 'end': round(w['end'] + t, 3)} for w in words]
        long_shots += shots_for(ep, ch, words, dur, offset=t, max_len=2.6)      # reference channels: a new shot every ~2.5 s
        long_titles.append({'text': ch['title'], 'start': round(t, 3), 'end': round(t + 2.6, 3), 'pos': 'top'})
        parts.append(str(d / 'narration.wav'))
        t += dur
    (r / 'parts.txt').write_text(''.join(ffrender.ff_list_line(p) for p in parts))
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(r / 'parts.txt'),
                    '-c', 'copy', str(r / 'long-narration.wav')], check=True)
    long_titles[0] = {**long_titles[0], 'text': sc['title'], 'end': round(min(3.5, t), 3)}
    # long video: clean pictures and chapter cards, NO burned-in captions; subtitles are a separate file for YouTube
    ffrender.render({'layout': 'long', 'out': str(r / 'long.mp4'), 'narration': str(r / 'long-narration.wav'),
                     'words': long_words, 'captions': False, 'shots': long_shots, 'titles': long_titles,
                     'callouts': []})                 # slam-in words are a Shorts device; the long video stays clean
    ffrender.srt(long_words, r / 'long.en.srt')
    (r / 'shots.json').write_text(json.dumps({'long': {'duration': round(t, 3), 'shots': long_shots, 'titles': long_titles,
                                                       'callouts': []}, 'chapters': chapter_shots}, indent=1))
    drafts(ep, sc, shorts)
    print('long', round(t, 1), 's;', len(shorts), 'shorts')


def drafts(ep, sc, chapters):
    pub = ep / 'publish'
    (pub / 'shorts').mkdir(parents=True, exist_ok=True)
    owners = sorted({c.get('owner', 'Marvel') for c in sc['chapters']})
    credit = '; '.join(f"{c['title']}: {c.get('creators', '')}" for c in sc['chapters'] if c.get('creators'))
    chapters_txt = '\n'.join(f'{c["title"]} - {c.get("ref", "")}' for c in sc['chapters'])
    desc = (f"{sc['description']}\n\n{chapters_txt}\n\nAn illustrated retelling of the original comics. Characters created by "
            f"{credit}; owned by {' and '.join(owners)}. This channel is not affiliated with or endorsed by "
            f"{' or '.join(owners)}. {DISCLOSURE}\n\n#ComicHistory")
    (pub / 'draft.json').write_text(json.dumps({'file': str(ep / 'renders' / 'long.mp4'), 'title': sc['title'][:100],
                                                'description': desc, 'tags': sc.get('tags', []), 'format': 'long',
                                                'subtitles': str(ep / 'renders' / 'long.en.srt')},
                                               indent=1, ensure_ascii=False))
    for c in chapters:
        d = (f"{c['hook']} {c.get('ref', '')}.\n\nAn illustrated retelling of the original comic. {c['title']} was created "
             f"by {c.get('creators', 'its creators')} and is owned by {c.get('owner', 'Marvel')}; this channel is not "
             f"affiliated with or endorsed by {c.get('owner', 'Marvel')}. {DISCLOSURE}\n\n"
             f"#{re.sub(r'[^A-Za-z0-9]', '', c['title'])} #Shorts")
        title = f"{c['hook']} | {c.get('ref', c['title'])}"[:100]
        (pub / 'shorts' / f'{c["id"]}.json').write_text(json.dumps(
            {'file': str(ep / 'renders' / f'short-{c["id"]}.mp4'), 'title': title, 'description': d,
             'tags': sc.get('tags', []), 'format': 'short'}, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    {'narrate': narrate, 'render': render}[sys.argv[2]](sys.argv[1])
