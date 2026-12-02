"""Video engine v2: page-reading camera + motion-comic FX, long or Short.

python comic_video.py STORYBOARD.json OUT.mp4

STORYBOARD = {
  "format": "long" | "short",               # 1920x1080 or 1080x1920
  "narration": "path.wav|mp3",
  "music": "optional_bed.mp3",              # YouTube Audio Library track (ducked under the voice)
  "captions": true,                         # burn word-timed captions (default on for Shorts)
  "beats": [                                # in story order; times are seconds on the narration
    {"image": "page.jpg", "start": 0.0, "end": 9.5,
     "mode": "read" | "hero",               # read = panel-by-panel camera; hero = parallax pop-out
     "impact": [2.1], "word": "BETRAYED.", "word_at": 1.0}
  ]
}
If a beat has no start/end, the narration length is split across beats by panel count.
"""
from dataclasses import dataclass
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
import page_reader as pr  # noqa: E402

from section_support import settings


def _media(key):
    return settings()[key]


def __getattr__(name):
    keys = {'FF': 'ffmpeg', 'FFPROBE': 'ffprobe', 'FONT': 'font'}
    if name in keys:
        return _media(keys[name])
    raise AttributeError(name)


FPS = 30
YELLOW = (255, 214, 10)
# Visual "looks": each video gets one (storyboard "look"), so a day's videos do not all share one template
# (YouTube "inauthentic content" rule, July 2025). All stay dark and cinematic - the channel identity.
LOOKS = {
    'case_file': {'grade': 'eq=contrast=1.15:saturation=0.7:brightness=-0.05,colorbalance=bs=0.07:bm=0.03:rh=0.03',
                  'sat': .85, 'tint': None, 'accent': (255, 214, 10), 'caption': '&H00FFFFFF'},
    'noir':      {'grade': 'eq=contrast=1.3:saturation=0.12:brightness=-0.07',
                  'sat': .12, 'tint': None, 'accent': (232, 58, 64), 'caption': '&H00FFFFFF'},
    'cold':      {'grade': 'eq=contrast=1.14:saturation=0.55:brightness=-0.06,colorbalance=rs=-0.22:gs=-0.04:bs=0.24:rm=-0.15:bm=0.18:rh=-0.08:bh=0.1',
                  'sat': .6, 'tint': (20, 90, 140, .22), 'accent': (40, 220, 255), 'caption': '&H00FFF5E6'},
    'archive':   {'grade': 'eq=contrast=1.08:saturation=0.45:brightness=-0.05,colorbalance=rs=0.2:gs=0.08:bs=-0.2:rm=0.14:gm=0.05:bm=-0.16:rh=0.08:bh=-0.1',
                  'sat': .35, 'tint': (150, 95, 40, .28), 'accent': (255, 168, 40), 'caption': '&H00D9F2FF'},
    'neon':      {'grade': 'eq=contrast=1.2:saturation=1.0:brightness=-0.07,colorbalance=rs=0.12:bs=0.2:gs=-0.12:rm=0.1:bm=0.14:gm=-0.1',
                  'sat': 1.0, 'tint': (150, 30, 140, .2), 'accent': (255, 64, 170), 'caption': '&H00FFFFFF'},
}
LOOK = dict(LOOKS['case_file'])


def duration(path):
    from sections.common import duration as probe_duration
    return probe_duration(path, _media('ffprobe'))


def plan_times(beats, total):
    if all('start' in b and 'end' in b for b in beats):
        return beats
    weights = []
    for b in beats:
        try:
            weights.append(max(1, len(pr.detect_panels(Image.open(b['image'])))))
        except Exception:
            weights.append(1)
    t, out = 0.0, []
    for b, w in zip(beats, weights):
        d = total * w / sum(weights)
        out.append({**b, 'start': t, 'end': t + d}); t += d
    return out


# ---------- hero (parallax) beat ----------
def cutout_ready():
    """The pop-out effect needs the local cut-out model (work/comic_pipeline/models/rembg). A fresh installation
    without it renders those shots as normal camera moves instead of failing the whole video (found 21 Nov)."""
    try:
        import cutout
        return cutout.MODEL.exists()
    except ImportError:
        return False


