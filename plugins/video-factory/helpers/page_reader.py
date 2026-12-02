"""Comic page reader: find panels on a page, then glide a 16:9 camera panel to panel.

detect_panels(img) -> list of (x, y, w, h) in reading order (rows top to bottom, left to right)
camera_path(img, panels, seconds, fps, out_size) -> per-frame crop boxes (x, y, w, h)
"""
import cv2
import numpy as np
from PIL import Image


def _trim_frame(g):
    """Bounds of the page after removing an outer dark or light scan frame."""
    H, W = g.shape
    def edge(prof, n):
        lo, hi = 0, n
        while lo < n // 4 and (prof[lo] < 40 or prof[lo] > 235): lo += 1
        while hi > n * 3 // 4 and (prof[hi - 1] < 40 or prof[hi - 1] > 235): hi -= 1
        return lo, hi
    t, b = edge(g.mean(axis=1), H); l, r = edge(g.mean(axis=0), W)
    return l, t, r, b


def _xy_cut(gut, x0, y0, x1, y1, depth, out, min_w, min_h):
    """Recursive XY-cut on a boolean gutter mask (True = gutter pixel)."""
    if depth > 6 or x1 - x0 < min_w or y1 - y0 < min_h:
        out.append((x0, y0, x1 - x0, y1 - y0)); return
    sub = gut[y0:y1, x0:x1]
    for axis in (0, 1):                         # 0: split into rows (horizontal gutters) first
        prof = sub.mean(axis=1 - axis)          # share of gutter pixels per row (axis 0) / column (axis 1)
        is_gap = prof > .70
        n = len(prof)
        # gaps = runs of gutter rows/cols at least 4 px wide, not touching the edges
        cuts, i = [], 0
        while i < n:
            if is_gap[i]:
                j = i
                while j < n and is_gap[j]: j += 1
                if j - i >= 4 and i > 0 and j < n: cuts.append((i, j))
                i = j
            else:
                i += 1
        if cuts:
            edges = [0] + [c for cut in cuts for c in cut] + [n]
            for s, e in zip(edges[0::2], edges[1::2]):
                if e - s < (min_h if axis == 0 else min_w) * .5:
                    continue
                if axis == 0:
                    _xy_cut(gut, x0, y0 + s, x1, y0 + e, depth + 1, out, min_w, min_h)
                else:
                    _xy_cut(gut, x0 + s, y0, x0 + e, y1, depth + 1, out, min_w, min_h)
            return
    out.append((x0, y0, x1 - x0, y1 - y0))


def detect_panels(img, min_area=0.02):
    """XY-cut panel detection: rows by full-width gutters, then columns, recursively.

    Works for grid layouts (most Marvel/DC pages) and keeps reading order. Falls back to the
    blob method below when the page has no clean gutters (splash pages, borderless art).
    """
    g = np.asarray(img.convert('L'))
    l, t, r, b = _trim_frame(g)
    core = g[t:b, l:r]
    best = []
    for gutter in ('light', 'dark'):
        gut = (core > 220) if gutter == 'light' else (core < 45)
        out = []
        _xy_cut(gut, 0, 0, core.shape[1], core.shape[0], 0, out, core.shape[1] * .12, core.shape[0] * .08)
        out = [(x + l, y + t, w, h) for x, y, w, h in out if w * h > min_area * g.size]
        # A blank strip (gutter between rows, margin) is not a panel: it has almost no detail.
        out = [b for b in out if g[b[1]:b[1] + b[3], b[0]:b[0] + b[2]].std() > 18]
        if 2 <= len(out) <= 12 and len(out) > len(best):
            best = out
    return best if best else _detect_blobs(img, min_area)


