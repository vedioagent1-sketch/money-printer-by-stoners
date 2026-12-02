"""2.5D camera for still illustrations, the episode-4 ("Hulk") look in the factory renderer.

Each picture is split once, locally, into a background plate (figure area inpainted) and a foreground cut-out (ISNet
soft alpha, model on disk, no network, no AI calls). A shot is a camera move through that picture: the background
moves with the camera and the figure moves a little more, so the scene has depth. Moves are clear (owner rule: "no
subtle motion the owner cannot see") and go one way per shot; a picture that stays up for several shots is cut
between a wide view and a close-up on the figure instead of sliding back and forth.

  frame: "wide" (the whole picture, push in or pull out) | "close" (the figure, slow push)
  move:  "in" | "out" | "left" | "right" | "up"   (direction of the camera travel)
"""
import subprocess
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parents[2] / 'comic_pipeline' / 'models' / 'rembg' / 'isnet-general-use.onnx'
_SESS = None


def _session():
    global _SESS
    if _SESS is None:
        import onnxruntime as ort
        _SESS = ort.InferenceSession(str(MODEL), providers=['CPUExecutionProvider'])
    return _SESS


def layers(src: Path, cache: Path):
    """(rgb uint8 HxWx3, fg rgba uint8 or None, bg rgb uint8, subject box (x0, y0, x1, y1) in pixels). Cached."""
    import cv2
    from PIL import Image
    src = Path(src)
    cache.mkdir(parents=True, exist_ok=True)
    im = Image.open(src).convert('RGB')
    rgb = np.asarray(im)
    H, W = rgb.shape[:2]
    fg_p, bg_p = cache / f'{src.stem}-fg.png', cache / f'{src.stem}-bg.png'
    if not (fg_p.is_file() and bg_p.is_file() and fg_p.stat().st_mtime >= src.stat().st_mtime):
        try:
            sess = _session()
            x = np.asarray(im.resize((1024, 1024), Image.LANCZOS)).astype(np.float32) / 255.0 - 0.5
            out = sess.run(None, {sess.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0, 0]
            m = (out - out.min()) / (out.max() - out.min() + 1e-6)
            alpha = np.asarray(Image.fromarray((m * 255).astype(np.uint8)).resize((W, H), Image.LANCZOS))
        except Exception:                       # noqa: BLE001 - no model / runtime: camera move only
            alpha = np.zeros((H, W), np.uint8)
        cover = float((alpha > 128).mean())
        if not 0.03 <= cover <= 0.6:            # nothing clear to lift (empty scene) or almost everything: no layers
            alpha = np.zeros((H, W), np.uint8)
        hard = cv2.dilate((alpha > 40).astype(np.uint8) * 255, np.ones((25, 25), np.uint8))
        if hard.any():
            small = cv2.resize(rgb, (W // 3, H // 3), interpolation=cv2.INTER_AREA)
            ms = cv2.resize(hard, (W // 3, H // 3), interpolation=cv2.INTER_NEAREST)
            fill = cv2.inpaint(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), ms, 9, cv2.INPAINT_TELEA)
            fill = cv2.cvtColor(cv2.resize(fill, (W, H), interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2RGB)
            bg = np.where((hard == 0)[..., None], rgb, fill).astype(np.uint8)
            bg = cv2.GaussianBlur(bg, (0, 0), 1.2)
        else:
            bg = rgb
        Image.fromarray(bg).save(bg_p)
        Image.fromarray(np.dstack([rgb, cv2.GaussianBlur(alpha, (0, 0), 0.8)])).save(fg_p)
    bg = np.asarray(Image.open(bg_p).convert('RGB'))
    fga = np.asarray(Image.open(fg_p).convert('RGBA'))
    a = fga[..., 3]
    ys, xs = np.nonzero(a > 128)
    if len(xs) < 0.03 * W * H:
        return rgb, None, rgb, (W * 0.3, 0.0, W * 0.7, H * 0.8)
    soft_y = np.nonzero((a > 40).any(axis=1))[0]   # the top of the figure from the soft mask: helmets and hair are
    top = float(soft_y[0]) if len(soft_y) else 0.0  # often only partly inside the hard mask
    box = (float(np.percentile(xs, 3)), max(0.0, top - 0.04 * H), float(np.percentile(xs, 97)), float(np.percentile(ys, 97)))
    return rgb, fga, bg, box


def _ease(t):
    return t * t * (3 - 2 * t)


def _rects(W, H, ow, oh, box, frame, move):
    """Start and end crop rectangles (cx, cy, w) in picture pixels; h follows the output aspect."""
    asp = ow / oh
    full_w = min(W, H * asp)                      # the largest output-shaped window inside the picture
    bx0, by0, bx1, by1 = box
    scx, scy = (bx0 + bx1) / 2, (by0 + by1) / 2
    if frame == 'medium':                         # between: the figure and some of the room
        w = max(full_w * 0.6, min(full_w * 0.85, (by1 - by0) * 2.0 * asp))
        cy = by0 + (w / asp) * 0.42
        a, b = (scx, cy, w), (scx, cy, w / 1.08)
    elif frame == 'close':
        # the figure fills about two thirds of the frame height; never tighter than 45 % of the picture
        w = max(full_w * 0.45, min(full_w * 0.75, (by1 - by0) * 1.5 * asp, (bx1 - bx0) * 1.6))
        cy = by0 + (w / asp) * 0.44              # head near the top third, never cut (see _clamp)
        a, b = (scx, cy, w), (scx, cy, w / 1.12)
    else:
        h0 = full_w / asp
        a = (W / 2, min(H / 2, max(h0 / 2, by0 - 0.06 * h0 + h0 / 2)), full_w)
        b = (W / 2 + (scx - W / 2) * 0.5, H / 2 + (scy - H / 2) * 0.5, full_w / 1.2)    # push toward the figure
    if move == 'out':
        a, b = b, a
    elif move in ('left', 'right', 'up'):
        w = full_w / 1.15 if frame == 'wide' else a[2]
        d = (w * 0.10) if move != 'up' else 0
        s = -1 if move == 'left' else 1
        dy = (w / asp) * 0.08 if move == 'up' else 0
        c = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        a, b = (c[0] - s * d, c[1] + dy, w), (c[0] + s * d, c[1] - dy, w / 1.04)
    return a, b


def _clamp(r, W, H, asp, box=None):
    cx, cy, w = r
    w = min(w, W, H * asp)
    h = w / asp
    if box is not None:                         # never cut the head off: the figure's top stays inside, with room
        cy = min(cy, box[1] - 0.06 * h + h / 2)
    cx = min(max(cx, w / 2), W - w / 2)
    cy = min(max(cy, h / 2), H - h / 2)
    return cx, cy, w, h


def _affine(rect, ow, oh, extra=1.0, about=None):
    """Matrix mapping picture pixels to output pixels for a crop rect, with an extra zoom about a picture point."""
    cx, cy, w, h = rect
    s = ow / w
    m = np.array([[s, 0, ow / 2 - s * cx], [0, s, oh / 2 - s * cy]], np.float64)
    if extra != 1.0 and about is not None:
        px, py = about
        ox, oy = m[0, 0] * px + m[0, 2], m[1, 1] * py + m[1, 2]
        m = np.array([[s * extra, 0, ox - s * extra * px], [0, s * extra, oy - s * extra * py]])
    return m


def render_shot(src, out, ow, oh, n, fps, frame='wide', move='in', cache=None, wrap=()):
    """Write `n` frames of the camera move to `out` (silent H.264). `wrap` prefixes the ffmpeg command (memory cap)."""
    import cv2
    src = Path(src)
    rgb, fga, bg, box = layers(src, Path(cache) if cache else src.parent.parent / 'layers')
    H, W = rgb.shape[:2]
    asp = ow / oh
    a, b = _rects(W, H, ow, oh, box, frame, move)
    focus = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    cmd = [*wrap, 'ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{ow}x{oh}',
           '-r', str(fps), '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-pix_fmt',
           'yuv420p', str(out)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    fg = fga[..., :3] if fga is not None else None
    al = fga[..., 3] if fga is not None else None
    try:
        for i in range(n):
            t = _ease(i / max(1, n - 1))
            r = _clamp(tuple(a[k] + (b[k] - a[k]) * t for k in range(3)), W, H, asp, box)
            m = _affine(r, ow, oh)
            if fg is None:
                img = cv2.warpAffine(rgb, m, (ow, oh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            else:
                base = cv2.warpAffine(bg, m, (ow, oh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
                # the figure travels a little further than the room: depth
                mf = _affine(r, ow, oh, extra=1.0 + 0.05 * t, about=focus)
                f = cv2.warpAffine(fg, mf, (ow, oh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
                k = cv2.warpAffine(al, mf, (ow, oh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
                k = k.astype(np.uint16)[..., None]
                img = ((f.astype(np.uint16) * k + base.astype(np.uint16) * (255 - k)) // 255).astype(np.uint8)
            p.stdin.write(img.tobytes())
        p.stdin.close()
    except BrokenPipeError:
        pass
    err = p.stderr.read().decode(errors='ignore')
    if p.wait():
        raise RuntimeError(f'motion25d ffmpeg failed: {err[-800:]}')
    return out