def hero_frames(img, n, W, H):
    import cutout
    fg, _, a = cutout.split(img)
    cov = float((a > .5).mean())
    base = pr.backdrop(img, W, H)                      # dimmed blur fill
    # Shorts: fill the tall frame (crop around the subject); long-form: fit with a little bleed.
    q = max(W / img.width, H / img.height) * 1.04   # hero art always fills the frame (cropped around the subject)
    art = img.resize((int(img.width * q), int(img.height * q)), Image.LANCZOS)
    use_fg = .06 < cov < .6
    if use_fg:
        fgr = fg.resize(art.size, Image.LANCZOS)
        glow = Image.new('RGBA', art.size, YELLOW + (0,))
        glow.putalpha(fgr.split()[3].filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(9)).point(lambda v: int(v * .5)))
    ease = lambda t: t * t * (3 - 2 * t)
    for i in range(n):
        t = ease(i / max(1, n - 1))
        frame = base.copy().convert('RGBA')
        # background art drifts and pushes slowly
        z1 = 1.0 + .05 * t
        a1 = art.resize((int(art.width * z1), int(art.height * z1)), Image.BILINEAR)
        cx = int(np.argwhere(a > .5)[:, 1].mean() * a1.width / a.shape[1]) if use_fg else a1.width // 2  # subject centre
        ox = min(0, max(W - a1.width, W // 2 - cx)) + int(-30 * t); oy = (H - a1.height) // 2
        frame.paste(a1.convert('RGBA'), (ox, oy))
        if use_fg:  # foreground figure pushes faster and drifts the other way (parallax)
            z2 = 1.0 + .13 * t
            f2 = fgr.resize((int(fgr.width * z2), int(fgr.height * z2)), Image.BILINEAR)
            g2 = glow.resize(f2.size, Image.BILINEAR)
            px = ox + (a1.width - f2.width) // 2 + int(55 * t); py = (H - f2.height) // 2 - int(10 * t)
            frame.paste(g2, (px, py), g2)   # rim glow behind the figure
            frame.paste(f2, (px, py), f2)
        yield frame.convert('RGB')


def still_frames(img, n, W, H, beat):
    """Cover-fill + eased push and drift (direction alternates per beat) + case-file grade."""
    q = max(W / img.width, H / img.height) * 1.12
    art = img.resize((int(img.width * q), int(img.height * q)), Image.LANCZOS)
    from PIL import ImageEnhance
    art = ImageEnhance.Color(ImageEnhance.Contrast(art).enhance(1.1)).enhance(LOOK['sat'])
    if LOOK.get('tint'):   # colour wash in the look's hue (multiply-style, keeps shadows dark)
        r, g, b, a = LOOK['tint']
        from PIL import ImageChops
        wash = ImageChops.multiply(art.convert('RGB'), Image.new('RGB', art.size, tuple(min(255, int(c * 1.8)) for c in (r, g, b))))
        art = Image.blend(art.convert('RGB'), wash, a * 2)
    d = 1 if beat.get('dir', 1) > 0 else -1
    ease = lambda t: t * t * (3 - 2 * t)
    for i in range(n):
        t = ease(i / max(1, n - 1))
        z = 1 + .08 * t
        cw, ch = W / z, H / z
        cx = art.width / 2 + d * (art.width - cw) * (t - .5) * .8
        cy = art.height / 2
        box = (cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2)
        f = art.crop(tuple(int(v) for v in box)).resize((W, H), Image.BILINEAR)
        if beat.get('label'):
            f = lower_third(f, beat['label'], i / FPS, W, H)
        yield f


# ---------- clip beat: real footage, cover-cropped, slow push-in, case-file grade, lower-third label ----------
_BARS = {}


def bars_crop(path):
    """Baked-in letterbox/pillarbox bars of a stock clip as an ffmpeg crop filter ('' if none).
    2026-11-19: two Shorts failed QC (13-19% black bars) because stock clips carry their own bars."""
    if path not in _BARS:
        r = subprocess.run([_media('ffmpeg'), '-hide_banner', '-ss', '1', '-i', str(path), '-t', '4', '-vf', 'cropdetect=limit=24:round=2:reset=0',
                            '-f', 'null', '-'], capture_output=True, text=True)
        m = re.findall(r'crop=(\d+):(\d+):(\d+):(\d+)', r.stderr)
        _BARS[path] = ''
        if m:
            w, h, x, y = map(int, m[-1])
            src = re.search(r'Video:.*?(\d{3,5})x(\d{3,5})', r.stderr)
            if src and w > 64 and h > 64:
                sw, sh = int(src.group(1)), int(src.group(2))
                if (sw - w) / sw > .03 or (sh - h) / sh > .03:
                    _BARS[path] = f'crop={w}:{h}:{x}:{y},'
    return _BARS[path]


def clip_frames(path, n, W, H, beat):
    secs = n / FPS + .2
    vf = (bars_crop(path) + f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},' + LOOK['grade'])
    p = subprocess.Popen([_media('ffmpeg'), '-v', 'error', '-stream_loop', '-1', '-ss', str(beat.get('ss', 0)), '-i', str(path), '-t', f'{secs:.2f}',
                          '-vf', vf, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = W * H * 3
    last = None
    push = beat.get('push', .07)
    for i in range(n):
        buf = p.stdout.read(size)
        if len(buf) == size:
            last = Image.frombuffer('RGB', (W, H), buf)
        if last is None:
            last = Image.new('RGB', (W, H))
        z = 1 + push * i / max(1, n - 1)
        f = last
        if z > 1.001:
            cw, ch = int(W / z), int(H / z)
            f = last.crop(((W - cw) // 2, (H - ch) // 2, (W - cw) // 2 + cw, (H - ch) // 2 + ch)).resize((W, H), Image.BILINEAR)
        if beat.get('label'):
            f = lower_third(f, beat['label'], i / FPS, W, H)
        yield f
    p.stdout.close(); p.kill()


def lower_third(frame, text, sec, W, H):
    """Case-file tag: red bar + typed text, slides in over 0.3 s."""
    k = min(1, sec / .3)
    size = int(min(W, H) * (.045 if H > W else .04))
    f = ImageFont.truetype(_media('font'), size)
    g = ImageDraw.Draw(frame)
    tw = g.textbbox((0, 0), text, font=f)[2]
    shown = text[: max(1, int(len(text) * min(1, sec / .6)))]
    x = int(W * .06 - (1 - k) * (tw + 80)); y = int(H * (.60 if H > W else .80))
    g.rectangle((x - 18, y - 12, x + tw + 22, y + size + 16), fill=(12, 12, 14))
    g.rectangle((x - 18, y - 12, x - 8, y + size + 16), fill=(214, 40, 40))
    g.text((x + 4, y), shown, font=f, fill=(240, 236, 228))
    return frame


# ---------- card beat: evidence card (typed text + stamp) ----------
_PAPER = {}


def card_frames(n, W, H, beat):
    palette = ((35, 38, 45), (54, 60, 75), (87, 79, 58))
    variant = beat.get('card_variant', 0)
    paper_key = (W, H, variant)
    if paper_key not in _PAPER:
        rng = np.random.default_rng(7)
        y, x = np.mgrid[0:H, 0:W].astype(np.float32)
        # Wide diagonal bands survive resizing and encoding as full-frame texture.
        bands = 13 * np.cos((x / W + y / H) * 4 * np.pi)
        light = (bands + rng.normal(0, 3, (H, W)))[..., None]
        base = np.array(palette[variant], np.float32) + light
        _PAPER[paper_key] = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))
    text, stamp = beat.get('text', ''), beat.get('stamp', '')
    size = int(min(W, H) * (.085 if H > W else .085))
    f = ImageFont.truetype(_media('font'), size); fs = ImageFont.truetype(_media('font'), int(size * .8))
    # wrap to ~80% width
    g0 = ImageDraw.Draw(_PAPER[paper_key].copy())
    words, lines, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if g0.textbbox((0, 0), t, font=f)[2] > W * .8 and cur:
            lines.append(cur); cur = w
        else:
            cur = t
    lines.append(cur)
    total_chars = sum(len(l) for l in lines)
    bg = _PAPER[paper_key]
    if beat.get('bg'):   # blurred, darkened still behind the text: textured, on-topic, not a flat slide
        try:
            src = Image.open(beat['bg']).convert('RGB')
            q = max(W / src.width, H / src.height)
            src = src.resize((int(src.width * q) + 1, int(src.height * q) + 1)).crop((0, 0, W, H)).filter(ImageFilter.GaussianBlur(14))
            bg = Image.blend(src, Image.new('RGB', (W, H), (10, 8, 8)), .55)
        except Exception:
            pass
    for i in range(n):
        sec = i / FPS
        frame = bg.copy(); g = ImageDraw.Draw(frame)
        z = 1 + .04 * i / max(1, n - 1)
        show = int(total_chars * min(1, sec / max(.5, n / FPS * .45)))
        y = H / 2 - len(lines) * size * .62
        for l in lines:
            part = l[:max(0, show)]; show -= len(l)
            bw = g.textbbox((0, 0), l, font=f)[2]
            g.text(((W - bw) / 2, y), part, font=f, fill=(238, 232, 220))
            y += size * 1.25
        if stamp and sec > n / FPS * .5:
            d = sec - n / FPS * .5
            s = 1 + max(0, .18 - d) * 4
            col = {'CONFIRMED': (60, 190, 90), 'THEORY': (240, 180, 30), 'DEBUNKED': (214, 40, 40),
                   'BESTÄTIGT': (60, 190, 90), 'THEORIE': (240, 180, 30), 'WIDERLEGT': (214, 40, 40)}.get(stamp, (214, 40, 40))
            st = Image.new('RGBA', (W, H), (0, 0, 0, 0)); gs = ImageDraw.Draw(st)
            ft = ImageFont.truetype(_media('font'), int(size * .9 * s))
            bb = gs.textbbox((0, 0), stamp, font=ft)
            cx, cy = W / 2, y + size * .9
            gs.rectangle((cx - (bb[2]) / 2 - 24, cy - 14, cx + (bb[2]) / 2 + 24, cy + bb[3] + 14), outline=col + (230,), width=8)
            gs.text((cx - bb[2] / 2, cy), stamp, font=ft, fill=col + (235,))
            st = st.rotate(-8, center=(cx, cy + bb[3] / 2), resample=Image.BICUBIC)
            frame = Image.alpha_composite(frame.convert('RGBA'), st).convert('RGB')
        if z > 1.001:
            cw, ch = int(W / z), int(H / z)
            frame = frame.crop(((W - cw) // 2, (H - ch) // 2, (W - cw) // 2 + cw, (H - ch) // 2 + ch)).resize((W, H), Image.BILINEAR)
        yield frame


# ---------- overlays ----------
def overlay(frame, beat, sec, W, H):
    for at in beat.get('impact', []):
        d = sec - at
        if 0 <= d < .35:
            k = 1 - d / .35
            frame = ImageChops.offset(frame, int(math.sin(d * 90) * 22 * k), int(math.cos(d * 70) * 14 * k))
            if d < .07:
                frame = Image.blend(frame, Image.new('RGB', (W, H), (255, 255, 255)), .5)
            lines = Image.new('L', (W, H), 0); g = ImageDraw.Draw(lines)
            rng = np.random.default_rng(int(at * 100))
            for _ in range(70):
                ang = rng.uniform(0, math.tau); r0 = rng.uniform(.3, .5) * max(W, H)
                g.line((W / 2 + math.cos(ang) * r0, H / 2 + math.sin(ang) * r0, W / 2 + math.cos(ang) * 2 * max(W, H),
                        H / 2 + math.sin(ang) * 2 * max(W, H)), fill=int(170 * k), width=3)
            frame = Image.composite(Image.new('RGB', (W, H), (255, 255, 255)), frame, lines)
    if beat.get('word'):
        d = sec - beat.get('word_at', .4)
        life = beat.get('word_for', 1.6)
        if 0 <= d < life:
            s = 1 + max(0, .25 - d) * 3                       # slam: 1.75x -> 1x in 0.25 s
            alpha = min(1, d / .06) * min(1, (life - d) / .25)
            txt = Image.new('RGBA', (W, H), (0, 0, 0, 0)); g = ImageDraw.Draw(txt)
            size = int(min(W, H) * .16)
            while size > 40:                                   # auto-fit: settled word uses <= 88% of the width
                if g.textbbox((0, 0), beat['word'], font=ImageFont.truetype(_media('font'), size), stroke_width=12)[2] <= W * .88:
                    break
                size -= 6
            # the slam starts at up to 1.75x: never wider than the frame (a long German word ran off both edges, 26 Nov)
            settled = g.textbbox((0, 0), beat['word'], font=ImageFont.truetype(_media('font'), size), stroke_width=12)[2]
            s = min(s, W * .96 / max(1, settled))
            f = ImageFont.truetype(_media('font'), int(size * s))
            bb = g.textbbox((0, 0), beat['word'], font=f, stroke_width=12)
            pos = ((W - (bb[2] - bb[0])) / 2, H * (.36 if H > W else .42) - (bb[3] - bb[1]) / 2)  # above the caption band
            g.text((pos[0] + 10, pos[1] + 12), beat['word'], font=f, fill=(0, 0, 0, int(170 * alpha)))
            g.text(pos, beat['word'], font=f, fill=LOOK['accent'] + (int(255 * alpha),), stroke_width=12, stroke_fill=(0, 0, 0, int(255 * alpha)))
            frame = Image.alpha_composite(frame.convert('RGBA'), txt).convert('RGB')
    if beat.get('tag'):          # "illustrative footage" label on generic shots of factual videos (provenance.py)
        frame = frame.convert('RGB')
        g = ImageDraw.Draw(frame)
        f = ImageFont.truetype(_media('font'), max(14, int(min(W, H) * .032)))
        bb = g.textbbox((0, 0), beat['tag'], font=f)
        x, y = int(W * .05), int(H * (.22 if H > W else .08))
        g.rounded_rectangle([x - 12, y - 8, x + bb[2] + 12, y + bb[3] + 10], radius=10, fill=(0, 0, 0))
        g.text((x, y), beat['tag'], font=f, fill=(255, 255, 255))
    return frame


HOOK_SECS = 2.6


def hook_card(frame, text, t, W, H):
    """Big hook text for the first ~2.5 s of a Short. TikTok analytics (20 Nov): most viewers left at 0:02 and watched
    12% on average - the opening must say at once why to stay. Pops in, holds, fades; sits below the app's top bar."""
    if t >= HOOK_SECS or not text:
        return frame
    alpha = min(1, t / .12) * min(1, (HOOK_SECS - t) / .3)
    s = 1 + max(0, .15 - t) * 1.6                          # small pop: 1.24x -> 1x in 0.15 s
    layer = Image.new('RGBA', (W, H), (0, 0, 0, 0)); g = ImageDraw.Draw(layer)
    size, words = int(W * .105), text.split()
    while True:                                            # wrap into <= 2 lines that fit 86% of the width
        f = ImageFont.truetype(_media('font'), size)
        lines, cur = [], ''
        for w in words:
            test = (cur + ' ' + w).strip()
            if g.textbbox((0, 0), test, font=f, stroke_width=8)[2] <= W * .86 or not cur:
                cur = test
            else:
                lines.append(cur); cur = w
        lines.append(cur)
        if len(lines) <= 2 or size < 44:
            break
        size -= 6
    f = ImageFont.truetype(_media('font'), int(size * s))
    boxes = [g.textbbox((0, 0), l, font=f, stroke_width=8) for l in lines]
    lh = max(b[3] - b[1] for b in boxes) + int(size * .12)
    total = lh * len(lines)
    y0 = int(H * .17 - total / 2)
    pad = int(size * .35)
    wmax = max(b[2] - b[0] for b in boxes)
    g.rounded_rectangle(((W - wmax) / 2 - pad, y0 - pad * .7, (W + wmax) / 2 + pad, y0 + total + pad * .5),
                        radius=int(size * .3), fill=(0, 0, 0, int(150 * alpha)))
    for i, (l, b) in enumerate(zip(lines, boxes)):
        x = (W - (b[2] - b[0])) / 2
        col = (255, 255, 255) if i == 0 else LOOK['accent']   # second line in the video's accent colour
        g.text((x, y0 + i * lh), l, font=f, fill=col + (int(255 * alpha),), stroke_width=8, stroke_fill=(0, 0, 0, int(255 * alpha)))
    return Image.alpha_composite(frame.convert('RGBA'), layer).convert('RGB')


def whip(a, b, k, W):
    blur = int(55 * math.sin(k * math.pi)) + 1
    src = a if k < .5 else b
    moved = ImageChops.offset(src, int((k - .5) * W * .3), 0)
    return moved.filter(ImageFilter.BoxBlur(blur)) if blur > 1 else moved


def finish(frame, W, H, vig):
    grain = Image.effect_noise((W // 2, H // 2), 16).resize((W, H)).convert('RGB')
    frame = ImageChops.overlay(frame, Image.blend(Image.new('RGB', (W, H), (128, 128, 128)), grain, .3))
    return ImageChops.multiply(frame, vig)


# ---------- audio ----------
def build_audio(sb, beats, total, tmp):
    from studio.pro.audio import build_audio as mix_audio
    return mix_audio(sb, beats, total, tmp, _media('ffmpeg'), profile='classic')


_WORDS = {}


def spoken_words(narration, lang='en'):
    """Word timings of the narration (cached per file). lang != 'en' uses the multilingual Whisper model."""
    if narration not in _WORDS:
        from faster_whisper import WhisperModel
        path = settings()['whisper_model'] if lang == 'en' else settings()['whisper_model_multi']
        m = WhisperModel(path, device='cpu', compute_type='int8', cpu_threads=4, local_files_only=True)
        segs, _ = m.transcribe(narration, language=lang, word_timestamps=True, vad_filter=True)
        _WORDS[narration] = [{'text': w.word, 'start': w.start, 'end': w.end} for s in segs for w in (s.words or [])]
    return _WORDS[narration]


def with_script_spelling(words, script):
    """Keep the audio timing but show the script's spelling (e.g. Ra's al Ghul, not the phonetic respelling)."""
    import difflib
    import re as _re
    if not script:
        return words
    norm = lambda s: _re.sub(r'[^a-z0-9]', '', s.lower())
    toks = _re.sub(r'\*', '', script).split()
    a, b = [norm(w['text']) for w in words], [norm(t) for t in toks]
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == 'equal' or (op == 'replace' and i2 > i1):
            span = words[i1:i2] if i2 > i1 else []
            if op == 'equal':
                out += [{**w, 'text': ' ' + toks[j1 + k]} for k, w in enumerate(span)]
            elif span:  # different word count: spread script words across the audio span
                s0, s1 = span[0]['start'], span[-1]['end']
                n = j2 - j1
                out += [{'text': ' ' + toks[j1 + k], 'start': s0 + (s1 - s0) * k / n, 'end': s0 + (s1 - s0) * (k + 1) / n} for k in range(n)]
        elif op == 'delete':
            out += words[i1:i2]
    return out


def caption_file(sb, total, tmp, W, H):
    import captions
    words = with_script_spelling(spoken_words(sb['narration'], sb.get('lang', 'en')), sb.get('script'))
    ev = captions.chunk(words, max_chars=16 if H > W else 22)
    path = Path(tmp) / 'caps.ass'
    path.write_text(captions.to_ass(ev, W, H, size=112 if H > W else 72, safe_bottom=.70 if H > W else .88,
                                    primary=LOOK['caption']), encoding='utf-8-sig')
    return str(path)


@dataclass(frozen=True)
class Renderer:
    """The edit policy passed to a single make_video run."""
    storyboard: object = None
    still: object = still_frames
    card: object = card_frames
    audio: object = build_audio
    caption: object = caption_file
    transition: object = whip
    hook: object = hook_card


def render(sb_path, out, *, renderer=None):
    renderer = renderer or Renderer()
    sb = json.loads(Path(sb_path).read_text(encoding='utf-8-sig'))
    LOOK.clear(); LOOK.update(LOOKS.get(sb.get('look'), LOOKS['case_file']))
    W, H = (1080, 1920) if sb.get('format') == 'short' else (1920, 1080)
    total = duration(sb['narration'])
    beats = plan_times(sb['beats'], total)
    beats[-1]['end'] = total
    vig = Image.radial_gradient('L').resize((W, H)).point(lambda v: int(255 - v * .5)).convert('RGB')
    tmp = tempfile.mkdtemp(prefix='cv_')
    silent = str(Path(tmp) / 'silent.mp4')
    enc = subprocess.Popen([_media('ffmpeg'), '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p', '-y', silent], stdin=subprocess.PIPE)
    TR, prev = 8, None
    written = 0
    for bi, b in enumerate(beats):
        n = int(round(b['end'] * FPS)) - written
        if b.get('mode') in ('clip', 'card'):
            img = None
        else:
            img = Image.open(b['image']).convert('RGB')
            if min(img.size) < 1000:  # small web images: upscale so they stay crisp at 1080p
                k = 1000 / min(img.size)
                img = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS).filter(ImageFilter.UnsharpMask(2, 80, 2))
        if b.get('mode') == 'clip':
            frames = clip_frames(b['clip'], n, W, H, b)
        elif b.get('mode') == 'card':
            frames = renderer.card(n, W, H, b)
        elif b.get('mode') == 'still':     # photo / movie still: slow Ken Burns push across the frame
            frames = hero_frames(img, n, W, H) if b.get('pop') and cutout_ready() else renderer.still(img, n, W, H, b)
        elif b.get('mode') == 'hero':
            frames = hero_frames(img, n, W, H) if cutout_ready() else renderer.still(img, n, W, H, b)
        else:
            back = pr.backdrop(img, W, H)
            path = pr.camera_path(img, b.get('panels') or pr.detect_panels(img), n / FPS, FPS, W / H)
            path += [path[-1]] * (n - len(path))
            frames = (pr.frame_at(img, back, box, W, H) for box in path)
        for i, f in enumerate(frames):
            f = overlay(f, b, i / FPS, W, H)
            t_abs = (written + i) / FPS
            for s in sb.get('slams', []):   # words slam in exactly when they are spoken
                if s['at'] <= t_abs < s['at'] + s.get('for', 1.5):
                    f = overlay(f, {'word': s['text'], 'word_at': s['at'], 'word_for': s.get('for', 1.5)}, t_abs, W, H)
            if sb.get('hook') and t_abs < HOOK_SECS:
                f = renderer.hook(f, sb['hook'], t_abs, W, H)
            if prev is not None and i < TR // 2:
                f = renderer.transition(prev, f, .5 + i / TR, W)
            if bi + 1 < len(beats) and i >= n - TR // 2:
                f = renderer.transition(f, f, (i - (n - TR // 2)) / TR, W)
            enc.stdin.write(finish(f, W, H, vig).tobytes())
            last = f
        written += n
        prev = last
    enc.stdin.close(); enc.wait()
    audio = renderer.audio(sb, beats, total, tmp)
    vf = []
    if sb.get('captions', sb.get('format') == 'short'):
        ass = renderer.caption(sb, total, tmp, W, H).replace('\\', '/').replace(':', r'\:')
        fontsdir = str(Path(_media('font')).parent).replace('\\', '/').replace(':', r'\:')
        vf = ['-vf', f"ass=filename='{ass}':fontsdir='{fontsdir}'"]
    cmd = [_media('ffmpeg'), '-v', 'error', '-i', silent, '-i', audio, '-map', '0:v', '-map', '1:a'] + vf + \
          (['-c:v', 'libx264', '-preset', 'medium', '-crf', '20'] if vf else ['-c:v', 'copy']) + \
          ['-c:a', 'aac', '-b:a', '192k', '-shortest', '-map_metadata', '-1', '-movflags', '+faststart', '-y', out]
    subprocess.run(cmd, check=True)
    print('wrote', out, round(total, 1), 's')


if __name__ == '__main__':
    render(sys.argv[1], sys.argv[2])