def _detect_blobs(img, min_area=0.02):
    """Panels are regions separated by gutters (near-white or near-black bands)."""
    g = np.asarray(img.convert('L'))
    H, W = g.shape
    results = []
    # Thin page borders and touching panel frames join everything into one blob, so erode the
    # content mask at several strengths and keep the most plausible panel count (2-12).
    for gutter in ('light', 'dark'):
        base = ((g < 235) if gutter == 'light' else (g > 25)).astype(np.uint8) * 255   # 255 = content
        for k in (3, 7, 13, 21):
            m = cv2.erode(base, np.ones((k, k), np.uint8))
            n, _, stats, _ = cv2.connectedComponentsWithStats(m)
            boxes = [(int(stats[i, 0] - k // 2), int(stats[i, 1] - k // 2), int(stats[i, 2] + k), int(stats[i, 3] + k))
                     for i in range(1, n) if stats[i, 4] > min_area * W * H and stats[i, 2] * stats[i, 3] < .97 * W * H]
            score = len(boxes) if 2 <= len(boxes) <= 12 else (0 if len(boxes) > 12 else len(boxes) * .1)
            if score > (len(results) if 2 <= len(results) <= 12 else len(results) * .1):
                results = boxes
    if not results:
        return [(0, 0, W, H)]
    # Merge boxes that are mostly inside another (bubbles, insets).
    results.sort(key=lambda b: -b[2] * b[3])
    kept = []
    for b in results:
        x, y, w, h = b
        if not any(x >= k[0] - 4 and y >= k[1] - 4 and x + w <= k[0] + k[2] + 4 and y + h <= k[1] + k[3] + 4 for k in kept):
            kept.append(b)
    # Reading order: group into rows by vertical centre, then left to right.
    kept.sort(key=lambda b: b[1] + b[3] / 2)
    rows, row = [], [kept[0]]
    for b in kept[1:]:
        prev = row[-1]
        if abs((b[1] + b[3] / 2) - (prev[1] + prev[3] / 2)) < .35 * min(b[3], prev[3]):
            row.append(b)
        else:
            rows.append(row); row = [b]
    rows.append(row)
    return [b for r in rows for b in sorted(r, key=lambda b: b[0])]


def frame_box(panel, W, H, aspect, pad=.06):
    """Smallest aspect-ratio box containing the panel (plus padding), clamped to the page."""
    x, y, w, h = panel
    w2, h2 = w * (1 + pad), h * (1 + pad)
    if w2 / h2 < aspect:
        w2 = h2 * aspect
    else:
        h2 = w2 / aspect
    if w2 > W:
        w2 = W; h2 = w2 / aspect
    if h2 > H:
        h2 = H; w2 = h2 * aspect
    cx, cy = x + w / 2, y + h / 2
    bx = min(max(cx - w2 / 2, 0), max(0, W - w2))
    by = min(max(cy - h2 / 2, 0), max(0, H - h2))
    return [bx, by, w2, h2]


def camera_path(img, panels, seconds, fps=30, aspect=16 / 9, move_frac=.22, push=.06):
    """Hold on each panel with a gentle push, then glide to the next (eased). Returns boxes."""
    W, H = img.size
    n_frames = int(round(seconds * fps))
    # Drop slivers (page numbers, margins): tiny, or nearly flat with no art in them.
    g = np.asarray(img.convert('L'), np.float32)
    panels = [p for p in panels if p[2] * p[3] > .025 * W * H and g[p[1]:p[1] + p[3], p[0]:p[0] + p[2]].std() > 18] or [(0, 0, W, H)]
    boxes = [frame_box(p, W, H, aspect) for p in panels]
    # Open on the WHOLE page (establishing): a box that contains the page, centred, not clamped
    # (the blurred backdrop fills the sides of a tall page).
    if W / H < aspect:
        fh = H * 1.04; fw = fh * aspect
    else:
        fw = W * 1.04; fh = fw / aspect
    full = [W / 2 - fw / 2, H / 2 - fh / 2, fw, fh]
    seq = [full] + boxes
    weights = [0.6] + [max(.6, (p[2] * p[3]) / (W * H) * 6) for p in panels]   # bigger panels hold longer
    total = sum(weights)
    spans = [max(2, int(n_frames * w / total)) for w in weights]
    spans[-1] += n_frames - sum(spans)
    out = []
    ease = lambda t: t * t * (3 - 2 * t)
    for i, (b, n) in enumerate(zip(seq, spans)):
        nxt = seq[i + 1] if i + 1 < len(seq) else b
        glide = int(n * move_frac) if i + 1 < len(seq) else 0
        hold = n - glide
        for k in range(hold):  # slow push-in while holding
            z = 1 - push * ease(k / max(1, hold - 1))
            cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
            out.append([cx - b[2] * z / 2, cy - b[3] * z / 2, b[2] * z, b[3] * z])
        start = out[-1] if out else b
        for k in range(glide):
            t = ease((k + 1) / glide)
            out.append([start[j] + (nxt[j] - start[j]) * t for j in range(4)])
    return out[:n_frames]


def render_page(img, seconds, out_size=(1920, 1080), fps=30, panels=None):
    """Yield RGB frames reading the page panel by panel over a blurred page backdrop."""
    from PIL import ImageFilter
    W, H = out_size
    page = img.convert('RGB')
    panels = panels or detect_panels(page)
    path = camera_path(page, panels, seconds, fps, W / H)
    back = backdrop(page, W, H)
    for x, y, w, h in path:
        yield frame_at(page, back, (x, y, w, h), W, H)


def backdrop(page, W, H):
    from PIL import ImageFilter
    q = max(W / page.width, H / page.height)
    back = page.resize((int(page.width * q) + 1, int(page.height * q) + 1)).filter(ImageFilter.GaussianBlur(18))
    back = back.point(lambda v: int(v * .55))
    return back.crop(((back.width - W) // 2, (back.height - H) // 2, (back.width - W) // 2 + W, (back.height - H) // 2 + H))


def frame_at(page, back, box, W, H):
    """Render one camera box; parts outside the page show the dimmed, blurred backdrop."""
    x, y, w, h = box
    x0, y0, x1, y1 = max(0, x), max(0, y), min(page.width, x + w), min(page.height, y + h)
    crop = page.crop((int(x0), int(y0), int(x1), int(y1)))
    s = W / w
    tile = crop.resize((max(1, int(crop.width * s)), max(1, int(crop.height * s))), Image.BICUBIC)
    frame = back.copy()
    frame.paste(tile, (int((x0 - x) * s), int((y0 - y) * s)))
    return frame
