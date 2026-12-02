"""The daily "Copied?" episode (owner, 21 Nov 2026): two scenes stacked for the whole video, like the big comparison
channels, but made from stills (no film clips) with our own verdict spoken over it.

Layout (1080x1920): a title bar on top ("When KRRISH copied HOLLYWOOD"), scene A in the upper half, scene B in the lower
half, each labelled with its film and year. Up to 3 different pairs are built so the video still cuts.
job["compare"] = {"a_query", "a_label", "b_query", "b_label", "bar"} (written by the nightly writer, Short 5).
visuals.build() calls apply() after ranking, so every sentence shows a comparison picture; the editor moves these
pictures gently as a whole (no 3D, no face zoom), see render.py."""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H, BAR = 1080, 1920, 230
HALF = (H - BAR) // 2


def _font(size, bold=True):
    for name in (('arialbd.ttf', 'Arial Bold.ttf', 'DejaVuSans-Bold.ttf') if bold else ('arial.ttf', 'DejaVuSans.ttf')):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _fit_text(d, text, maxw, size):
    while size > 28:
        f = _font(size)
        if d.textlength(text, font=f) <= maxw:
            return f
        size -= 4
    return _font(size)


def _bar(d, text):
    """Title bar: white words, words written in CAPITALS in yellow (like "When KRRISH copied HOLLYWOOD")."""
    words = (text or 'COPIED?').split()
    f = _fit_text(d, ' '.join(words), W - 80, 74)
    total = d.textlength(' '.join(words), font=f)
    x, y = (W - total) / 2, (BAR - f.size) / 2 - 6
    for w in words:
        col = (255, 214, 10) if w.isupper() and len(w) > 1 else (255, 255, 255)
        d.text((x, y), w, font=f, fill=col, stroke_width=3, stroke_fill=(0, 0, 0))
        x += d.textlength(w + ' ', font=f)


def _panel(canvas, d, path, top, label):
    img = ImageOps.fit(Image.open(path).convert('RGB'), (W, HALF), Image.LANCZOS, centering=(0.5, 0.42))
    canvas.paste(img, (0, top))
    f = _fit_text(d, label, W - 60, 46)
    pad = 14
    tw = d.textlength(label, font=f)
    y = top + HALF - f.size - 2 * pad - 10
    d.rectangle([20, y, 20 + tw + 2 * pad, y + f.size + 2 * pad], fill=(0, 0, 0))
    d.text((20 + pad, y + pad - 4), label, font=f, fill=(255, 255, 255))


def compose(a, b, cmp, out):
    canvas = Image.new('RGB', (W, H), (0, 0, 0))
    d = ImageDraw.Draw(canvas)
    _bar(d, cmp.get('bar'))
    _panel(canvas, d, a, BAR, cmp.get('a_label', ''))
    _panel(canvas, d, b, BAR + HALF, cmp.get('b_label', ''))
    d.line([(0, BAR + HALF), (W, BAR + HALF)], fill=(255, 214, 10), width=6)
    canvas.save(out, quality=92)
    return str(out)


def pairs(cmp, base, log=print):
    """Fetch stills for both scenes and build up to 3 comparison pictures (A1/B1, A2/B2, A3/B3)."""
    from .visuals import clean_stills
    import source_pages            # legacy helpers are on sys.path (visuals.collect sets it up)
    got = {}
    for side in ('a', 'b'):
        d = Path(base) / f'compare_{side}'
        try:
            got[side] = clean_stills(source_pages.collect_stills(cmp[f'{side}_query'], d, 5), d)
        except Exception as e:
            log('compare stills failed', side, e)
            got[side] = []
    n = min(3, len(got['a']), len(got['b']))
    if n == 0:
        raise RuntimeError(f"Copied? episode: no stills found for {'scene A' if not got['a'] else 'scene B'}")
    return [compose(got['a'][k], got['b'][k], cmp, Path(base) / f'compare_{k + 1}.jpg') for k in range(n)]


def apply(job, beats, base, log=print):
    """Every sentence shows a comparison picture (cycling through the pairs); stock clips are not used."""
    pics = pairs(job['compare'], base, log)
    for k, b in enumerate(beats):
        p = pics[k % len(pics)]
        b.update(still=p, still2=pics[(k + 1) % len(pics)] if len(pics) > 1 else None, clip=None,
                 stills=[{'file': x, 'pos': 1.0, 'neg': 0.0, 'ok': True, 'own': True} for x in pics], clips=[])
    return beats


if __name__ == '__main__':          # quick look: python -m studio.pro.compare <a.jpg> <b.jpg> <out.jpg>
    import sys
    print(compose(sys.argv[1], sys.argv[2], json.loads(sys.argv[4]) if len(sys.argv) > 4 else
                  {'bar': 'When KRRISH copied HOLLYWOOD', 'a_label': 'The Amazing Spider-Man (2012)',
                   'b_label': 'Krrish 3 (2013)'}, sys.argv[3]))
