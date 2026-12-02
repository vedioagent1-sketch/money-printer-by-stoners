"""Character-aware camera for still images (prototype; not used by the live editor yet).

Old camera (comic_video.still_frames): zoom 8% and slide left/right, alternating per picture, always at the vertical
middle. It never looks at the picture, so on a wide film still in a tall Short it often ends on a wall or the sky.

New camera: find the main subject first (the local isnet "subject" model the editor already uses for cut-outs,
helpers/cutout.py - no download, no network), then start wider and push in so the move ENDS on the character, with the
head in the upper third. A picture with no clear subject gets the busiest area (edges/detail), never an empty edge.

To switch it on later, comic_video.still_frames would only swap its cx/cy lines for camera.box(...) (owner's OK).
"""
import numpy as np


def _mask(img):
    from . import legacy
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import cutout
    return cutout.mask(img)


def subject(img):
    """-> dict(x, y, top, box, how, rows): aim point, subject box, picture rows without film borders (fractions 0..1)."""
    aim = None
    try:
        from .pro.faces import faces
        boxes, kind = faces(img)
    except Exception:
        boxes, kind = [], None
    if boxes:
        x0, y0, x1, y1, _ = boxes[0]
        if len(boxes) > 1:          # two main faces of similar size (a conversation): frame both
            b = boxes[1]
            if (b[2] - b[0]) * (b[3] - b[1]) > .5 * (x1 - x0) * (y1 - y0) and abs((b[0] + b[2]) / 2 - (x0 + x1) / 2) < .35:
                x0, y0, x1, y1 = min(x0, b[0]), min(y0, b[1]), max(x1, b[2]), max(y1, b[3])
        fh = y1 - y0
        aim = {'x': (x0 + x1) / 2, 'y': (y0 + y1) / 2, 'top': max(0.0, y0 - .6 * fh), 'box': (x0, y0, x1, y1), 'how': kind}
    aim = aim or _subject(img)
    aim['rows'] = content_rows(img)
    if aim.get('box'):
        # dark rows the subject itself reaches into are picture (black space around a spacecraft, a night sky),
        # not film borders: zooming them away cut the Apollo 13 module down to hull texture (pilot, 26 Nov)
        lo, hi = aim['rows']
        aim['rows'] = (min(lo, aim['box'][1]), max(hi, aim['box'][3]))
    return aim


def _subject(img):
    import cv2
    w, h = img.size
    try:
        m = (_mask(img) > .5).astype(np.uint8)
        cov = m.mean()
    except Exception:
        m, cov = None, 0
    if m is not None and .01 < cov < .9:
        # bright glow (a repulsor blast, a lamp, lens flare) is not the character: leave it out of the figure
        hsv = cv2.cvtColor(np.asarray(img.convert('RGB')), cv2.COLOR_RGB2HSV)
        m[(hsv[..., 2] > 242) & (hsv[..., 1] < 70)] = 0
        n, lab, stats, cent = cv2.connectedComponentsWithStats(m, 8)
        k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA])) if n > 1 else 0
        if k:
            x0, y0, bw, bh = (int(v) for v in stats[k, :4])
            body_x = cent[k][0]
            if bw > .65 * w:   # the "figure" includes a car/crowd/scenery: aim at the middle of its top band instead
                rows, cols = np.where(lab[y0:y0 + max(1, int(bh * .35)), :] == k)
                ax = float(cols.mean()) if len(cols) else x0 + bw / 2
                return {'x': ax / w, 'y': (y0 + bh * .22) / h, 'top': y0 / h, 'box': (x0 / w, y0 / h, (x0 + bw) / w, (y0 + bh) / h),
                        'how': 'wide subject'}
            # the head sits above the body's centre of mass: look at the top third of the figure, but only near that
            # column, so a raised arm or an outstretched hand does not pull the aim sideways
            near = slice(max(0, int(body_x - .3 * bw)), int(body_x + .3 * bw) + 1)
            top = lab[y0:y0 + max(1, int(bh * .33)), near] == k
            rows, cols = np.where(top)
            if len(cols):
                ax = near.start + float(np.median(cols))
                ay = y0 + float(np.percentile(rows, 40))
            else:
                ax, ay = body_x, y0 + bh * .2
            return {'x': ax / w, 'y': ay / h, 'top': y0 / h, 'box': (x0 / w, y0 / h, (x0 + bw) / w, (y0 + bh) / h), 'how': 'subject'}
    # fallback: the most detailed area (a face, text, an object) instead of flat sky/wall
    g = cv2.cvtColor(np.asarray(img.convert('RGB').resize((w // 4 or 1, h // 4 or 1))), cv2.COLOR_RGB2GRAY).astype(np.float32)
    e = cv2.GaussianBlur(np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1)), (0, 0), 9)
    y, x = np.unravel_index(int(np.argmax(e)), e.shape)
    return {'x': x / e.shape[1], 'y': y / e.shape[0], 'box': None, 'how': 'detail'}


def content_rows(img, dark=18):
    """(top, bottom) of the picture without baked-in black film borders, as fractions (0, 1 if none)."""
    g = np.asarray(img.convert('L').resize((64, max(8, int(64 * img.height / img.width)))), np.float32)
    lit = np.where(g.mean(axis=1) > dark)[0]
    if not len(lit):
        return 0.0, 1.0
    return lit[0] / g.shape[0], (lit[-1] + 1) / g.shape[0]


def boxes(art_w, art_h, W, H, n, aim, z0=1.0, z1=1.22, drift=.28, side=None):
    """Crop boxes (in art pixels) for n frames.

    Start: wide, the character already in view but off to one side (the first frame is what the feed shows).
    Move : slide `drift` of a frame width and push in to z1.
    End  : the character centred, the head in the upper third, with headroom above the top of the figure.
    """
    ease = lambda t: t * t * (3 - 2 * t)
    tx, ty = aim['x'] * art_w, aim['y'] * art_h
    top = aim.get('top', aim['y'] - .08) * art_h
    lo, hi = aim.get('rows', (0.0, 1.0))
    zfit = H / max(1.0, (hi - lo) * art_h)          # thick film borders: zoom in until the frame fits the real picture
    z0, z1 = max(z0, zfit), max(z1, zfit * (z1 / z0))
    if side is None:     # start on the side with more picture, so the slide has room and stays on the subject
        side = 1 if tx < art_w / 2 else -1
    out = []
    for i in range(n):
        t = ease(i / max(1, n - 1))
        z = z0 + (z1 - z0) * t
        cw, ch = W / z, H / z
        cw0, ch0 = W / z0, H / z0
        sx = tx + side * drift * cw0
        sy = ty + ch0 * .12
        ex = tx
        ey = min(ty + ch * .12, top - ch * .06 + ch / 2)          # head in the upper third, never cut at the top
        cx, cy = sx + (ex - sx) * t, sy + (ey - sy) * t
        cx = min(max(cx, cw / 2), art_w - cw / 2)
        lo, hi = aim.get('rows', (0.0, 1.0))          # keep out of black film borders when the picture allows it
        lo, hi = lo * art_h, hi * art_h
        cy = min(max(cy, lo + ch / 2), hi - ch / 2) if hi - lo >= ch else (lo + hi) / 2
        cy = min(max(cy, ch / 2), art_h - ch / 2)
        out.append((cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2))
    return out
