"""Item 9b - original motion-graphics cards drawn here (Pillow), free and ours: more original value per video and
less reliance on film stills.

  year     {"type": "year", "value": 1923, "label": "Frye v. United States"}       rolling year counter
  counter  {"type": "counter", "value": 5000000000, "label": "people erased", "suffix": ""}   number counting up
  timeline {"type": "timeline", "events": [[2010, "Iron Man 2"], [2011, "Thor"]]} dots and labels appear in turn
  map      {"type": "map", "place": "New Mexico", "lat": 34.5, "lon": -106.0}     world -> zoom to a pin (Natural Earth)

frames(graphic, n, W, H, look) yields n PIL frames. Colours follow the video's look (accent colour, dark paper).
"""
import json
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import legacy

MAP = legacy.PROJECT / 'work' / 'mapdata' / 'ne_50m_admin_0_countries.geojson'
_POLY = {}
ease = lambda t: 1 - (1 - min(1, max(0, t))) ** 3


def _font(size):
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    try:
        return ImageFont.truetype(cv.FONT, size)
    except OSError:
        return ImageFont.load_default()


def _paper(W, H, accent, full_frame=False):
    """Dark textured background with a faint accent glow (same family as the evidence cards)."""
    rng = np.random.default_rng(7)
    base = np.zeros((H, W, 3), np.float32) + np.array([14, 15, 19], np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    glow = np.exp(-(((xx - W * .5) / (W * .7)) ** 2 + ((yy - H * .4) / (H * .5)) ** 2))[..., None]
    base += glow * np.array(accent, np.float32) * .16
    if full_frame:
        base += (16 + 13 * np.cos((xx / W + yy / H) * 4 * np.pi))[..., None]
    base += rng.normal(0, 5, (H, W, 1))
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def _center(d, text, font, y, W, fill, stroke=0):
    bb = d.textbbox((0, 0), text, font=font, stroke_width=stroke)
    d.text(((W - (bb[2] - bb[0])) / 2 - bb[0], y), text, font=font, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0))


def _fit(d, text, W, size, maxw=.86):
    while size > 30 and d.textbbox((0, 0), text, font=_font(size))[2] > W * maxw:
        size -= 4
    return _font(size)


def _fmt(v):
    if v >= 1e9:
        return f'{v / 1e9:.1f}'.rstrip('0').rstrip('.') + ' BILLION'
    if v >= 1e6:
        return f'{v / 1e6:.1f}'.rstrip('0').rstrip('.') + ' MILLION'
    return f'{int(v):,}'


def number_frames(g, n, W, H, accent):
    fixed = g.get('fixed_value', False)
    bg = _paper(W, H, accent, full_frame=fixed)
    year = g['type'] == 'year'
    target = float(g['value'])
    start = target if fixed else (target - 40 if year else 0)
    label = (g.get('label') or '').upper()
    for i in range(n):
        t = ease(i / max(1, n * .55))
        v = start + (target - start) * t
        f = bg.copy(); d = ImageDraw.Draw(f)
        txt = str(int(round(v))) if year else _fmt(v) + (g.get('suffix') or '')
        font = _fit(d, txt, W, int(W * (.30 if year else .16)))
        _center(d, txt, font, H * .36, W, accent, stroke=6)
        if label:
            a = 1 if fixed else min(1, max(0, (i / n - .25) * 4))
            lf = _fit(d, label, W, int(W * .075))
            _center(d, label, lf, H * .36 + font.size * 1.25, W, tuple(int(255 * a) for _ in range(3)))
        d.line([(W * .2, H * .34), (W * .2 + W * .6 * t, H * .34)], fill=accent, width=6)
        yield f


def fit_lines(d, text, font, max_w, max_lines):
    """Words wrapped to max_w pixels, at most max_lines lines; a longer text ends with an ellipsis, never off-frame."""
    lines, cur = [], ''
    for w in str(text).split():
        trial = (cur + ' ' + w).strip()
        if cur and d.textbbox((0, 0), trial, font=font)[2] > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    lines += [cur] if cur else []
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit_text(d, lines[-1] + ' …', font, max_w)
    return [fit_text(d, ln, font, max_w) for ln in lines]


