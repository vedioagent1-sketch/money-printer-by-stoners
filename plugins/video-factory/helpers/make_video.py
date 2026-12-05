"""Script -> finished video, no LLM. Used for the 5 daily Shorts and the daily long-form.

python make_video.py JOB.json
JOB = {
  "id": "S20261118_01", "format": "short" | "long",
  "story": "JLA Tower of Babel",                 # page search query (cached per story)
  "script": "text... use *STARS* around 1-3 punch words to slam them on screen",
  "narration": "optional existing audio (long-form ElevenLabs take)",
  "title": "...", "description": "...", "tags": [...],
  "out_dir": "D:/.../outputs/Daily/2026-11-18"
}
Writes <out_dir>/<id>/: video.mp4, storyboard.json, qc.json, upload.json
"""
import json
import math
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SOURCES = ROOT / 'work' / 'sources'


def slug(s):
    import section_support  # noqa: F401 - loading it sets up the factory's import paths
    from sections.common import slug as section_slug
    return section_slug(s)


def pages_for(story, want=30):
    import source_pages
    d = SOURCES / slug(story)
    rec = d / 'Source_Record.json'
    if not rec.exists() or len(json.loads(rec.read_text(encoding='utf-8'))) < 12:
        source_pages.collect(story, d, want)
    items = json.loads(rec.read_text(encoding='utf-8'))
    return d, [i for i in items if i.get('kind') == 'page'], [i for i in items if i.get('kind') != 'page']


def narrate(job, folder):
    if job.get('narration'):
        return job['narration']
    import tts_chatterbox
    text = re.sub(r'\*(.+?)\*', r'\1', job['script'])
    wav = str(folder / 'narration.wav')
    tts_chatterbox.speak(text, wav, exaggeration=job.get('exaggeration', .6), lang=job.get('lang', 'en'))
    return wav


def storyboard(job, narration, d, pages, art):
    import comic_video
    total = comic_video.duration(narration)
    beat_len = 6.5 if job['format'] == 'short' else 9.0
    n = max(2, math.ceil(total / beat_len))
    words = [w.strip().upper() for w in re.findall(r'\*(.+?)\*', job['script'])][:3]
    beats, pi, ai = [], 0, 0
    for i in range(n):
        start, end = total * i / n, total * (i + 1) / n
        use_art = (i == 0 or i % 3 == 2) and art          # open on a hero shot, then every third beat
        if (use_art and ai < len(art)) or not pages:   # each art image used once before any repeat
            item = art[ai % len(art)]; ai += 1; mode = 'hero'
        else:
            item = pages[pi % len(pages)]; pi += 1; mode = 'read'
        b = {'image': str(d / item['file']), 'start': round(start, 2), 'end': round(end, 2), 'mode': mode}
        if mode == 'hero':
            b['impact'] = [0.25]
        beats.append(b)
    # slam words at the moment they are spoken (audio timing + script spelling)
    spoken = comic_video.with_script_spelling(comic_video.spoken_words(narration, job.get('lang', 'en')), job['script'])
    norm = lambda s: re.sub(r'[^a-z0-9]', '', s.lower())
    slams = []
    for w in words:
        first = norm(w.split()[0])
        hit = next((x for x in spoken if norm(x['text']) == first and all(abs(x['start'] - s['at']) > 2 for s in slams)), None)
        if hit:
            slams.append({'text': w, 'at': round(max(0, hit['start'] - .05), 2), 'for': 1.4})
    for b in beats:   # a hit on the first frame of every hero beat
        if b['mode'] == 'hero':
            b['impact'] = [0.2]
    return {'format': job['format'], 'lang': job.get('lang', 'en'), 'narration': narration, 'script': job['script'], 'captions': job['format'] == 'short',
            'music': job.get('music') or pick_music(job['id']), 'beats': beats, 'slams': slams}


