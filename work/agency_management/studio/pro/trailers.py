"""Real film clips for Shorts (owner, 22 Nov: "like Crazy Explain - real movie clips that show what is said").

For a Short whose job names its film ("subject"), the film's official trailer is fetched once (yt-dlp, cached),
split into shots at its cuts, and every shot's middle frame is scored with SigLIP against each sentence. The best
matching shot becomes that sentence's clip (2-3.5 s, cut on the shot boundaries, no audio). The strict picture check
(matchcheck.py) then looks at every chosen clip like any other picture, so a clip that does not show its sentence is
dropped. Skipped: the first 5 s (studio logos), the last 15 s (title and credits), black frames and very short shots.

Owner's decision (22 Nov): trailer clips may draw copyright claims; the AI-content label stays on as always.
"""
import json
import re
import subprocess
from pathlib import Path

from .. import legacy
from . import match

SOURCES = legacy.PROJECT / 'work' / 'sources' / 'trailers'
MIN_SHOT, MAX_CLIP = 1.0, 3.5
SKIP_HEAD, SKIP_TAIL = 5.0, 15.0


def slug(text):
    from sections.common import slug as make_slug
    return make_slug(text)


def fetch(subject, ff, log=print):
    """The film's official trailer as mp4 (<= 720p), cached per subject. None when none is found."""
    out = SOURCES / f'{slug(subject)}.mp4'
    if out.exists() and out.stat().st_size > 200_000:
        return out
    SOURCES.mkdir(parents=True, exist_ok=True)
    try:
        import yt_dlp
    except ImportError:
        log('trailers: yt-dlp is not installed')
        return None
    with yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'skip_download': True, 'extract_flat': True}) as y:
        found = y.extract_info(f'ytsearch8:{subject} official trailer', download=False) or {}
    picks = [e for e in found.get('entries') or []
             if 'trailer' in (e.get('title') or '').lower()
             and not re.search(r'reaction|breakdown|explained|review|fan made|concept|parody', (e.get('title') or '').lower())
             and 0 < (e.get('duration') or 0) <= 400]
    opts = {'quiet': True, 'no_warnings': True, 'noplaylist': True, 'outtmpl': str(out.with_suffix('.%(ext)s')),
            'format': 'bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/b[height<=720]',
            'merge_output_format': 'mp4', 'ffmpeg_location': str(Path(ff).parent)}
    for pick in picks[:4]:                       # region-blocked or removed uploads: try the next official trailer
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([pick.get('url') or f"https://www.youtube.com/watch?v={pick['id']}"])
        except Exception as e:
            log('trailers: unavailable, trying the next one:', pick.get('title'), str(e)[:120])
            continue
        if out.exists():
            (SOURCES / f'{slug(subject)}.json').write_text(json.dumps({'subject': subject, 'title': pick.get('title'),
                                                                       'id': pick.get('id'), 'channel': pick.get('channel')},
                                                                      indent=1), encoding='utf-8')
            return out
    log('trailers: no downloadable official trailer for', subject)
    return None


def duration(path, ff):
    from sections.common import duration as probe_duration
    probe = str(Path(ff).with_name(Path(ff).name.replace('ffmpeg', 'ffprobe')))
    return probe_duration(path, probe, invalid=0.0)


def shots(path, ff, threshold=.32):
    """(start, end) of each shot between the trailer's cuts, without logos, title cards and credits."""
    total = duration(path, ff)
    r = subprocess.run([ff, '-hide_banner', '-i', str(path), '-an', '-vf', f"select='gt(scene,{threshold})',showinfo",
                        '-f', 'null', '-'], capture_output=True, text=True, errors='replace')
    cuts = [0.0] + [float(m) for m in re.findall(r'pts_time:([\d.]+)', r.stderr)] + [total]
    out = []
    for a, b in zip(cuts, cuts[1:]):
        if b - a >= MIN_SHOT and a >= SKIP_HEAD and b <= total - SKIP_TAIL:
            out.append((round(a, 2), round(b, 2)))
    return out[:60]


def frame(path, t, ff):
    from PIL import Image
    import io
    p = subprocess.run([ff, '-v', 'error', '-ss', f'{t:.2f}', '-i', str(path), '-frames:v', '1', '-vf', 'scale=384:-2',
                        '-f', 'image2pipe', '-vcodec', 'png', '-'], capture_output=True)
    return Image.open(io.BytesIO(p.stdout)).convert('RGB') if p.stdout else None


def cut(path, a, b, out, ff):
    """A clean clip of one shot (no audio), up to MAX_CLIP seconds from the middle of the shot."""
    length = min(MAX_CLIP, b - a)
    start = a + max(0.0, (b - a - length) / 2)
    subprocess.run([ff, '-v', 'error', '-ss', f'{start:.2f}', '-i', str(path), '-t', f'{length:.2f}', '-an',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-y', str(out)],
                   capture_output=True)
    return out if out.exists() and out.stat().st_size > 20_000 else None


def assign(job, plan, beats, folder, ff, log=print, banned=()):
    """Give each sentence the trailer shot that matches it best (beats = visuals.json beats, updated in place).
    `banned`: picture files that must not be used again; a banned trailer clip bans its shot (same start time),
    whichever video's folder it was cut into. Returns how many sentences got a trailer clip."""
    if job.get('format') != 'short' or not job.get('subject') or isinstance(job.get('compare'), dict):
        return 0
    try:
        trailer = fetch(job['subject'], ff, log)
    except Exception as e:                       # no network / blocked / removed: the Short keeps its stills
        log('trailers: fetch failed', e)
        return 0
    if not trailer:
        return 0
    cand = []
    for a, b in shots(trailer, ff):
        im = frame(trailer, (a + b) / 2, ff)
        if im is not None and sum(im.convert('L').getdata()) / (im.width * im.height) > 28:   # not a black frame
            cand.append(((a, b), im))
    if not cand:
        return 0
    gone = {m.group(1) for m in (re.fullmatch(r'trailer_\d+_(\d+)\.mp4', Path(str(f)).name) for f in banned) if m}
    used, n = {k for k, ((a, _), _) in enumerate(cand) if str(int(a * 10)) in gone}, 0
    Path(folder).mkdir(parents=True, exist_ok=True)
    for i, (pb, vb) in enumerate(zip(plan['beats'], beats)):
        pos = [pb.get('must_show') or pb['text'], pb['text']]
        scores = match.score([im for _, im in cand], pos, pb.get('must_not_show') or [])
        order = sorted(range(len(cand)), key=lambda k: -(scores[k]['pos'] - max(0, scores[k]['neg']) * .5))
        k = next((k for k in order if scores[k]['ok'] and k not in used), None)
        if k is None:
            continue
        used.add(k)
        a, b = cand[k][0]
        clip = cut(trailer, a, b, Path(folder) / f'trailer_{i + 1:02d}_{int(a * 10)}.mp4', ff)
        if clip:
            vb['clip'] = str(clip)              # the film's own moving shot leads this sentence (board.py)
            vb['trailer'] = True
            n += 1
    return n