def fit_text(d, text, font, max_w):
    """One line no wider than max_w pixels (cut at a word with an ellipsis when it must be shortened)."""
    text = str(text)
    if d.textbbox((0, 0), text, font=font)[2] <= max_w:
        return text
    words = text.split()
    while len(words) > 1 and d.textbbox((0, 0), ' '.join(words) + '…', font=font)[2] > max_w:
        words.pop()
    out = ' '.join(words)
    while out and d.textbbox((0, 0), out + '…', font=font)[2] > max_w:
        out = out[:-1]
    return out.rstrip(' ,;/') + '…'


def timeline_frames(g, n, W, H, accent):
    ev = [(str(y), str(lbl).upper()) for y, lbl in (g.get('events') or [])][:5]
    bg = _paper(W, H, accent)
    x0, top, bottom = W * .22, H * .2, H * .8
    step = (bottom - top) / max(1, len(ev) - 1) if len(ev) > 1 else 0
    yf, lf = _font(int(W * .12)), _font(int(W * .075))
    for i in range(n):
        f = bg.copy(); d = ImageDraw.Draw(f)
        p = ease(i / max(1, n * .7))
        d.line([(x0, top), (x0, top + (bottom - top) * p)], fill=(200, 200, 200), width=6)
        for k, (yr, lbl) in enumerate(ev):
            at = (k / max(1, len(ev) - 1)) if len(ev) > 1 else 0
            a = min(1, max(0, (p - at * .85) * 7))       # every entry, the last one too, ends fully visible
            if a <= 0:
                continue
            y = top + step * k
            r = 18 + 10 * (1 - a)
            d.ellipse([x0 - r, y - r, x0 + r, y + r], fill=accent)
            col = tuple(int(255 * a) for _ in range(3))
            d.text((x0 + 50, y - yf.size * .75), yr, font=yf, fill=tuple(int(c * a) for c in accent))
            # 28 Nov review: event text ran off the right edge ("INDUSTRY SETS UP THE AUT") - wrap inside the frame
            ly = y + yf.size * .25
            for line in fit_lines(d, lbl, lf, W * .94 - (x0 + 50), 2):
                d.text((x0 + 50, ly), line, font=lf, fill=col)
                ly += lf.size * 1.05
        yield f


def _polys():
    if 'p' not in _POLY:
        data = json.loads(MAP.read_text(encoding='utf-8'))
        polys = []
        for ft in data['features']:
            g = ft['geometry']
            for part in (g['coordinates'] if g['type'] == 'MultiPolygon' else [g['coordinates']]):
                polys.append(np.array(part[0], np.float32))
        _POLY['p'] = polys
    return _POLY['p']


