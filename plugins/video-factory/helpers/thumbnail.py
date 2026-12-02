"""Thumbnail system v2: one hero face, 2-4 huge words, checked at phone size.

  python thumbnail.py candidates VIDEO OUT_DIR [--count 12]
      -> ranks frames by face size x sharpness, writes candidate JPGs + candidates.json
  python thumbnail.py build FRAME.jpg "TEXT" OUT.jpg [--side left|right] [--accent yellow|red|white]
      -> composes a 1280x720 thumbnail and prints the phone-size QC report

Design rules (each enforced by qc()):
  * 2-4 words, max 2 lines, cap height >= 13% of frame (still >= 12 px at 168 px phone width)
  * text never enters the bottom-right timestamp box
  * hero face >= 28% of frame height, on the opposite third from the text
  * overall luminance and saturation high enough to survive a dark-mode feed
  * no channel tag: the channel name is already printed under every thumbnail
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

W, H = 1280, 720
ROOT = Path(__file__).resolve().parents[1]
from section_support import settings


def _media(key):
    return settings()[key]


def _yunet():
    return str(Path(_media('font')).parents[1] / 'models' / 'face_detection_yunet_2026may.onnx')


def __getattr__(name):
    keys = {'FONT': 'font'}
    if name in keys:
        return _media(keys[name])
    raise AttributeError(name)


ACCENTS = {'yellow': (255, 214, 10), 'red': (255, 59, 48), 'white': (255, 255, 255)}
TIMESTAMP_BOX = (W - 190, H - 90, W, H)


try:
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
except AttributeError:
    pass
_DETECTOR = None


def faces(bgr):
    """Detect on a 640 px-wide copy (YuNet is tuned for that scale); return full-size boxes."""
    global _DETECTOR
    k = 640 / bgr.shape[1]
    small = cv2.resize(bgr, (640, max(2, int(bgr.shape[0] * k))))
    h, w = small.shape[:2]
    if _DETECTOR is None:
        _DETECTOR = cv2.FaceDetectorYN.create(_yunet(), '', (w, h), 0.6, 0.3, 50)
    _DETECTOR.setInputSize((w, h))
    _, found = _DETECTOR.detect(small)
    return [] if found is None else [tuple(float(v) / k for v in f[:4]) + (float(f[-1]),) for f in found]


def sharp_region(bgr):
    """Crop to the in-focus foreground (e.g. a comic panel laid over its own blurred copy).

    Full-sharp frames come back unchanged.
    """
    h, w = bgr.shape[:2]
    k = 480 / w
    g = cv2.cvtColor(cv2.resize(bgr, (480, max(2, int(h * k)))), cv2.COLOR_BGR2GRAY)
    energy = cv2.blur(np.abs(cv2.Laplacian(g, cv2.CV_32F)), (15, 15))
    mask = (energy > .35 * np.percentile(energy, 98)).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n < 2:
        return bgr
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, bw, bh = stats[i, :4]
    if bw * bh > .80 * mask.size or bw * bh < .05 * mask.size:
        return bgr
    # Only crop when the surround is genuinely soft (a panel over its own blurred copy).
    # Full-page comic art is sharp everywhere: keep the whole picture (fixes LF01 thumbs B/C).
    inside = np.zeros(energy.shape, bool); inside[y:y + bh, x:x + bw] = True
    if energy[~inside].mean() > .35 * energy[inside].mean():
        return bgr
    x0, y0, x1, y1 = int(x / k), int(y / k), int((x + bw) / k), int((y + bh) / k)
    return bgr[y0:y1, x0:x1]


def candidates(video, out_dir, count=12, scan=240):
    """Best hero frames: biggest sharp face, at least ~1 s apart."""
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)); fps = cap.get(cv2.CAP_PROP_FPS) or 30
    scored = []
    for i in range(scan):
        idx = int((i + .5) * total / scan)
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            continue
        frame = sharp_region(frame)  # comic panel over a blurred copy: keep only the sharp panel
        small = cv2.resize(frame, (640, int(640 * frame.shape[0] / frame.shape[1])))
        fs = faces(small)
        if not fs:
            continue
        x, y, fw, fh, conf = max(fs, key=lambda f: f[2] * f[3])
        sh, sw = small.shape[:2]
        x0, y0, x1, y1 = max(0, int(x)), max(0, int(y)), min(sw, int(x + fw)), min(sh, int(y + fh))
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue  # face box mostly outside the frame
        crop = cv2.cvtColor(small[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        sharp = cv2.Laplacian(crop, cv2.CV_64F).var()
        size = fh / small.shape[0]
        if sharp < 20:
            continue  # blurred background copy of a face, motion blur, or soft upscale
        scored.append((size * min(sharp, 600) ** .5 * conf, idx / fps, frame, size, sharp))
    cap.release()
    scored.sort(key=lambda s: -s[0])
    chosen = []
    tiny = lambda f: cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (32, 18)).astype(np.float32)
    for s in scored:
        t = tiny(s[2])
        if all(abs(s[1] - c[1]) > 1.0 and np.abs(t - tiny(c[2])).mean() > 9 for c in chosen):
            chosen.append(s)  # different moment AND different picture (held panels repeat)
        if len(chosen) == count:
            break
    rows = []
    for n, (score, t, frame, size, sharp) in enumerate(chosen, 1):
        p = out_dir / f'cand_{n:02}_{t:07.2f}s.jpg'
        cv2.imwrite(str(p), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        rows.append({'file': str(p), 'seconds': round(t, 2), 'face_height_share': round(size, 3), 'sharpness': round(sharp, 1), 'score': round(score, 2)})
    (out_dir / 'candidates.json').write_text(json.dumps(rows, indent=1), encoding='utf-8')
    return rows


def strip_bars(img):
    """Remove letterbox/pillarbox bars (and any credit text printed inside them)."""
    dark = np.asarray(img.convert('L')) < 32
    smooth = lambda v: np.convolve(np.pad(v, 20, mode='edge'), np.ones(41) / 41, mode='valid')  # bridge thin credit-text lines
    rows, cols = smooth(dark.mean(axis=1)), smooth(dark.mean(axis=0))  # share of dark pixels per row/column
    def edge(v):
        lo, hi = 0, len(v)
        while lo < len(v) // 3 and v[lo] > .80: lo += 1
        while hi > len(v) * 2 // 3 and v[hi - 1] > .80: hi -= 1
        return lo, hi
    (t, b), (l, r) = edge(rows), edge(cols)
    pad_y, pad_x = int((b - t) * .01), int((r - l) * .01)   # trim the soft bar edge too
    return img.crop((l + pad_x, t + pad_y, r - pad_x, b - pad_y))


def hero_crop(img, side):
    """Crop/zoom so the main face is large and sits in the third opposite the text."""
    img = strip_bars(img)
    bgr = sharp_region(cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR))
    img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    fs = faces(bgr)
    iw, ih = img.size
    if fs:
        x, y, fw, fh, _ = max(fs, key=lambda f: f[2] * f[3])
        # Target: face height = 46% of output height; face centre at 30%/70% of width, 42% of height.
        scale = (0.46 * H) / fh
        scale = max(scale, W / iw, H / ih)
        cx, cy = x + fw / 2, y + fh / 2
        tx = (0.70 if side == 'left' else 0.30) * W
        left, top = cx * scale - tx, cy * scale - 0.42 * H
    else:
        scale = max(W / iw, H / ih); left, top = (iw * scale - W) / 2, (ih * scale - H) / 2
    big = img.resize((int(iw * scale + .5), int(ih * scale + .5)), Image.LANCZOS)
    left = min(max(0, left), big.width - W); top = min(max(0, top), big.height - H)
    return big.crop((int(left), int(top), int(left) + W, int(top) + H)), bool(fs)


def grade(img, side):
    """Expose for the face side (dark-mode feeds bury dim thumbnails), then add punch."""
    arr = np.asarray(img).astype(np.float32) / 255
    subject = arr[:, W // 2:] if side == 'left' else arr[:, :W // 2]
    m = float(np.clip(subject.mean(), .03, .9))
    if m < .45:
        arr = arr ** max(.55, np.log(.47) / np.log(m))  # lift subject toward ~0.47; capped to avoid banding
    img = Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8))
    img = ImageEnhance.Contrast(img).enhance(1.15)
    return ImageEnhance.Color(img).enhance(1.45)


def layout_text(text, side):
    words = text.upper().split()
    if not 2 <= len(words) <= 4:
        raise ValueError('Use 2-4 words: the title explains, the thumbnail provokes')
    if len(' '.join(words)) <= 10:
        lines = [' '.join(words)]
    else:  # split where the longer line is shortest, so the font can be as big as possible
        k = min(range(1, len(words)), key=lambda i: max(len(' '.join(words[:i])), len(' '.join(words[i:]))))
        lines = [' '.join(words[:k]), ' '.join(words[k:])]
    box_w = int(W * .52)
    size = 230
    while size > 90:
        font = ImageFont.truetype(_media('font'), size)
        widths = [font.getbbox(l)[2] for l in lines]
        if max(widths) <= box_w:
            break
        size -= 6
    x = 48 if side == 'left' else W - 48 - max(widths)
    line_h = int(size * 1.02)
    total = line_h * len(lines)
    y = int(H * .50 - total / 2)
    if side == 'right':
        y = min(y, TIMESTAMP_BOX[1] - total - 16)  # stay above the timestamp corner
    return lines, font, size, x, y, line_h, widths


def build(frame, text, out, side='left', accent='yellow'):
    img = Image.open(frame).convert('RGB')
    img, had_face = hero_crop(img, side)
    img = grade(img, side)
    # Darken only the outer edge of the text side so words pop without killing brightness.
    shade = Image.new('L', (W, H), 0); g = ImageDraw.Draw(shade)
    for i in range(W // 2):
        a = int(120 * (1 - i / (W // 2)) ** 2)
        xx = i if side == 'left' else W - 1 - i
        g.line([(xx, 0), (xx, H)], fill=a)
    img = Image.composite(Image.new('RGB', (W, H), (0, 0, 0)), img, shade)

    lines, font, size, x, y, line_h, widths = layout_text(text, side)
    layer = Image.new('RGBA', (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(layer)
    colours = [(255, 255, 255), ACCENTS[accent]] if len(lines) == 2 else [ACCENTS[accent]]
    boxes = []
    for i, line in enumerate(lines):
        lx = x if side == 'left' else W - 48 - widths[i]
        ly = y + i * line_h
        d.text((lx + 8, ly + 10), line, font=font, fill=(0, 0, 0, 170))                       # drop shadow
        d.text((lx, ly), line, font=font, fill=colours[i], stroke_width=max(6, size // 18), stroke_fill=(0, 0, 0))
        boxes.append(d.textbbox((lx, ly), line, font=font, stroke_width=max(6, size // 18)))
    img = Image.alpha_composite(img.convert('RGBA'), layer).convert('RGB')
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    img.save(out, quality=92)
    report = qc(img, boxes, size, had_face)
    Path(out).with_suffix('.qc.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    return report


def qc(img, boxes, size, had_face):
    arr = np.asarray(img).astype(np.float32) / 255
    hsv = cv2.cvtColor((arr * 255).astype(np.uint8), cv2.COLOR_RGB2HSV)
    phone_cap_px = size * .72 * 168 / W   # Anton cap height ~72% of size, shown 168 px wide
    fs = faces(cv2.cvtColor((arr * 255).astype(np.uint8), cv2.COLOR_RGB2BGR))
    face_share = max((f[3] for f in fs), default=0) / H
    ts = TIMESTAMP_BOX
    hits_timestamp = any(b[2] > ts[0] and b[3] > ts[1] for b in boxes)
    checks = {
        'text_readable_on_phone': phone_cap_px >= 12,
        'text_clear_of_timestamp': not hits_timestamp,
        'hero_face_large': (not had_face) or face_share >= .28,
        'bright_enough': float(arr.mean()) >= .30,
        'saturated_enough': float(hsv[..., 1].mean()) >= 58,
    }
    return {'checks': checks, 'pass': all(checks.values()), 'phone_cap_height_px': round(phone_cap_px, 1),
            'face_height_share': round(face_share, 3), 'mean_luminance': round(float(arr.mean()), 3),
            'mean_saturation': round(float(hsv[..., 1].mean()), 1)}


if __name__ == '__main__':
    a = sys.argv[1:]
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    if a[0] == 'candidates':
        print(json.dumps(candidates(a[1], a[2], int(opt('--count', 12))), indent=1))
    elif a[0] == 'build':
        print(json.dumps(build(a[1], a[2], a[3], opt('--side', 'left'), opt('--accent', 'yellow')), indent=1))
