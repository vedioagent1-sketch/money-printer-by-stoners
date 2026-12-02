"""Creative style treatments for the documentary_v2 renderer (Phase 8.10).

The video's frozen creative settings (creative_profile.json -> payload.creative, see sections.setup.presets) decide
how each shot is *presented*; they never change *what* is shown: the licensed asset, its credit, its honest context
label, the verified claims and the measured captions all stay exactly as render_v2 decides. Styles (ported from the
owner-reviewed prototypes in outputs/presets/styles/styles.py, generalised so no script is hard-coded):

- cinematic:     moving footage as a tall band over its own blurred motion, full-bleed stills with a push-in,
                 a flash and a short shake on the first frames of a story turn, grain and vignette, display captions
                 with the spoken word highlighted, titles that slam in.
- investigative: a dark desk; stills as evidence prints (paper border, slight tilt and drift, exhibit letter),
                 footage on a monitor with scan lines, typewriter titles, mono captions on a plate.
- explainer:     rounded cards on a flat background, titles that pop (kept as a registered preset).

A hybrid picks the style per shot (presets.pick_style: weight x how well the style suits this moment of the story).
"""
from __future__ import annotations

import math
import random
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from sections.setup import presets

PAPER, INK, RED = (236, 230, 214), (30, 30, 30), (214, 40, 40)


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def out_back(x: float) -> float:
    x = min(1.0, max(0.0, x))
    c = 1.70158
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2


@lru_cache(maxsize=16)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    """display = Anton (shipped with the factory); mono = the system's bold monospace (fc-match)."""
    from studio import legacy
    if kind == 'display':
        return ImageFont.truetype(str(legacy.PROJECT / 'work' / 'comic_pipeline' / 'fonts' / 'Anton-Regular.ttf'), size)
    try:
        path = subprocess.run(['fc-match', '-f', '%{file}', 'monospace:bold'], capture_output=True, text=True,
                              timeout=10).stdout.strip()
        return ImageFont.truetype(path, size)
    except (OSError, subprocess.SubprocessError):
        return ImageFont.load_default(size)


SMALL_SUBJECT = 0.30      # the critic's subject box narrower than this share of the photo = print a detail


def detail_of(art: Image.Image, shot: dict) -> Image.Image:
    """28 Nov Comics Code review: the Code seal was a tiny mark in a whole-display photo. When the picture critic's
    box around the needed subject (shot subject_box, 0..1) is small, the evidence print shows the region around it:
    about three times its size, never cropping into the subject itself. The whole photo is kept otherwise."""
    from sections.pictures import assets_v2
    box = assets_v2.subject_box({'subject_box': shot.get('subject_box')})
    if not box:                    # only the critic's box of the needed subject - never the face-protection roi
        return art
    x0, y0, x1, y1 = box[0] * art.width, box[1] * art.height, box[2] * art.width, box[3] * art.height
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0 or w >= art.width * SMALL_SUBJECT:
        return art
    tw = min(art.width, max(w * 3, art.width * .35))
    th = min(art.height, max(h * 3, tw * .75))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left = min(max(0.0, cx - tw / 2), art.width - tw)
    top = min(max(0.0, cy - th / 2), art.height - th)
    return art.crop((int(left), int(top), int(left + tw), int(top + th)))