def map_frames(g, n, W, H, accent):
    """World view, then zoom to the place and drop a pin with its name (equirectangular, Natural Earth outlines)."""
    lat, lon = float(g['lat']), float(g['lon'])
    place = (g.get('place') or '').upper()
    polys = _polys()
    bg = _paper(W, H, accent)
    lf = _font(int(W * .08))
    for i in range(n):
        t = ease(i / max(1, n * .6))
        span = 360 * (1 - t) + 16 * t                    # degrees of longitude visible
        cx = 0 * (1 - t) + lon * t
        cy = 15 * (1 - t) + lat * t
        sc = W / span
        f = bg.copy(); d = ImageDraw.Draw(f)
        to = lambda ln, la: (W / 2 + (ln - cx) * sc, H * .45 - (la - cy) * sc)
        for p in polys:
            if p[:, 0].max() < cx - span or p[:, 0].min() > cx + span:
                continue
            pts = [to(a, b) for a, b in p[::max(1, len(p) // 400)]]
            if len(pts) > 2:
                d.polygon(pts, fill=(70, 76, 92), outline=tuple(int(c * .8) for c in accent))
        px, py = to(lon, lat)
        drop = ease((i / n - .5) * 4)
        if drop > 0:
            pin = 46
            py2 = py - pin * 1.9 - 160 * (1 - drop)
            ring = 50 + 90 * ((i / n * 3) % 1)
            d.ellipse([px - ring, py - ring * .35, px + ring, py + ring * .35], outline=accent, width=5)
            d.polygon([(px - pin * .72, py2 + pin * .5), (px + pin * .72, py2 + pin * .5), (px, py)], fill=accent)
            d.ellipse([px - pin, py2 - pin, px + pin, py2 + pin], fill=accent, outline=(0, 0, 0), width=5)
            d.ellipse([px - pin * .38, py2 - pin * .38, px + pin * .38, py2 + pin * .38], fill=(15, 15, 18))
            if place:
                bb = d.textbbox((0, 0), place, font=lf)
                y = py + 70
                d.rounded_rectangle([(W - bb[2]) / 2 - 30, y - 14, (W + bb[2]) / 2 + 30, y + bb[3] + 18], radius=18, fill=(0, 0, 0))
                _center(d, place, lf, y, W, (255, 255, 255))
        yield f


def statement_frames(spec, n, W, H, accent):
    """A legible narration excerpt, labelled as commentary instead of presented as evidence."""
    bg = _paper(W, H, accent, full_frame=True)
    draw = ImageDraw.Draw(bg)
    size = max(12, int(min(W, H) * .058))
    while True:
        font = _font(size)
        lines = ['']
        for word in spec['text'].split():
            line = (lines[-1] + ' ' + word).strip()
            if lines[-1] and draw.textlength(line, font=font) > W * .78:
                lines.append(word)
            else:
                lines[-1] = line
        if len(lines) * size * 1.22 <= H * .34 or size <= 12:
            break
        size = max(12, size - 4)
    top, bottom = int(H * .27), int(H * .72)
    shift = (-1, 0, 1)[spec.get('variant', 0) % 3] * W * .025
    left, right = int(W * .06 + shift), int(W * .94 + shift)
    draw.rounded_rectangle((left, top, right, bottom), radius=max(4, W // 42), fill=(29, 33, 43), outline=accent, width=max(2, W // 270))
    label_font = _font(max(9, int(min(W, H) * .036)))
    _center(draw, 'COMMENTARY', label_font, top + H * .034, W, accent)
    y = (top + bottom) * .5 - len(lines) * size * .61 + H * .026
    for line in lines:
        _center(draw, line, font, y, W, (248, 246, 241))
        y += size * 1.22
    for i in range(n):
        frame = bg.copy()
        progress = (i + 1) / max(n, 1)
        ImageDraw.Draw(frame).line((left + W * .08, bottom - H * .028, left + W * (.08 + .70 * progress), bottom - H * .028),
                                   fill=accent, width=max(2, W // 220))
        yield frame


def frames(g, n, W, H, accent=(255, 214, 10)):
    kind = g.get('type')
    if kind in ('year', 'counter'):
        return number_frames(g, n, W, H, accent)
    if kind == 'timeline':
        return timeline_frames(g, n, W, H, accent)
    if kind == 'map':
        return map_frames(g, n, W, H, accent)
    if kind == 'statement':
        return statement_frames(g, n, W, H, accent)
    raise ValueError(f'unknown graphic {kind}')


def valid(g):
    try:
        if g['type'] in ('year', 'counter'):
            float(g['value']); return True
        if g['type'] == 'timeline':
            return 2 <= len(g['events']) <= 5
        if g['type'] == 'map':   # without the outlines (installer item 'mapdata') the beat keeps its picture
            return MAP.is_file() and -90 <= float(g['lat']) <= 90 and -180 <= float(g['lon']) <= 180
    except Exception:
        return False
    return False
