"""Procedural diagram assets (reusable; Phase 9.2 corrective).

A procedural diagram is generated from verified DATA (never drawn freehand), so its correctness can be checked by
reading the data back out of the rendered image. This is not an illustration system: it covers exact, data-driven
technical pictures (encoded rings, bars, grids) that basic layers cannot draw within the scene contract (for
example 80 coloured segments per ring against a 20-layer scene limit).

ring_code: concentric rings of equal angular segments ("gores"), each coloured by one bit; optional rings drawn
neutral when their content is not verified; reading starts at `start_deg[i]` and proceeds clockwise or
counter-clockwise in screen space (y down)."""
import math

from PIL import Image, ImageDraw


def ring_code(rings, *, size=1200, segments=80, start_deg=None, clockwise=True, one='#D9442B', zero='#F4F1EA',
              neutral='#C9CED6', seam='#1C2A44', seam_px=2, vent=0.07, gap=None, background=None, supersample=3):
    """Render concentric bit rings. `rings`: [{'r0', 'r1' (fractions of the radius), 'bits': '0101..' of length
    `segments` or None for a neutral ring}] from the inside out. `start_deg`: per-ring angle of bit 0's leading
    edge (screen degrees, 0 = +x, positive clockwise because y points down). `gap`: optional (r0, r1) dark band.
    Returns an RGBA image; segment k of ring i spans start + k*360/segments degrees in the reading direction."""
    n = segments
    S = size * supersample
    img = Image.new('RGBA', (S, S), background or (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = S / 2
    R = S / 2 - S * 0.01
    start_deg = start_deg or [0.0] * len(rings)
    sweep = 360.0 / n
    for ring, start in zip(rings, start_deg):
        bits = ring.get('bits')
        if bits is not None and (len(bits) != n or set(bits) - {'0', '1'}):
            raise ValueError(f'ring bits must be {n} binary digits')
        r0, r1 = ring['r0'] * R, ring['r1'] * R
        for k in range(n):
            a = start + (k * sweep if clockwise else -(k + 1) * sweep)
            col = neutral if bits is None else (one if bits[k] == '1' else zero)
            _sector(d, c, r0, r1, a, a + sweep, col)
        for k in range(n):                                   # seams between gores
            a = math.radians(start + k * sweep)
            d.line([(c + r0 * math.cos(a), c + r0 * math.sin(a)), (c + r1 * math.cos(a), c + r1 * math.sin(a))],
                   fill=seam, width=seam_px * supersample)
        for r in (r0, r1):
            d.ellipse([c - r, c - r, c + r, c + r], outline=seam, width=seam_px * supersample)
    if gap:
        g0, g1 = gap[0] * R, gap[1] * R
        d.ellipse([c - g1, c - g1, c + g1, c + g1], outline=seam, width=int(g1 - g0))
    v = vent * R
    d.ellipse([c - v, c - v, c + v, c + v], fill=seam)
    return img.resize((size, size), Image.LANCZOS)


def _sector(d, c, r0, r1, a0, a1, col, steps=6):
    pts = []
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append((c + r1 * math.cos(a), c + r1 * math.sin(a)))
    for i in range(steps, -1, -1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append((c + r0 * math.cos(a), c + r0 * math.sin(a)))
    d.polygon(pts, fill=col)


def read_ring(img, r0, r1, *, segments=80, start_deg=0.0, clockwise=True, one='#D9442B'):
    """Read the bits back from a rendered ring (validation): sample each segment's centre colour."""
    W = img.size[0]
    c, R = W / 2, W / 2 - W * 0.01
    target = tuple(int(one[i:i + 2], 16) for i in (1, 3, 5))
    rgb = img.convert('RGB')
    bits = []
    sweep = 360.0 / segments
    for k in range(segments):
        a = math.radians(start_deg + ((k + .5) * sweep if clockwise else -(k + .5) * sweep))
        r = (r0 + r1) / 2 * R
        px = rgb.getpixel((int(c + r * math.cos(a)), int(c + r * math.sin(a))))
        bits.append('1' if sum(abs(p - q) for p, q in zip(px, target)) < 90 else '0')
    return ''.join(bits)
