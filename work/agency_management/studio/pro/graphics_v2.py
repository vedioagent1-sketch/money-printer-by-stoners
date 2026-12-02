"""documentary_v2 explanatory graphics (Phase 8.3): small declarative templates drawn here - comparison, steps,
annotated photo - plus the existing year / counter / timeline / map / statement renderers. Calm documentary design:
slate background, large readable type, one accent, an "ORIGINAL GRAPHIC" mark and the source line, so a graphic is
never mistaken for archive footage. Every frame stays inside the caption-safe area (text never under the captions)."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ACCENT = (255, 196, 64)
INK = (236, 238, 242)
MUTED = (150, 158, 172)
BG = (24, 28, 36)
FONT_DIR = Path(__file__).resolve().parents[3] / 'comic_pipeline' / 'fonts'


def font(size, bold=True):
    name = 'Anton-Regular.ttf' if bold else 'NotoSans-Regular.ttf'
    try:
        return ImageFont.truetype(str(FONT_DIR / name), int(size))
    except OSError:
        return ImageFont.load_default()


def ease(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


_BACKGROUNDS: dict = {}


def background(W, H, backdrop=None):
    """Slate; with `backdrop` (the beat's own archive photo, already W x H) the slate is laid over a heavily blurred,
    darkened copy of it, so the graphic reads as part of the same story and not as an empty card. Built once per
    shot and copied per frame (profiling 26 Nov: rebuilding it every frame was 44 of 111 s of a render)."""
    key = (W, H, id(backdrop))
    if key not in _BACKGROUNDS:
        if len(_BACKGROUNDS) > 4:
            _BACKGROUNDS.clear()
        _BACKGROUNDS[key] = (backdrop, _background(W, H, backdrop))       # keep backdrop alive: its id stays unique
    return _BACKGROUNDS[key][1].copy()


def _background(W, H, backdrop=None):
    img = Image.new('RGB', (W, H), BG)
    grad = Image.linear_gradient('L').resize((W, H)).point(lambda v: int(v * .25))
    img = Image.composite(Image.new('RGB', (W, H), (14, 16, 22)), img, grad)
    if backdrop is None:
        # Light the whole slate as a surface, including its edges.
        light = Image.linear_gradient('L').transpose(Image.Transpose.ROTATE_90).resize((W, H))
        img = Image.composite(Image.new('RGB', (W, H), (54, 64, 77)), img, light)
    else:
        from PIL import ImageFilter
        soft = backdrop.convert('L').convert('RGB').filter(ImageFilter.GaussianBlur(max(8, W // 40)))
        img = Image.blend(img, soft, .30)
    return img


def fit(d, text, size, max_w, bold=True):
    while size > 24 and d.textbbox((0, 0), text, font=font(size, bold))[2] > max_w:
        size -= 2
    return font(size, bold)


def wrap_font(d, text, size, max_w, bold=True):
    """Largest size (from `size` down) at which the longest single word fits; the text then wraps to lines."""
    longest = max(str(text).split() or [''], key=len)
    while size > 28 and d.textbbox((0, 0), longest, font=font(size, bold))[2] > max_w:
        size -= 2
    return font(size, bold)


def centered(d, text, f, y, W, fill):
    bb = d.textbbox((0, 0), text, font=f)
    d.text(((W - (bb[2] - bb[0])) / 2 - bb[0], y), text, font=f, fill=fill)


def wrap(d, text, f, max_w):
    lines, cur = [], ''
    for w in str(text).split():
        trial = (cur + ' ' + w).strip()
        if cur and d.textbbox((0, 0), trial, font=f)[2] > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    return lines + ([cur] if cur else [])


UI = {'en': {'graphic': 'ORIGINAL GRAPHIC', 'source': 'SOURCE'}, 'de': {'graphic': 'EIGENE GRAFIK', 'source': 'QUELLE'}}
LANG = ['en']                    # set by the renderer for the video being made


def ui(key):
    return UI.get(LANG[0], UI['en'])[key]


def footer(d, W, H, source):
    f = font(int(W * .026), bold=False)
    centered(d, ui('graphic') + (f"  ·  {ui('source')}: {str(source).upper()}" if source else ''), f, H * .60, W, MUTED)


def comic_icon(d, box, colour, width):
    """A generic illustrated comic, with original geometry and no cover artwork."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    d.rounded_rectangle(box, radius=w*.07, fill=(34, 51, 66), outline=colour, width=width)
    d.line((x0+w*.14, y0+h*.20, x1-w*.14, y0+h*.20), fill=colour, width=width)
    d.ellipse((x0+w*.34, y0+h*.33, x0+w*.66, y0+h*.55), fill=colour)
    d.polygon(((x0+w*.22, y1-h*.18), (x0+w*.28, y0+h*.60), (x1-w*.28, y0+h*.60),
               (x1-w*.22, y1-h*.18)), fill=colour)


def shape(d, kind, box, colour, width):
    x0, y0, x1, y1 = box
    if kind == 'comic':
        comic_icon(d, (x0 + (x1-x0)*.13, y0, x1-(x1-x0)*.13, y1), colour, width)
    elif kind == 'mail':
        mid = (y0 + y1) / 2
        h = (y1 - y0)*.31
        for dx, dy in ((-.08, -.22), (.07, .17), (0, 0)):
            x = (x1-x0)*dx
            y = (y1-y0)*dy
            d.rounded_rectangle((x0+x, mid-h+y, x1+x, mid+h+y), radius=h*.11,
                                fill=(43, 58, 72), outline=colour, width=width)
            d.line(((x0+x, mid-h+y), ((x0+x1)/2+x, mid+h*.21+y), (x1+x, mid-h+y)),
                   fill=colour, width=width)
    elif kind in ('round', 'circle'):
        d.ellipse(box, outline=colour, width=width)
    elif kind == 'rect':
        d.rectangle((x0, y0 + (y1 - y0) * .2, x1, y1 - (y1 - y0) * .2), outline=colour, width=width)
    else:
        d.rectangle(box, outline=colour, width=width)


def reveal_at(g, k, default):
    """Shot fraction at which item k appears: synced to the narration when the render supplied `_reveal`."""
    times = g.get('_reveal') or []
    return float(times[k]) if k < len(times) and times[k] is not None else default


def comparison_frames(g, n, W, H, backdrop=None):
    """Two labelled items side by side, revealed left then right, then the verdict title."""
    left, right = g.get('left') or {}, g.get('right') or {}
    title = str(g.get('title') or '').upper()
    for i in range(n):
        t = i / max(1, n - 1)
        img = background(W, H, backdrop)
        d = ImageDraw.Draw(img)
        size = W * .30
        cy = H * .35
        for k, (side, x) in enumerate(((left, W * .27), (right, W * .73))):
            # both items are present (dimmed) from the cut; each brightens when the narration names it
            a = max(.3, ease(.35 + (t - reveal_at(g, k, k * .2)) / .1))
            if a <= 0:
                continue
            col = tuple(int(c * a + BG[j] * (1 - a)) for j, c in enumerate(INK))
            box = (x - size / 2, cy - size / 2, x + size / 2, cy + size / 2)
            shape(d, side.get('shape', 'square'), box, col, max(6, int(W * .012)))
            f = wrap_font(d, str(side.get('label', '')).upper(), int(W * .062), W * .42)
            lines = wrap(d, str(side.get('label', '')).upper(), f, W * .42)
            for li, line in enumerate(lines[:2]):
                bb = d.textbbox((0, 0), line, font=f)
                d.text((x - (bb[2] - bb[0]) / 2, cy + size / 2 + W * .05 + li * f.size * 1.15), line, font=f, fill=col)
        if g.get('contrast'):
            centered(d, 'ILLUSTRATION', font(int(W*.042)), H*.105, W, INK)
        t_title = reveal_at(g, 2, .42)
        if t > t_title:
            a = ease((t - t_title) / .1)
            col = tuple(int(c * a + BG[j] * (1 - a)) for j, c in enumerate(ACCENT))
            # a drawn "not equal" sign (the display font has no U+2260 glyph: it rendered as "=")
            cx, w, lw = W / 2, W * .06, max(6, int(W * .012))
            for dy in (() if g.get("contrast") else (-W * .022, W * .022)):
                d.line((cx - w / 2, cy + dy, cx + w / 2, cy + dy), fill=col, width=lw)
            if not g.get("contrast"):
                d.line((cx + w * .35, cy - w * .6, cx - w * .35, cy + w * .6), fill=col, width=lw)
            if title:
                centered(d, title, fit(d, title, int(W * .085), W * .86), H * .14, W, col)
        footer(d, W, H, g.get('source'))
        yield img


def steps_frames(g, n, W, H, backdrop=None):
    """A short list that builds up item by item (what something was made of / in what order)."""
    steps = [str(s) for s in g.get('steps') or []][:5]
    title = str(g.get('title') or '').upper()
    for i in range(n):
        t = i / max(1, n - 1)
        img = background(W, H, backdrop)
        d = ImageDraw.Draw(img)
        if title and i >= g.get('_title_after_frames', 0):
            centered(d, title, fit(d, title, int(W * .07), W * .86), H * .13, W, ACCENT)
        top, gap = H * .27, H * .085
        for k, s in enumerate(steps):
            a = ease(.35 + (t - reveal_at(g, k, k * (.6 / max(1, len(steps))))) / .08)
            if a <= 0:
                continue
            col = tuple(int(c * a + BG[j] * (1 - a)) for j, c in enumerate(INK))
            acc = tuple(int(c * a + BG[j] * (1 - a)) for j, c in enumerate(ACCENT))
            y = top + k * gap
            r = W * .045
            d.ellipse((W * .14 - r, y - r + gap * .3, W * .14 + r, y + r + gap * .3), outline=acc, width=5)
            nf = font(int(r * 1.2))
            bb = d.textbbox((0, 0), str(k + 1), font=nf)
            d.text((W * .14 - (bb[2] - bb[0]) / 2 - bb[0], y + gap * .3 - (bb[3] - bb[1]) / 2 - bb[1]), str(k + 1), font=nf, fill=acc)
            d.text((W * .22, y + gap * .3 - W * .04), s.upper(), font=fit(d, s.upper(), int(W * .065), W * .68), fill=col)
        footer(d, W, H, g.get('source'))
        yield img


def annotated_frames(g, n, W, H, photo):
    """The shot's own photo (already framed to W x H) with labels that appear one by one, each with a marker."""
    labels = g.get('labels') or []
    for i in range(n):
        t = i / max(1, n - 1)
        img = photo.copy()
        d = ImageDraw.Draw(img)
        for k, lab in enumerate(labels[:4]):
            a = ease((t - .1 - k * .2) / .15)
            if a <= 0:
                continue
            x, y = float(lab.get('x', .5)) * W, float(lab.get('y', .5)) * H
            d.ellipse((x - 14, y - 14, x + 14, y + 14), outline=ACCENT, width=6)
            f = font(int(W * .05))
            text = str(lab.get('text', '')).upper()
            bb = d.textbbox((0, 0), text, font=f)
            tx = min(max(x - (bb[2] - bb[0]) / 2, W * .08), W * .82 - (bb[2] - bb[0]))
            ty = y - 40 - (bb[3] - bb[1])
            d.rounded_rectangle((tx - 14, ty - 10, tx + bb[2] - bb[0] + 14, ty + bb[3] - bb[1] + 18), radius=10, fill=(0, 0, 0))
            d.text((tx - bb[0], ty - bb[1]), text, font=f, fill=INK)
        yield img


def comic_sales_frames(g, n, W, H, backdrop=None):
    """Build conceptual stacks, then reveal the one supported approximate total."""
    for i in range(n):
        img = background(W, H, backdrop)
        d = ImageDraw.Draw(img)
        t = i / max(1, n - 1)
        for k in range(9):
            a = ease((t - k*.048) / .18)
            if a <= 0:
                continue
            x = W*(.20 + (k//3)*.225)
            y = H*(.45 - (k%3)*.027 + (1-a)*.035)
            comic_icon(d, (x, y-H*.112, x+W*.16, y), INK, max(2, W//220))
        label = 'ILLUSTRATION · NOT TO SCALE'
        centered(d, label, fit(d, label, int(W*.037), W*.84), H*.16, W, INK)
        digits = f'{int(g["value"]):,}'
        shown = round(len(digits)*ease(t/.62))
        display = 'NEARLY ' + digits[:shown] + '–'*(len(digits)-shown)
        centered(d, display, fit(d, display, int(W*.101), W*.88), H*.49, W, ACCENT)
        label = 'COPIES SOLD'
        centered(d, label, fit(d, label, int(W*.052), W*.84), H*.566, W, INK)
        footer(d, W, H, g.get('source'))
        yield img


def counter_frames(g, n, W, H, backdrop=None):
    """A big number that counts up, with its meaning in readable words under it."""
    target = float(g.get('value') or 0)
    label = str(g.get('label') or '').upper()
    year = g.get('type') == 'year'
    for i in range(n):
        # a count-up only for numbers that read as quantities (>= 10): "1 MEN ... 2 MEN" would state a falsehood
        t = ease(i / max(1, n - 1) / .6) if target >= 10 else 1.0
        img = background(W, H, backdrop)
        d = ImageDraw.Draw(img)
        v = target if year else target * t
        text = f'{int(round(v))}' if year or float(target).is_integer() else f'{v:.1f}'
        big = font(int(W * .30))
        top = H * .14
        centered(d, text, big, top, W, ACCENT)
        below = top + d.textbbox((0, 0), text, font=big)[3] + H * .03      # measured: the label never touches the number
        f = wrap_font(d, label, int(W * .068), W * .84)
        for k, line in enumerate(wrap(d, label, f, W * .84)[:3]):
            centered(d, line, f, below + k * f.size * 1.25, W, INK)
        footer(d, W, H, g.get('source'))
        yield img


def focus_frames(g, n, W, H, backdrop=None):
    """Optics explained (Hubble pilot review D1): two panels, each a curved mirror reflecting parallel light. Top: all
    rays meet in one point. Bottom: rays from the mirror's edge meet at a different point than central rays.
    Rays draw in over the first half of the shot."""
    top_label = str(g.get('top') or g.get('left', {}).get('label') or 'ONE FOCUS').upper()
    bottom_label = str(g.get('bottom') or g.get('right', {}).get('label') or 'EDGE LIGHT MISSES').upper()
    title = str(g.get('title') or '').upper()
    f = wrap_font(ImageDraw.Draw(Image.new('RGB', (10, 10))), top_label + ' ' + bottom_label, int(W * .05), W * .8)
    span = max(0.5, n / float(g.get('_fps') or 30))           # shot seconds: fades and ray growth take fixed times
    fade, draw = min(.2, .6 / span), min(.35, 1.2 / span)
    for i in range(n):
        t = i / max(1, n - 1)
        img = background(W, H, backdrop)
        d = ImageDraw.Draw(img)
        if title and i >= g.get('_title_after_frames', 0):
            centered(d, title, fit(d, title, int(W * .07), W * .86), H * .08, W, ACCENT)
        for k, (y0, label, flawed) in enumerate(((H * .17, top_label, False), (H * .37, bottom_label, True))):
            t_k = reveal_at(g, k, k * .25)
            a = ease((t - t_k) / fade)
            if a <= 0:
                continue
            ink = tuple(int(c * a + BG[j] * (1 - a)) for j, c in enumerate(INK))
            acc = tuple(int(c * a + BG[j] * (1 - a)) for j, c in enumerate(ACCENT))
            h = H * .15
            # the primary mirror is CONCAVE toward the incoming light: the left half of an ellipse, "(" shaped
            rx, ry = h * .32, h * .62
            ex, cy = W * .10 + rx, y0 + h / 2                    # ellipse centre; its leftmost point is the mirror's middle
            d.arc((ex - rx, cy - ry, ex + rx, cy + ry), 145, 215, fill=ink, width=max(5, int(W * .008)))
            focus = W * .55
            grow = ease((t - t_k - fade / 2) / draw)
            for r in (-.42, -.25, 0.0, .25, .42):
                y = cy + r * h
                hit = ex - rx * max(0.0, 1 - ((y - cy) / ry) ** 2) ** .5          # where the ray meets the mirror
                d.line((W * .92, y, hit, y), fill=ink, width=3)               # incoming parallel light
                fx = focus + (W * .13 if flawed and abs(r) > .3 else 0)        # a flatter edge: its rays meet farther
                end = (hit + (fx - hit) * grow, y + (cy - y) * grow)
                d.line((hit, y, end[0], end[1]), fill=acc, width=4)
            if grow > .95:
                for fx in ((focus,) if not flawed else (focus, focus + W * .13)):
                    d.ellipse((fx - 9, cy - 9, fx + 9, cy + 9), fill=acc)
            centered(d, label, f, y0 + h + H * .012, W, ink)
        footer(d, W, H, g.get('source'))
        yield img


def correspondence_frames(g, n, W, H, backdrop=None):
    """Abstract, unmarked envelopes accumulate as the narration describes the mail."""
    for i in range(n):
        t = i / max(1, n - 1)
        img = background(W, H, backdrop)
        d = ImageDraw.Draw(img)
        for layer in range(5):
            d.line((W * .12, H * (.24 + layer * .057), W * .88, H * (.24 + layer * .057)),
                   fill=(49, 61, 72), width=max(1, W // 540))
        for k, (cx, cy) in enumerate(((.39, .32), (.60, .38), (.43, .44), (.62, .50))):
            progress = ease((t - .13 * k) / .26)
            if progress <= 0:
                continue
            scale = 1.24 if g.get('detail') else 1.0
            cx = .5 + (cx - .5) * scale
            x = W * (cx + (1 - progress) * (.55 if k % 2 else -.55))
            y = H * (cy - .09 * (1 - progress))
            a, b = W * .17 * scale, W * .099 * scale
            box = (x - a, y - b, x + a, y + b)
            d.rounded_rectangle(tuple(v + W * .01 for v in box), radius=W * .012, fill=(12, 19, 28))
            d.rounded_rectangle(box, radius=W * .012, fill=(41 + k * 7, 58 + k * 7, 72 + k * 6),
                                outline=ACCENT, width=max(2, W // 360))
            d.line(((x - a, y - b), (x, y + b * .21), (x + a, y - b)), fill=ACCENT, width=max(2, W // 360))
        label = 'ILLUSTRATION'
        centered(d, label, fit(d, label, int(W * .051), W * .84), H * .16, W, INK)
        footer(d, W, H, g.get('source'))
        yield img


def phone_frames(g, n, W, H, backdrop=None):
    """Original diagram of a ringing phone, without simulating a record of the calls."""
    for i in range(n):
        img = background(W, H, backdrop)
        d = ImageDraw.Draw(img)
        x, y = W * .50, H * .40
        phase = (i / max(1, n - 1) * 3) % 1
        for k in range(3):
            r = W * (.23 + .06 * k + .05 * phase)
            colour = tuple(round(v * (1 - .55 * phase)) for v in ACCENT)
            d.arc((x-r, y-r, x+r, y+r), 204, 336, fill=colour, width=max(3, W // 170))
        d.rounded_rectangle((x-W*.23, y-W*.02, x+W*.23, y+W*.15), radius=W*.035,
                            fill=(40, 55, 68), outline=ACCENT, width=max(3, W // 160))
        d.arc((x-W*.22, y-W*.18, x+W*.22, y+W*.06), 190, 350, fill=INK, width=max(5, W // 32))
        r = W*.056
        d.ellipse((x-r, y+W*.063-r, x+r, y+W*.063+r), outline=INK, width=max(2, W//210))
        label = 'ILLUSTRATION'
        centered(d, label, fit(d, label, int(W*.051), W*.84), H*.20, W, INK)
        footer(d, W, H, g.get('source'))
        yield img


def frames(g, n, W, H, photo=None, backdrop=None):
    kind = g.get('type')
    if kind == 'phone':
        return phone_frames(g, n, W, H, backdrop)
    if kind == 'correspondence':
        return correspondence_frames(g, n, W, H, backdrop)
    if kind == 'comparison':
        return comparison_frames(g, n, W, H, backdrop)
    if kind == 'focus':
        return focus_frames(g, n, W, H, backdrop)
    if kind == 'steps':
        return steps_frames(g, n, W, H, backdrop)
    if kind == 'counter' and g.get('theme') == 'comic_stacks':
        return comic_sales_frames(g, n, W, H, backdrop)
    if kind in ('counter', 'year'):
        return counter_frames(g, n, W, H, backdrop)
    if kind == 'annotated' and photo is not None:
        return annotated_frames(g, n, W, H, photo)
    from . import graphics
    spec = dict(g)
    if kind == 'counter' and 'label' in spec:
        spec['fixed_value'] = False
    return graphics.frames(spec, n, W, H, ACCENT)