def storyboard_v3(job, narration):
    """Mixed-media 'case file' edit: real footage, film/TV stills, comic art, evidence cards.
    Job fields: broll (footage search queries), subject (film/TV stills search), story (comic pages, optional),
    cards [{text, stamp}] (CONFIRMED / THEORY / DEBUNKED)."""
    import comic_video
    import footage
    import source_pages
    short = job['format'] == 'short'
    total = comic_video.duration(narration)
    beat_len = 3.2 if short else 4.5
    work = SOURCES / slug(job['id'])
    clips = []
    for k, q in enumerate(job.get('broll') or []):
        try:
            clips += [str(work / 'footage' / c['file']) for c in
                      footage.collect(q, work / 'footage', n=3 if short else 4, orient='portrait' if short else 'landscape', seed=k + 1)]
        except Exception as e:
            print('footage failed', q, e, file=sys.stderr)
    clips += [c for c in job.get('clips') or [] if Path(c).is_file()]        # owner footage, used as supplied
    clips = [c for c in clips if not flat_clip(c)]
    stills = [p for p in job.get('images') or [] if Path(p).is_file()]       # checked archive pictures, in shot order
    if job.get('subject'):
        d = SOURCES / slug(job['subject'])
        try:
            stills += [str(d / s['file']) for s in source_pages.collect_stills(job['subject'], d, 16 if not short else 12)]
        except Exception as e:
            print('stills failed', e, file=sys.stderr)
    art = []
    if job.get('story'):
        d, pages, arts = pages_for(job['story'])
        art = [str(d / a['file']) for a in arts] + [str(d / p['file']) for p in pages]
    pictures = stills + art
    if not clips and not pictures:
        raise RuntimeError('no visuals found for ' + job['id'])
    n = max(3, math.ceil(total / beat_len))
    cards = list(job.get('cards') or [])[: max(1, n // 12)]
    card_at = {round(n * (k + 1) / (len(cards) + 1)): c for k, c in enumerate(cards)}
    # 2026-11-18 frame review: generic stock (typing hands, mugs, wheat, parrots) filled ~60% of every video and opened every
    # Short, so viewers never saw the film. Now the film/comic images lead (3 of 5 beats) and beat 0 is always one of them.
    if clips and pictures:
        pattern = ['pic', 'clip', 'pic', 'pic', 'clip'] if len(pictures) >= 4 else ['pic', 'clip', 'clip']
    else:
        pattern = ['clip'] if clips else ['pic']
    beats, ci, pi = [], 0, 0
    for i in range(n):
        start, end = total * i / n, total * (i + 1) / n
        if i in card_at and i > 0:
            beats.append({'mode': 'card', 'text': card_at[i]['text'], 'stamp': card_at[i].get('stamp', ''), 'start': start, 'end': end,
                          'bg': pictures[(i * 7) % len(pictures)] if pictures else None})
            continue
        kind = pattern[i % len(pattern)]
        if kind == 'clip':
            c = clips[ci % len(clips)]
            beats.append({'mode': 'clip', 'clip': c, 'ss': 0 if ci < len(clips) else 1.5, 'start': start, 'end': end}); ci += 1
        else:
            p = pictures[pi % len(pictures)]
            beats.append({'mode': 'still', 'image': p, 'dir': 1 if pi % 2 else -1, 'start': start, 'end': end}); pi += 1
    if beats[0]['mode'] == 'still':
        beats[0]['impact'] = [0.15]
        beats[0]['pop'] = True          # frame 0 = the film's hero image (it is also what the feed shows first)
    for b in beats:
        b['start'], b['end'] = round(b['start'], 2), round(b['end'], 2)
    words = [w.strip().upper() for w in re.findall(r'\*(.+?)\*', job['script'])][:3]
    spoken = comic_video.with_script_spelling(comic_video.spoken_words(narration, job.get('lang', 'en')), job['script'])
    norm = lambda s: re.sub(r'[^a-z0-9]', '', s.lower())
    slams = []
    for w in words:
        hit = next((x for x in spoken if norm(x['text']) == norm(w.split()[0]) and all(abs(x['start'] - s['at']) > 2 for s in slams)), None)
        if hit:
            slams.append({'text': w, 'at': round(max(0, hit['start'] - .05), 2), 'for': 1.4})
    return {'format': job['format'], 'lang': job.get('lang', 'en'), 'narration': narration, 'script': job['script'], 'captions': short,
            'music': job.get('music') or pick_music(job['id']), 'beats': beats, 'slams': slams, 'look': job.get('look') or pick_look(job['id']),
            'hook': hook_text(job) if short else ''}


def flat_clip(path, limit=.15):
    """True if stock footage is mostly flat dead space (fog, black room, plain wall). 2026-11-19: such clips made two
    Shorts fail QC with 13-19% 'black bars' and show viewers nothing."""
    import cv2
    import visual_qc
    cap = cv2.VideoCapture(str(path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    shares = []
    for k in (.2, .4, .6, .8):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * k))
        ok, f = cap.read()
        if ok:
            g = cv2.cvtColor(cv2.resize(f, (f.shape[1] // 4, f.shape[0] // 4)), cv2.COLOR_BGR2GRAY)
            shares.append(visual_qc.dead_share(g))
    cap.release()
    flat = not shares or sum(shares) / len(shares) > limit
    if flat:
        print('dropping flat clip', path, [round(s, 2) for s in shares], file=sys.stderr)
    return flat


def hook_text(job):
    """On-screen hook for the first ~2.5 s of a Short: the job's "hook_text", else the script's first sentence if it is
    short (<= 8 words), else the title without hashtags. Same language as the video (German for TikTok copies)."""
    if job.get('hook_text'):
        return job['hook_text'].strip().upper()
    first = re.split(r'(?<=[.!?])\s+', re.sub(r'\*', '', job.get('script', '')).strip())[0].strip()
    if 2 <= len(first.split()) <= 8:
        return first.rstrip('.').upper()
    title = re.sub(r'#\S+', '', job.get('title', '')).strip()
    if 2 <= len(title.split()) <= 9:
        return title.upper()
    return ' '.join(first.split()[:7]).rstrip('.,;:') .upper() + '…'


LOOK_ORDER = ['case_file', 'noir', 'cold', 'archive', 'neon']


def pick_look(job_id):
    """5 different looks for a day's 5 Shorts, shifted by one each day; the long video rotates by day.
    S20261120_3 -> slot 3 + day 20. German copies (suffix _de etc.) keep their English video's look."""
    m = re.match(r'([SL])(\d{8})(?:_(\d))?', job_id)
    if not m:
        return 'case_file'
    day = int(m.group(2)[-2:])
    slot = int(m.group(3) or 0)
    return LOOK_ORDER[(slot + day) % len(LOOK_ORDER)]


def pick_music(seed):
    """A YouTube Audio Library bed from work/music (rotates by job id); None if the library is empty."""
    tracks = sorted((ROOT / 'work' / 'music').glob('*.mp3'))
    return str(tracks[sum(map(ord, seed)) % len(tracks)]) if tracks else None


def run(job_path, *, renderer=None):
    job = json.loads(Path(job_path).read_text(encoding='utf-8-sig'))
    folder = Path(job['out_dir']) / job['id']; folder.mkdir(parents=True, exist_ok=True)
    v3 = bool(job.get('broll') or job.get('subject') or job.get('images') or job.get('clips'))
    if v3:
        art = []
        if job.get('story'):
            d, _, art = pages_for(job['story'])
    else:
        d, pages, art = pages_for(job['story'])
    narration = narrate(job, folder)
    if v3 and renderer and renderer.storyboard:
        sb = renderer.storyboard(job, narration)
    else:
        sb = storyboard_v3(job, narration) if v3 else storyboard(job, narration, d, pages, art)
    sb_path = folder / 'storyboard.json'; sb_path.write_text(json.dumps(sb, indent=1), encoding='utf-8')
    import comic_video
    video = str(folder / 'video.mp4')
    comic_video.render(str(sb_path), video, renderer=renderer)
    import visual_qc
    import hashlib
    def sha256(path):
        with open(path, 'rb') as f:
            return hashlib.file_digest(f, 'sha256').hexdigest()
    measured = sha256(video)                     # QC belongs to this exact export (the review gate compares it)
    qc = visual_qc.analyse(video)
    lufs = subprocess.run([comic_video.FF, '-hide_banner', '-nostats', '-i', video, '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                          capture_output=True, text=True).stderr.rsplit('Summary:', 1)[-1]
    qc['integrated_lufs'] = float(re.search(r'I:\s*([\-\d.]+) LUFS', lufs).group(1))
    qc['true_peak'] = float(re.search(r'Peak:\s*([\-\d.]+) dBFS', lufs).group(1))
    qc['pass'] = qc['visual_pass'] and abs(qc['integrated_lufs'] + 14) <= 1.5 and qc['true_peak'] <= -1.0
    qc['video_sha256'] = measured
    if sha256(video) != measured:
        qc['pass'] = False
        qc.setdefault('fail_reasons', []).append('video.mp4 changed during QC')
    (folder / 'qc.json').write_text(json.dumps(qc, indent=1, default=str), encoding='utf-8')
    upload = {k: job.get(k) for k in ('title', 'description', 'tags', 'format')}
    upload.update(file=video, ai_disclosure=True, ready=qc['pass'])
    if job['format'] == 'long':   # custom thumbnail: best hero frame + 2-4 word hook
        try:
            import thumbnail
            # landscape hero art (no cover logos, fills 16:9) beats a video frame
            from PIL import Image
            pics = list(dict.fromkeys(b['image'] for b in sb['beats'] if b.get('image')))
            sizes = {p: Image.open(p).size for p in pics}
            wide = sorted((p for p in pics if sizes[p][0] / sizes[p][1] >= 1.25 and sizes[p][0] >= 1000), key=lambda p: -sizes[p][0])
            if wide:
                frame = wide[0]
            else:
                c = thumbnail.candidates(video, folder / 'thumb_frames', count=6)
                frame = c[0] if isinstance(c[0], str) else next(v for v in c[0].values() if str(v).lower().endswith(('.jpg', '.png')))
            text = job.get('thumb_text') or (re.findall(r'\*(.+?)\*', job['script']) or [job['title']])[0].upper()
            thumbnail.build(frame, text, str(folder / 'thumbnail.jpg'))
            upload['thumbnail'] = str(folder / 'thumbnail.jpg')
        except Exception as e:
            print('thumbnail failed', e, file=sys.stderr)
    (folder / 'upload.json').write_text(json.dumps(upload, indent=1), encoding='utf-8')
    print(json.dumps({'id': job['id'], 'pass': qc['pass'], 'lufs': qc['integrated_lufs'], 'peak': qc['true_peak'],
                      'stale': qc.get('longest_stale_sec'), 'fails': qc['fail_reasons']}))
    return upload


if __name__ == '__main__':
    run(sys.argv[1])
