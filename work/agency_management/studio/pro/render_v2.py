"""documentary_v2 render (Phases 8.3 + 8.4): timeline -> frames -> encode -> the existing QC.

    venv python -m studio.pro.render_v2 <video_dir>

Per shot: archive stills with motivated crops (or the whole picture in a matte when a 9:16 crop would cut the
subject), licensed clips at their verified interval, original graphics; documentary grade (no tint, grain or
vignette; black-and-white stays black-and-white; conservative levels only); illustrative tag, photo credit, hook,
evidence label on a single-source opening and large measured captions drawn on the frame inside the safe area.
Audio: the narration leads (optional licensed music bed well under it), loudness -14 LUFS / <= -2 dBTP.
Then the same technical QC as every video (visual_qc + EBU R128 -> qc.json, media_probe.json), upload.json with
the AI label, subtitles.srt from the same cues, storyboard.json projection, provenance.json and CREDITS.md."""
import hashlib
import json
import re
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .. import legacy
from ..state import read_json, write_json
from . import graphics, graphics_v2, render_scratch

INK, SHADOW, MUTED = (255, 255, 255), (0, 0, 0), (205, 210, 220)


def ease(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


# ---------------------------------------------------------------- grade
def grade_still(img):
    """Documentary grade: never tint or desaturate; a black-and-white photo stays black-and-white; only a picture with
    a narrow tonal range gets a conservative levels stretch (0.5 % clip) - no invented detail, no crushed shadows."""
    img = img.convert('RGB')
    arr = np.asarray(img, dtype=np.int16)
    gray = abs(arr[..., 0] - arr[..., 1]).mean() < 3 and abs(arr[..., 1] - arr[..., 2]).mean() < 3
    lum = np.asarray(img.convert('L'))
    lo, hi = np.percentile(lum, 1), np.percentile(lum, 99)
    if hi - lo < 170:
        img = ImageOps.autocontrast(img, cutoff=0.5)
    if gray:
        img = ImageOps.grayscale(img).convert('RGB')
    return img


# ---------------------------------------------------------------- text helpers
def font(size, bold=True):
    return graphics_v2.font(size, bold)


def caption_font(H, share, typeface=font):
    """The font size whose capital-letter ink height is `share` of the frame height (measured, not nominal)."""
    target = H * share
    size = int(target)
    while size < 400:
        f = typeface(size)
        bb = f.getbbox('HXE')
        if bb[3] - bb[1] >= target:
            return f
        size += 2
    return typeface(size)


def outlined(d, xy, text, f, fill=INK, stroke=None):
    stroke = stroke if stroke is not None else max(4, int(f.size * .09))
    d.text(xy, text, font=f, fill=fill, stroke_width=stroke, stroke_fill=SHADOW)


def plate(d, box, alpha=150):
    d.rounded_rectangle(box, radius=14, fill=(0, 0, 0, alpha))


# ---------------------------------------------------------------- shot frames
def still_frames(shot, n, W, H, cache):
    path = shot['asset']
    if path not in cache:
        cache.clear()
        with Image.open(path) as im:
            cache[path] = grade_still(im)
    art = cache[path]
    cam = shot['camera']
    s, e = np.array(cam['start'], float), np.array(cam['end'], float)
    if cam['mode'] == 'contain':
        bg = ImageOps.fit(art, (W, H), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(38))
        bg = Image.blend(bg, Image.new('RGB', (W, H), (8, 10, 14)), .55)
        box_w, box_h = W * .94, H * .52                  # above the caption band, below the top labels
        k = min(box_w / art.width, box_h / art.height)
        z0, z1 = cam['zoom']
        for i in range(n):
            z = z0 + (z1 - z0) * ease(i / max(1, n - 1))
            fw, fh = int(art.width * k * z), int(art.height * k * z)
            fg = art.resize((fw, fh), Image.Resampling.BILINEAR)
            frame = bg.copy()
            frame.paste(fg, ((W - fw) // 2, int(H * .40 - fh / 2)))
            yield frame
        return
    for i in range(n):
        r = s + (e - s) * ease(i / max(1, n - 1))
        yield art.crop(tuple(int(round(v)) for v in r)).resize((W, H), Image.Resampling.BILINEAR)


def load_art(shot, cache):
    path = shot['asset']
    if path not in cache:
        cache.clear()
        with Image.open(path) as im:
            cache[path] = grade_still(im)
    return cache[path]


def clip_frames_native(shot, n, ff, fps, width=1080):
    """Decoded clip frames at their own aspect ratio (styles frame them; never stretched to the screen)."""
    probe = subprocess.run([ff.replace('ffmpeg', 'ffprobe') if 'ffmpeg' in Path(ff).name else 'ffprobe', '-v', 'error',
                            '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', shot['asset']],
                           capture_output=True, text=True).stdout.strip().split(',')
    sw, sh = (int(probe[0]), int(probe[1])) if len(probe) == 2 and all(x.isdigit() for x in probe) else (width, width * 9 // 16)
    w = min(width, sw * 2) // 2 * 2
    h = int(round(w * sh / sw / 2)) * 2
    cmd = [ff, '-v', 'error', '-ss', str(shot.get('ss', 0)), '-i', shot['asset'], '-frames:v', str(n),
           '-vf', f'scale={w}:{h},fps={fps}', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-']
    raw = subprocess.run(cmd, capture_output=True).stdout
    frames = [Image.frombuffer('RGB', (w, h), raw[k:k + w * h * 3]) for k in range(0, len(raw) - w * h * 3 + 1, w * h * 3)]
    if not frames:
        raise RuntimeError(f"clip {Path(shot['asset']).name} could not be decoded")
    for i in range(n):
        yield frames[min(i, len(frames) - 1)]


def clip_frames(shot, n, W, H, ff, fps):
    cmd = [ff, '-v', 'error', '-ss', str(shot.get('ss', 0)), '-i', shot['asset'], '-frames:v', str(n),
           '-vf', f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps}',
           '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-']
    raw = subprocess.run(cmd, capture_output=True).stdout
    frames = [Image.frombuffer('RGB', (W, H), raw[k:k + W * H * 3]) for k in range(0, len(raw) - W * H * 3 + 1, W * H * 3)]
    if not frames:
        raise RuntimeError(f"clip {Path(shot['asset']).name} could not be decoded")
    for i in range(n):
        yield frames[min(i, len(frames) - 1)]


PUBLISHER_HOSTS = {'nasa.gov': 'NASA', 'apollojournals.org': 'Apollo Flight Journal', 'si.edu': 'Smithsonian',
                   'loc.gov': 'Library of Congress', 'archives.gov': 'National Archives', 'esa.int': 'ESA',
                   'britannica.com': 'Britannica', 'bundesarchiv.de': 'Bundesarchiv'}


def publisher(url):
    host = re.sub(r'^www\.', '', re.sub(r'^https?://', '', str(url or '')).split('/')[0]).lower()
    return next((name for dom, name in PUBLISHER_HOSTS.items() if host == dom or host.endswith('.' + dom)), host)


def source_text(g, claims):
    """Graphic source line for viewers, built ONLY from the verified sources of the claims the graphic cites (free
    text in the plan is never shown). A graphic citing no verified claim cannot be rendered."""
    names = []
    for cid in re.findall(r'\bc\d{2}\b', str(g.get('source') or '')):
        c = claims.get(cid) or {}
        if c.get('status') != 'verified':
            raise RuntimeError(f'graphic cites {cid}, which is not a verified claim')
        names += [publisher(src.get('url')) for src in c.get('sources') or [] if src.get('url')]
    names = [n for n in dict.fromkeys(names) if n]
    if not names:
        raise RuntimeError(f"graphic {g.get('type')} cites no verified source")
    return ', '.join(names)


CREDIT_Y = .585          # left, above the two-line caption block (which starts near .65 H)
PUBLISHERS = {'nasa': 'NASA', 'loc': 'LIBRARY OF CONGRESS', 'nara': 'NATIONAL ARCHIVES', 'wikimedia': 'WIKIMEDIA COMMONS',
              'openverse': '', 'pexels': '', 'pixabay': ''}


def evidence_label(shot):
    """What the opening still IS, from its own metadata only: "NASA ARCHIVE PHOTO" (+ " · <date>" when the asset
    record carries one). Never a hard-coded date or publisher."""
    who = PUBLISHERS.get(str(shot.get('provider') or '').lower(), '')
    kind = tx('archive') if shot.get('role') == 'authentic' else tx('illustrative_photo')
    lab = (f'{kind} {who}' if graphics_v2.LANG[0] == 'de' else f'{who} {kind}').strip()     # "ARCHIVFOTO NASA"
    return f"{lab} · {shot['date'].upper()}" if shot.get('date') else lab


# a sample-peak limiter lets inter-sample peaks and the AAC encoder overshoot through: Hubble DE (27 Nov) measured
# -0.4 dBTP with limit=0.75 at 48 kHz. Oversampled limiting with ~3 dB encoder headroom, as studio/pro/audio.py
# learned on 21 Nov.
TRUE_PEAK_LIMITER = 'aresample=192000,alimiter=limit=0.70:level=false:attack=1:release=50,aresample=48000'   # -3.1 dB
TARGET_LUFS = -14.0


def _meter(ff: str, path: Path, **process_options) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) of an audio file (EBU R128, 4x oversampled peak)."""
    m = subprocess.run([ff, '-nostats', '-i', str(path), '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                       capture_output=True, text=True, check=False, **process_options).stderr.rsplit('Summary:', 1)[-1]
    i = re.search(r'I:\s+([\-\d.]+) LUFS', m)
    p = re.search(r'Peak:\s+([\-\d.]+) dBFS', m)
    return (float(i.group(1)) if i else TARGET_LUFS, float(p.group(1)) if p else 0.0)


def master(ff: str, src: Path, out: Path, **process_options) -> dict:
    """Measured gain to -14 LUFS into an oversampled limiter with a -3.1 dB ceiling (headroom for the AAC encoder),
    corrected by measurement (at most three passes: limiting costs loudness). Hubble DE (27 Nov) failed technical QC
    at -0.4 dBTP with single-pass loudnorm + alimiter auto-level; the QC limits themselves are unchanged."""
    measured, _ = _meter(ff, src, **process_options)
    gain = round(TARGET_LUFS - measured, 2)
    passes = []
    for _ in range(3):
        subprocess.run([ff, '-v', 'error', '-i', str(src), '-af', f'volume={gain}dB,{TRUE_PEAK_LIMITER}', '-ar', '48000',
                        '-ac', '2', '-c:a', 'pcm_f32le', '-y', str(out)], check=True, **process_options)
        lufs, peak = _meter(ff, out, **process_options)
        passes.append({'gain_db': gain, 'lufs': lufs, 'true_peak': peak})
        if abs(lufs - TARGET_LUFS) <= 0.4:
            break
        gain = round(gain + (TARGET_LUFS - lufs), 2)
    return {'measured_lufs': measured, 'passes': passes}


def reveal_times(g, shot, words, fps):
    """Each graphic item appears when the narration says it: the first aligned word of the item's text in the same
    beat. Already said before the graphic starts -> shown at once (staggered by 0.15 s); not said -> default rhythm."""
    if g.get('type') == 'steps':
        items = [str(x) for x in g.get('steps') or []]
    elif g.get('type') == 'comparison':
        items = [str((g.get('left') or {}).get('label') or ''), str((g.get('right') or {}).get('label') or ''), '']
    elif g.get('type') == 'focus':
        items = [str(g.get('top') or ''), str(g.get('bottom') or '')]
    else:
        return []
    t0, t1 = shot['start_frame'] / fps, shot['end_frame'] / fps
    beat_words = [w for w in words if w.get('beat_id') == shot['beat_id']]
    key = lambda s: re.sub(r'[^\w]', '', s.lower())
    out, used = [], 0
    for k, item in enumerate(items):
        if g.get('type') == 'focus':
            # a label's words need not open the sentence ("Hubble 1990: edge light misses" is said as "light from the
            # edge"): the earliest spoken content word of the label times it (Hubble pilot 27 Nov, D2: late reveal)
            keys = [key(x) for x in item.split() if len(key(x)) > 3 and not key(x).isdigit()]
            hits = [w for w in beat_words if any(key(w['text']).startswith(k) for k in keys)]
            hit = min(hits, key=lambda w: float(w['start'])) if hits and k > 0 else None
        else:
            first = next((key(x) for x in item.split() if len(key(x)) > 2), '')
            hit = next((w for w in beat_words if first and key(w['text']).startswith(first)), None)
        if not hit:
            out.append(None)
            continue
        t = float(hit['start'])
        frac = (t - t0) / max(0.01, t1 - t0)
        if frac < 0:
            frac = 0.03 * used                        # already spoken: build up quickly
            used += 1
        out.append(round(min(.9, max(0.0, frac)), 3))
    if g.get('type') == 'steps':
        # steps are a chain: a later step never appears before an earlier one, even when its words were said first
        # (Hubble pilot 27 Nov: 'edge' had been spoken a sentence earlier, so step 3 showed alone before steps 1-2)
        last = -1.0
        for k, x in enumerate(out):
            if x is not None:
                out[k] = x = round(min(.9, max(x, last + .03)), 3)
                last = x
    if g.get('type') == 'focus':
        out[0] = 0.0                                                # the correct case is the reference: shown first
        if out[1] is not None:
            out[1] = max(out[1], round(min(.9, 1.0 / max(0.01, t1 - t0)), 3))   # at least 1 s after it
    if g.get('type') == 'comparison' and out[:2] and all(x is not None for x in out[:2]):
        out[2] = round(min(.9, max(out[0], out[1]) + .08), 3)       # the verdict follows the second item
    return out


def backdrop_for(shot, shots, W, H):
    """The archive still a graphic sits on: the same beat's still, else the nearest earlier still (None: plain slate)."""
    stills = [s for s in shots if s['kind'] == 'still']
    same = [s for s in stills if s['beat_id'] == shot['beat_id']]
    before = [s for s in stills if s['end_frame'] <= shot['start_frame']]
    pick = (same or before[-1:] or [None])[0]
    if pick is None:
        return None
    try:
        with Image.open(pick['asset']) as im:
            return ImageOps.fit(im.convert('RGB'), (W, H), Image.Resampling.BILINEAR)
    except OSError:
        return None


TEXT = {'en': {'photo': 'PHOTO', 'archive': 'ARCHIVE PHOTO', 'illustrative_photo': 'ILLUSTRATIVE PHOTO',
               'illustrative': 'ILLUSTRATIVE FOOTAGE', 'public_domain': 'PUBLIC DOMAIN'},
        'de': {'photo': 'FOTO', 'archive': 'ARCHIVFOTO', 'illustrative_photo': 'SYMBOLFOTO', 'illustrative': 'SYMBOLBILD',
               'public_domain': 'GEMEINFREI'}}


def tx(key):
    return TEXT.get(graphics_v2.LANG[0], TEXT['en'])[key]


def credit_text(shot):
    c = str(shot.get('credit') or '')
    if 'Credit: NASA' in c or (shot.get('role') == 'authentic' and 'nasa' in c.lower()):
        return f"{tx('photo')}: NASA"
    m = re.search(r'by (.+?), (CC [^()]+|Public domain)', c)
    if m:
        lic = tx('public_domain') if m.group(2).strip().lower() == 'public domain' else m.group(2).strip()
        return f"{tx('photo')}: {m.group(1)[:40]} / {lic}".upper()
    # the creator and licence the source API stated, from the record saved next to the file (26 Nov review D1:
    # public-domain Openverse photos showed only "ARCHIVE PHOTO")
    rec = read_json(Path(str(shot.get('asset') or '')).with_suffix('.json')) or {}
    who, lic = str(rec.get('credit') or '').strip(), str(rec.get('licence') or '').strip()
    who = re.sub(r'^(.{6,}?)\1', r'\1', who)         # "Unknown authorUnknown author" (Commons Artist field, 28 Nov)
    if who:
        lic = tx('public_domain') if lic.lower() in ('public domain', 'pdm', 'cc0') else lic
        return f"{tx('photo')}: {who[:40]}" + (f' / {lic[:24]}' if lic else '')
    return tx('archive') if shot.get('role') == 'authentic' else ''


# ---------------------------------------------------------------- the render
def _stop_encoder(encoder):
    if encoder.poll() is None:
        encoder.terminate()
    try:
        encoder.wait(timeout=5)
    except subprocess.TimeoutExpired:
        encoder.kill()
        encoder.wait(timeout=5)
    finally:
        if encoder.stdin is not None:
            encoder.stdin.close()


def render(folder):
    with ExitStack() as cleanup:
        return _render(folder, cleanup)


def _render(folder, cleanup):
    from ..usage import usage
    import time as _time
    t_start = _time.time()
    folder = Path(folder)
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    from sections.edit import captions_v2, timeline_v2
    from sections.pictures import assets_v2
    from sections.setup import profile as profiles
    ff = cv.FF
    snap = profiles.load(folder)
    graphics_v2.LANG[0] = str(snap.get('locale') or 'en')       # every on-screen word in the video's language
    prof = snap['payload']
    W, H, fps = int(prof['width']), int(prof['height']), int(prof['fps'])
    pro, beats = read_json(folder / 'pro_job.json'), read_json(folder / 'beats.json')['beats']
    # Phase 8.10: the channel's voice + style choice frozen in this video's profile; None = the original look
    from . import style_v2
    look = style_v2.Look(prof['creative'], beats, W, H) if prof.get('creative') else None
    impact_beats: set = set()
    plan, dec = read_json(folder / 'directed_plan.json'), read_json(folder / 'asset_decisions.json')
    problem = assets_v2.bytes_problem(dec)
    if problem:
        raise RuntimeError('asset check: ' + problem)
    for r in dec['shots']:                          # an example / other-time photo is never shown without saying so
        sel = r.get('selected') or {}
        if sel and assets_v2.depiction_problems({'depiction': sel.get('depiction'), 'on_screen_label': sel.get('context_label')}):
            raise RuntimeError(f"asset check: {r['shot_id']} has no depiction / on-screen label - run the visuals stage")
    narration = folder / 'narration.wav'
    narr_s = cv.duration(str(narration))
    align = read_json(folder / 'alignment.json') or {}
    narration_sha = sha256(narration)
    # Phase 8.5: captions and cuts use the real speech alignment of THIS narration - never estimated timings
    if (align.get('key') or {}).get('audio_sha256') != narration_sha or not align.get('words'):
        raise RuntimeError('alignment.json is missing or belongs to another narration - run the align stage')
    words = [{'text': w['text'].strip(), 'start': float(w['start']), 'end': float(w['end']), 'beat_id': w.get('beat_id')}
             for w in align['words'] if str(w['text']).strip()]
    sizes = {}
    for r in dec['shots']:
        sel = r.get('selected')
        if sel and sel['path'].lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
            with Image.open(sel['path']) as im:
                sizes[sel['path']] = im.size
    tl = timeline_v2.build(plan, dec, beats, words, narr_s, prof, sizes)
    if look:
        look.plan_styles(tl['shots'])
    bad = timeline_v2.problems(tl)
    if bad:
        raise RuntimeError('timeline: ' + '; '.join(bad))
    claims = {c['id']: c for c in (read_json(folder / 'factcheck.json') or {}).get('claims') or []}
    # captions: measured font, safe width
    cap = prof['captions']
    cf = caption_font(H, sum(cap['glyph_height_share']) / 2, look.caption_typeface if look else font)
    probe = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    max_w = W * (cap['safe_x'][1] - cap['safe_x'][0]) - 2 * max(4, int(cf.size * .09))
    def measure_caption(text):
        return (look.caption_width(probe, text.upper(), cf.size) if look
                else probe.textbbox((0, 0), text.upper(), font=cf)[2])

    cue_list = captions_v2.cues(words, measure_caption, max_w,
                                cap['words'][0], cap['words'][1], cap['cps_flag'], str(snap.get('locale') or 'en'))
    hook = str(plan.get('hook', {}).get('hook_text') or pro.get('hook_text') or '').upper()
    hf, lf, tf = font(int(W * .072)), font(int(W * .036), bold=False), font(int(W * .046))   # labels readable on a phone
    label_at = {e['frame']: e for e in tl['events'] if e['kind'] == 'evidence_label'}
    label_frame = min(label_at) if label_at else None
    tmp, encoder_options = cleanup.enter_context(render_scratch.allocate(folder))
    silent = tmp / 'silent.mp4'
    enc = subprocess.Popen([ff, '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(fps), '-i', '-',
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p', '-y', str(silent)],
                           stdin=subprocess.PIPE, **encoder_options)
    cleanup.callback(_stop_encoder, enc)
    cache = {}
    frame_no = 0
    tag_text = tx('illustrative')
    # Phase 8.10c: the opening shot's label sits below the hook title (they collided at H*.21 in both 27 Nov samples)
    label_y = {}
    if hook and tl['shots']:
        probe_d = ImageDraw.Draw(Image.new('RGB', (W, H)))
        bottom = (look.title_bottom(probe_d, hook, tl['shots'][0]) if look
                  else H * .12 + len(graphics_v2.wrap(probe_d, hook, hf, W * .80)[:2]) * hf.size * 1.1)
        hook_end = int(2.4 * fps)
        # 28 Nov review: the first cut (2.13 s) came while the hook was still on screen - every shot that starts during
        # the hook keeps its label below it and holds its exhibit stamp until the hook has gone
        for sh in tl['shots']:
            if sh['start_frame'] < hook_end:
                label_y[id(sh)] = max(H * .21, bottom + H * .015)
                if look:
                    look.hook_until[str(sh.get('shot_id'))] = hook_end - sh['start_frame']
    for shot in tl['shots']:
        n = shot['end_frame'] - shot['start_frame']
        if shot['kind'] == 'still' and look:
            impact = style_v2.is_impact(look, shot) and shot.get('beat_id') not in impact_beats
            if impact:
                impact_beats.add(shot.get('beat_id'))
            gen = look.still_frames(shot, load_art(shot, cache), n, fps, impact)
        elif shot['kind'] == 'clip' and look:
            gen = (look.clip_frame(shot, fr, i / fps) for i, fr in enumerate(clip_frames_native(shot, n, ff, fps)))
        elif shot['kind'] == 'still':
            gen = still_frames(shot, n, W, H, cache)
        elif shot['kind'] == 'clip':
            gen = clip_frames(shot, n, W, H, ff, fps)
        else:
            g = dict(shot['graphic'] or {})
            g['source'] = source_text(g, claims)
            g['_reveal'] = reveal_times(g, shot, words, fps)
            g['_fps'] = fps
            if hook:
                g['_title_after_frames'] = max(0, int(2.4 * fps) - shot['start_frame'])
            gen = graphics_v2.frames(g, n, W, H, backdrop=backdrop_for(shot, tl['shots'], W, H))
        for k, frame in enumerate(gen):
            t = frame_no / fps
            if look:
                frame = look.finish(frame.convert('RGB'), shot, k)
            img = frame.convert('RGBA')
            over = Image.new('RGBA', (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(over)
            if shot['kind'] != 'graphic':
                credit = credit_text(shot)
                if credit:                        # 28 Nov review: credits ran off the right edge
                    credit = graphics.fit_text(d, credit, lf, W * .84)
                    bb = d.textbbox((0, 0), credit, font=lf)
                    plate(d, (W * .08 - 10, H * CREDIT_Y - 6, W * .08 + bb[2] + 10, H * CREDIT_Y + bb[3] + 8), alpha=120)
                    d.text((W * .08, H * CREDIT_Y), credit, font=lf, fill=(236, 238, 242, 235))
                context = shot.get('context_label') or (tag_text if shot.get('role') in ('illustrative', 'discovery') else '')
                if context and label_frame is not None and shot is tl['shots'][0] and frame_no < label_frame:
                    context = ''                  # single-source opening: the label IS the first meaningful change
                if context:                       # honest label for an example / other-time / illustrative picture
                    context = graphics.fit_text(d, context, tf, W * .82)
                    ly = label_y.get(id(shot), H * .21) if t < 2.4 else H * .21
                    bb = d.textbbox((0, 0), context, font=tf)
                    plate(d, (W * .08 - 12, ly - 8, W * .08 + bb[2] + 12, ly + bb[3] + 10))
                    d.text((W * .08, ly), context, font=tf, fill=INK)
            if (label_frame is not None and frame_no >= label_frame and shot is tl['shots'][0]
                    and shot['kind'] != 'graphic' and not shot.get('context_label')):
                lab = evidence_label(shot)
                a = int(255 * ease((frame_no - label_frame) / (fps * .25)))
                ly = label_y.get(id(shot), H * .21) if t < 2.4 else H * .21
                bb = d.textbbox((0, 0), lab, font=tf)
                plate(d, (W * .08 - 12, ly - 8, W * .08 + bb[2] + 12, ly + bb[3] + 10), alpha=int(a * .6))
                d.text((W * .08, ly), lab, font=tf, fill=(255, 255, 255, a))
            if hook and t < 2.4 and look:
                look.title(d, hook, t, tl['shots'][0])
            elif hook and t < 2.4:
                a = int(255 * min(1, t / .15) * min(1, (2.4 - t) / .3))
                lines = graphics_v2.wrap(d, hook, hf, W * .80)
                y = H * .12
                for line in lines[:2]:
                    bb = d.textbbox((0, 0), line, font=hf)
                    d.text(((W - (bb[2] - bb[0])) / 2 - bb[0], y), line, font=hf, fill=(255, 214, 90, a), stroke_width=6, stroke_fill=(0, 0, 0, a))
                    y += hf.size * 1.1
            cue = next((c for c in cue_list if c['start'] <= t < c['end']), None)
            if cue and look:
                look.caption(d, [ln.upper() for ln in cue['lines']], cf.size, cap['safe_y'][1], t, words)
            elif cue:
                lines = [ln.upper() for ln in cue['lines']]
                lh = cf.size * 1.12
                y = H * cap['safe_y'][1] - lh * len(lines) - H * .02
                for line in lines:
                    bb = d.textbbox((0, 0), line, font=cf)
                    outlined(d, ((W - (bb[2] - bb[0])) / 2 - bb[0], y), line, cf)
                    y += lh
            enc.stdin.write(Image.alpha_composite(img, over).convert('RGB').tobytes())
            frame_no += 1
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError('video encode failed')
    if frame_no != tl['duration_frames']:
        raise RuntimeError(f"rendered {frame_no} frames, the timeline has {tl['duration_frames']}")
    # audio: narration first; a licensed music bed (if one is available) stays well under it
    from . import audio
    music, music_credit = audio.pick_music('uplifting', 'tiktok' if pro.get('lang', 'en') != 'en' else 'youtube')
    total = tl['duration_frames'] / fps
    music_gain = 0.10
    if look:                                    # the style's own score + effects, synthesised here (no licence)
        import soundfile
        from . import sound_v2
        music = str(tmp / 'style_score.wav')
        soundfile.write(music, sound_v2.track(look, tl['shots'], fps, total + 1), sound_v2.SR, subtype='FLOAT')
        music_credit, music_gain = 'original score and sound effects synthesised by the factory (no licence needed)', 0.8
    mix, premix = tmp / 'mix.wav', tmp / 'premix.wav'
    if music:
        fc = (f'[0:a]apad,atrim=0:{total:.3f},asplit=2[nar][key];[1:a]volume={music_gain},atrim=0:{total:.3f}[m];'
              f'[m][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=300[md];[nar][md]amix=inputs=2:normalize=0')
        subprocess.run([ff, '-v', 'error', '-i', str(narration), '-stream_loop', '-1', '-i', music, '-filter_complex', fc,
                        '-ar', '48000', '-ac', '2', '-c:a', 'pcm_f32le', '-y', str(premix)], check=True, **encoder_options)
    else:
        subprocess.run([ff, '-v', 'error', '-i', str(narration), '-af', f'apad,atrim=0:{total:.3f}', '-ar', '48000', '-ac', '2',
                        '-c:a', 'pcm_f32le', '-y', str(premix)], check=True, **encoder_options)
        music_credit = 'none (voice only)'
    master(ff, premix, mix, **encoder_options)
    video = folder / 'video.mp4'
    for f in ('qc.json', 'upload.json', 'media_probe.json'):
        (folder / f).unlink(missing_ok=True)
    subprocess.run([ff, '-v', 'error', '-i', str(silent), '-i', str(mix), '-map', '0:v', '-map', '1:a', '-c:v', 'copy',
                    '-c:a', 'aac', '-b:a', '192k', '-shortest', '-movflags', '+faststart', '-y', str(video)], check=True, **encoder_options)
    # artefacts bound to this export
    tl['captions'] = {'font_size': cf.size, 'cap_height_px': cf.getbbox('HXE')[3] - cf.getbbox('HXE')[1], 'cues': cue_list}
    if look:                                    # which style presented each shot (owner review, creative QC)
        tl['style'] = {'weights': look.weights, 'per_shot': dict(look.choice), 'prefs_version': prof['creative'].get('prefs_version')}
    tl['audio'] = {'music': music_credit, 'narration_sha256': narration_sha, 'alignment_key': align.get('key')}
    wall = _time.time() - t_start
    tl['performance'] = {'wall_seconds': round(wall, 1), **usage(),
                         'frames': frame_no,
                         'frames_per_second': round(frame_no / max(0.1, wall), 1), 'note': 'before QC and provenance'}
    write_json(folder / 'timeline_v2.json', tl)
    (folder / 'subtitles.srt').write_text(captions_v2.srt(cue_list), encoding='utf-8')
    beat_index = {b['id']: i for i, b in enumerate(beats)}
    sb = {'format': 'short', 'lang': pro.get('lang', 'en'), 'narration': str(narration), 'script': pro['script'], 'profile': snap['profile_id'],
          'beats': [{'mode': 'card' if s['kind'] == 'graphic' else s['kind'], **({'image': s['asset']} if s['kind'] == 'still' else {}),
                     **({'clip': s['asset']} if s['kind'] == 'clip' else {}), **({'graphic': s['graphic']} if s['kind'] == 'graphic' else {}),
                     **({'tag': tag_text} if s.get('role') in ('illustrative', 'discovery') else {}),
                     'start': round(s['start_frame'] / fps, 3), 'end': round(s['end_frame'] / fps, 3), 'sent': beat_index[s['beat_id']],
                     'shot_id': s['shot_id']} for s in tl['shots']]}
    write_json(folder / 'storyboard.json', sb)
    legacy.add_import_paths()
    import visual_qc
    measured = sha256(video)
    qc = visual_qc.analyse(str(video))
    lufs = subprocess.run([ff, '-hide_banner', '-nostats', '-i', str(video), '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                          capture_output=True, text=True).stderr.rsplit('Summary:', 1)[-1]
    qc['integrated_lufs'] = float(re.search(r'I:\s*([\-\d.]+) LUFS', lufs).group(1))
    qc['true_peak'] = float(re.search(r'Peak:\s*([\-\d.]+) dBFS', lufs).group(1))
    qc['pass'] = qc['visual_pass'] and abs(qc['integrated_lufs'] + 14) <= 1.5 and qc['true_peak'] <= -1.0
    qc['video_sha256'] = measured
    if sha256(video) != measured:
        qc['pass'] = False
        qc.setdefault('fail_reasons', []).append('video.mp4 changed during QC')
    write_json(folder / 'qc.json', qc)
    from sections.edit.run import refresh_media_probe
    refresh_media_probe(folder)
    upload = {k: pro.get(k) for k in ('title', 'description', 'tags', 'format')}
    upload.update(file=str(video), ai_disclosure=True, ready=qc['pass'], subtitles=str(folder / 'subtitles.srt'))
    write_json(folder / 'upload.json', upload)
    from . import render as pro_render
    prov = pro_render.record_provenance(folder, pro, {'beats': [{'text': b['text']} for b in beats]})
    from . import publish_kit
    text, unknown = publish_kit.credits(sb, music_credit, None, pro.get('title', ''))
    (folder / 'CREDITS.md').write_text(text, encoding='utf-8')
    up = read_json(folder / 'upload.json') or {}
    up['credits'] = str(folder / 'CREDITS.md')
    write_json(folder / 'upload.json', up)
    return {'pass': qc['pass'], 'lufs': qc['integrated_lufs'], 'peak': qc['true_peak'], 'frames': frame_no,
            'first_change': tl['metrics']['first_change_seconds'], 'cards': tl['metrics']['text_card_share'],
            'cap_px': tl['captions']['cap_height_px'], 'provenance_problems': len(prov['problems']), 'fails': qc.get('fail_reasons')}


if __name__ == '__main__':
    print(json.dumps(render(sys.argv[1])))