class Look:
    """Per-video style state: which style each shot uses, textures, the exhibit counter."""

    def __init__(self, creative: dict, beats: list[dict], W: int, H: int, seed: int = 7):
        self.c = creative
        self.weights = {k: float(v) for k, v in creative['weights'].items()}
        self.beat_purpose = {str(b['id']): b.get('purpose') for b in beats}
        self.W, self.H = W, H
        rng = np.random.default_rng(seed)
        self.grains = [Image.fromarray(rng.normal(128, 22, (H // 3, W // 3)).clip(0, 255).astype(np.uint8))
                       .resize((W, H)).convert('RGB') for _ in range(6)]
        yy, xx = np.mgrid[0:H, 0:W]
        r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
        self.vig = Image.fromarray((np.clip((r - .55) / .75, 0, 1) * 255).astype(np.uint8))
        self.exhibits: dict[str, str] = {}
        self.choice: dict[str, str] = {}
        # Phase 8.10c (27 Nov reviews): the hook title, the exhibit stamp and the evidence label collided on the opening
        # shot(s). The renderer sets hook_until for every shot that starts while the hook title is on screen.
        self.hook_until: dict[str, int] = {}      # shot_id -> frames of that shot during which the hook is on screen

    def plan_styles(self, shots: list[dict]) -> None:
        """Allocate complete shots against the target frame budgets."""
        total = sum(shot['end_frame'] - shot['start_frame'] for shot in shots)
        used = dict.fromkeys(self.weights, 0)
        ordered = sorted(shots, key=lambda shot: shot['start_frame'] - shot['end_frame'])
        for shot in ordered:
            frames = shot['end_frame'] - shot['start_frame']
            beat = str(self.beat_purpose.get(str(shot.get('beat_id'))))
            purpose = str(shot.get('purpose'))

            def score(style_id: str) -> float:
                remaining = total * self.weights[style_id] - used[style_id]
                affinity = self.c['styles'][style_id]['affinity']
                suitability = (affinity['beat'].get(beat, .5) + affinity['shot'].get(purpose, .5)) / 2
                return remaining + frames * .25 * suitability

            choice = max(self.weights, key=score)
            self.choice[str(shot['shot_id'])] = choice
            used[choice] += frames

    def backdrop(self, art: Image.Image, tint: tuple[int, int, int]) -> Image.Image:
        """Extend the evidence shot behind its uncropped foreground presentation."""
        fill = ImageOps.fit(art, (self.W, self.H), Image.Resampling.BILINEAR)
        blur = fill.filter(ImageFilter.GaussianBlur(max(4, self.W // 28)))
        return Image.blend(blur, Image.new('RGB', blur.size, tint), .30)

    def style_of(self, shot: dict) -> str:
        sid = str(shot['shot_id'])
        if sid not in self.choice:
            self.choice[sid] = presets.pick_style(self.weights, self.beat_purpose.get(str(shot.get('beat_id'))),
                                                  shot.get('purpose'))
        return self.choice[sid]

    def render_cfg(self, shot: dict) -> dict:
        return self.c['styles'][self.style_of(shot)]['render']

    def exhibit(self, shot: dict) -> str:
        key = str(shot.get('asset_sha256') or shot['shot_id'])
        if key not in self.exhibits:
            self.exhibits[key] = 'EXHIBIT ' + chr(ord('A') + len(self.exhibits) % 26)
        return self.exhibits[key]

    # ------------------------------------------------------------ finishing
    def finish(self, img: Image.Image, shot: dict, k: int) -> Image.Image:
        cfg = self.render_cfg(shot)
        g, v = float(cfg.get('grain', 0)), float(cfg.get('vignette', 0))
        if g > 0:
            img = Image.blend(img, self.grains[k % len(self.grains)], g)
        if v > 0:
            img.paste(Image.new('RGB', (self.W, self.H)), (0, 0), self.vig.point(lambda p: int(p * v)))
        return img

    # ------------------------------------------------------------ stills
    def still_frames(self, shot: dict, art: Image.Image, n: int, fps: int, impact: bool):
        cfg = self.render_cfg(shot)
        W, H = self.W, self.H
        if cfg['still'] == 'evidence':
            label = (shot.get('credit') or '').upper()[:60]
            exhibit = self.exhibit(shot)
            angle = random.Random(str(shot['shot_id'])).choice((-2.5, -1.5, 1.5, 2.0))
            background = self.backdrop(art, (97, 83, 65))
            art = detail_of(art, shot)               # a small subject is printed as a detail of the same photo
            box_w = int(W * .91)
            box_h = int(min(H * .46, box_w * art.height / max(1, art.width)))
            photo = ImageOps.fit(art, (box_w, box_h), Image.Resampling.LANCZOS)
            card = Image.new('RGB', (box_w + 40, box_h + 110), PAPER)
            card.paste(photo, (20, 20))
            cd, lf = ImageDraw.Draw(card), font('mono', max(18, W // 36))
            from . import graphics
            cd.text((24, box_h + 36), graphics.fit_text(cd, label, lf, box_w - 8), font=lf, fill=INK)   # inside the print
            card = card.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(0, 0, 0))
            mask = card.convert('L').point(lambda p: 255 if p > 3 else 0)
            for i in range(n):
                t = i / fps
                f = background.copy()
                drift = int(8 * math.sin(t * .6))
                x0, y0 = (W - card.width) // 2, int(H * .40 - card.height / 2) + drift
                f.paste(card, (x0, y0), mask)
                d = ImageDraw.Draw(f)
                if i >= self.hook_until.get(str(shot.get('shot_id')), 0):       # the stamp waits for the hook title
                    d.text((x0 + 10, y0 - int(W * .09)), exhibit, font=font('mono', int(W * .075)), fill=RED)
                yield f
            return
        if cfg['still'] == 'card':
            bg = self.backdrop(art, (83, 101, 121))
            box_w = int(W * .96)
            box_h = int(min(H * .5, box_w * art.height / max(1, art.width)))
            for i in range(n):
                z = 1 + float(cfg.get('push', .04)) * ease(i / max(1, n - 1))
                ph = ImageOps.fit(art, (box_w, box_h), Image.Resampling.BILINEAR).resize((int(box_w * z), int(box_h * z)))
                ph = ph.crop(((ph.width - box_w) // 2, (ph.height - box_h) // 2, (ph.width + box_w) // 2, (ph.height + box_h) // 2))
                f = bg.copy()
                m = Image.new('L', (box_w, box_h), 0)
                ImageDraw.Draw(m).rounded_rectangle((0, 0, box_w, box_h), radius=36, fill=255)
                f.paste(ph, ((W - box_w) // 2, int(H * .40 - box_h / 2)), m)
                yield f
            return
        # cinematic: full-bleed push-in (wide pictures over their own blur, never stretched), flash + shake on a turn
        push = float(cfg.get('push', .1))
        bg = ImageOps.fit(art, (W, H), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(30))
        bg = Image.blend(bg, Image.new('RGB', (W, H), (6, 8, 12)), .45)
        wide = art.width / max(1, art.height) > W / H * 1.6
        rng = random.Random(str(shot['shot_id']))
        for i in range(n):
            t = i / fps
            z = 1.04 + push * ease(i / max(1, n - 1))
            if wide:
                k = W / art.width * z
                fg = art.resize((int(art.width * k), int(art.height * k)), Image.Resampling.BILINEAR)
                f = bg.copy()
                f.paste(fg, ((W - fg.width) // 2, int(H * .40 - fg.height / 2)))
            else:
                f = ImageOps.fit(art, (int(W * z), int(H * z)), Image.Resampling.BILINEAR, centering=(.5, .45))
                f = f.crop(((f.width - W) // 2, (f.height - H) // 2, (f.width + W) // 2, (f.height + H) // 2))
            if impact and t < .45:
                dx, dy = rng.randint(-14, 14), rng.randint(-14, 14)
                shaken = Image.new('RGB', (W, H))
                shaken.paste(f, (dx, dy))
                f = shaken
            if impact and t < .18:
                f = Image.blend(f, Image.new('RGB', (W, H), (255, 255, 255)), 1 - t / .18)
            yield f

    # ------------------------------------------------------------ footage
    def clip_frame(self, shot: dict, frame: Image.Image, t: float) -> Image.Image:
        """frame: the decoded source frame at its own aspect ratio (never stretched)."""
        cfg = self.render_cfg(shot)
        W, H = self.W, self.H
        if cfg['film'] == 'monitor':
            f = self.backdrop(frame, (97, 83, 65))
            mw = int(W * .95)
            mh = max(1, int(mw * frame.height / frame.width))
            img = ImageOps.fit(frame, (mw, mh), Image.Resampling.BILINEAR)
            arr = np.array(img)
            arr[::3] = (arr[::3] * .6).astype(np.uint8)          # scan lines
            x0, y0 = (W - mw) // 2, int(H * .40 - mh / 2)
            f.paste(Image.fromarray(arr), (x0, y0))
            ImageDraw.Draw(f).rectangle((x0 - 8, y0 - 8, x0 + mw + 8, y0 + mh + 8), outline=(80, 80, 80), width=8)
            return f
        if cfg['film'] == 'card':
            f = self.backdrop(frame, (83, 101, 121))
            cw, ch = int(W * .9), int(W * .9 * frame.height / max(1, frame.width))
            m = Image.new('L', (cw, ch), 0)
            ImageDraw.Draw(m).rounded_rectangle((0, 0, cw, ch), radius=36, fill=255)
            f.paste(frame.resize((cw, ch), Image.Resampling.BILINEAR), ((W - cw) // 2, int(H * .40 - ch / 2)), m)
            return f
        # cinematic band: at most ~2.1x enlargement for standard-definition film, over its own blurred motion
        bg = ImageOps.fit(frame, (W, H), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(30))
        f = Image.blend(bg, Image.new('RGB', (W, H), (6, 8, 12)), .45)
        bh = int(min(H * .52, frame.height * 2.1, W * 1.25))
        z = 1.02 + .03 * min(1.0, t / 4)
        band = ImageOps.fit(frame, (W, bh), Image.Resampling.BILINEAR)
        band = band.resize((int(W * z), int(bh * z))).crop((int(W * (z - 1) / 2), int(bh * (z - 1) / 2),
                                                           int(W * (z - 1) / 2) + W, int(bh * (z - 1) / 2) + bh))
        f.paste(band, (0, int(H * .40 - bh / 2)))
        return f

    # ------------------------------------------------------------ text
    def title_bottom(self, d: ImageDraw.ImageDraw, text: str, shot: dict) -> float:
        """Where the fully shown hook title ends (pixels): labels of the opening shot go below it."""
        W, H = self.W, self.H
        if self.render_cfg(shot)['title'] == 'typewriter':
            f = font('mono', int(W * .07))
            return H * .12 + len(_wrap(d, text, f, W * .86)[:3]) * f.size * 1.15
        size = int(W * .085)
        return H * .12 + len(_wrap(d, text, font('display', size), W * .84)[:2]) * size * 1.08

    def title(self, d: ImageDraw.ImageDraw, text: str, t: float, shot: dict, fill=(255, 214, 90)):
        """The hook / title treatment of the shot's style. Returns nothing; draws on the overlay."""
        W, H = self.W, self.H
        kind = self.render_cfg(shot)['title']
        if kind == 'typewriter':
            n = int(max(0.0, t) * 32)
            shown = text[:n] + ('█' if n < len(text) and int(t * 4) % 2 else '')
            f = font('mono', int(W * .07))
            y = H * .12
            for line in _wrap(d, shown, f, W * .86)[:3]:
                d.text((W * .07, y), line, font=f, fill=(240, 240, 240, 255))
                y += f.size * 1.15
            return
        s = out_back((t - .05) / .35) if kind == 'slam' else ease(t / .25)
        if s <= 0:
            return
        size = int(W * .085 * ((1.25 - .25 * s) if kind == 'slam' else (0.8 + .2 * s)))
        f = font('display', size)
        y = H * .12 - (40 * (1 - s) if kind == 'slam' else 0)
        a = int(255 * min(1.0, s))
        for line in _wrap(d, text, f, W * .84)[:2]:
            bb = d.textbbox((0, 0), line, font=f)
            d.text(((W - (bb[2] - bb[0])) / 2 - bb[0], y), line, font=f, fill=(*fill, a), stroke_width=6,
                   stroke_fill=(0, 0, 0, a))
            y += size * 1.08

    def caption_typeface(self, size: int) -> ImageFont.FreeTypeFont:
        kind = self.c['blend']['caption']['font']
        return font('display' if kind == 'display' else 'mono', size)

    def caption_width(self, d: ImageDraw.ImageDraw, line: str, size: int) -> float:
        typeface = self.caption_typeface(size)
        pieces = line.split(' ')
        if not any(pieces):
            return 0
        return sum(d.textlength(word + ' ', font=typeface) for word in pieces[:-1]) + d.textlength(pieces[-1], font=typeface)

    def caption(self, d: ImageDraw.ImageDraw, lines: list[str], size: int, safe_bottom: float, t: float,
                words: list[dict]):
        """One caption look for the whole video (the lead style's). Size comes from the measured profile rule."""
        cap = self.c['blend']['caption']
        W, H = self.W, self.H
        f = self.caption_typeface(size)
        lh = size * 1.12
        y = H * safe_bottom - lh * len(lines) - H * .02
        hl = tuple(cap.get('highlight') or (255, 214, 64))
        spoken = {w['text'].strip('.,!?;:"“”').upper() for w in words if w['start'] <= t < w['end'] + .15}
        for line in lines:
            width = self.caption_width(d, line, size)
            x = (W - width) / 2
            if cap.get('plate'):
                d.rectangle((x - 18, y - 8, x + width + 18, y + lh), fill=(0, 0, 0, 205))
            for word in line.split(' '):
                key = word.strip('.,!?;:"“”')
                fill = hl if key in spoken and not cap.get('plate') else (255, 255, 255)
                d.text((x, y), word, font=f, fill=(*fill, 255), stroke_width=0 if cap.get('plate') else max(3, size // 14),
                       stroke_fill=(0, 0, 0, 255))
                x += d.textlength(word + ' ', font=f)
            y += lh


def _wrap(d, text: str, f, max_w: float) -> list[str]:
    out, cur = [], ''
    for w in text.split():
        trial = (cur + ' ' + w).strip()
        if cur and d.textlength(trial, font=f) > max_w:
            out.append(cur)
            cur = w
        else:
            cur = trial
    return out + ([cur] if cur else [])


def is_impact(look: Look, shot: dict) -> bool:
    """Cinematic impact (flash + shake) only on a story turn, never on a calm evidence hold."""
    return (look.render_cfg(shot).get('impact') is True
            and look.beat_purpose.get(str(shot.get('beat_id'))) in ('complication', 'turn')
            and shot.get('purpose') in ('consequence', 'establish', 'payoff', 'evidence'))
