"""Measure a video's edit against the reference channels (Rover Explains, Born in Lore) - numbers, not taste.

  python judge.py <video.mp4> [--json]

Measured (local ffmpeg, no AI): every cut (scene change), shot lengths, how much each shot moves (start vs end frame),
frozen shots, the longest stretch without a cut. Compared with REFERENCE, measured by watching both channels
(2 Dec 2026: "The ENTIRE History Of DOCTOR DOOM" - Rover Explains; "What If You Were Born as Kratos?" - Born in Lore):
a new framing about every 2.5-3 s, characters acting in every shot, the camera mostly still, never a long hold.
"""
import json
import re
import subprocess
import sys

import numpy as np

REFERENCE = {
    'median_shot_s': 3.0,      # both channels: a new shot about every 2.5-3 s
    'p90_shot_s': 4.5,
    'max_shot_s': 7.0,         # the longest hold seen; title cards included
    'frozen_share': 0.10,      # shots where nothing visibly changes
    'new_picture_s': 3.0,      # Rover / Born in Lore: a NEW set-up every shot (~3 s); the Yinsen episode 2.6 s. A
                               # reframe of the same picture counts as a cut, not as a new picture.
    'same_picture_run': 4,     # cuts in a row back to the same picture (Yinsen episode: 4); more reads as "a still
                               # bouncing left and right" (owner, 2 Dec 2026)
}
FROZEN_DIFF = 2.0              # mean absolute grey-level change (0-255) between a shot's first and last frame


def _probe(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def _frames(path, fps=15):
    """The whole video as small grey frames (160x90) at `fps` - about 0.2 MB a second, streamed."""
    raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-vf', f'fps={fps},scale=160:90,format=gray',
                          '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160).astype(np.float32)


def cuts(path, fps=15, f=None):
    """Times (s) of hard cuts: a jump between two frames far above the movement around it. Counts a cut to another
    framing of the same picture too (wide -> close-up), which colour-histogram scene detection misses."""
    f = _frames(path, fps) if f is None else f
    d = np.abs(np.diff(f, axis=0)).mean(axis=(1, 2))
    out = []
    for i, v in enumerate(d):
        local = np.median(d[max(0, i - 8):i + 9])
        if v > max(10.0, 4 * local) and (not out or i / fps - out[-1] > 0.4):
            out.append((i + 1) / fps)
    return out


def _grey(path, t):
    raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-ss', f'{t:.3f}', '-i', str(path), '-frames:v', '1',
                          '-vf', 'scale=160:90,format=gray', '-f', 'rawvideo', '-'], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).astype(np.float32) if len(raw) == 160 * 90 else None


_ORB = None


def _features(img):
    import cv2
    global _ORB
    _ORB = _ORB or cv2.ORB_create(800)
    return _ORB.detectAndCompute(img, None)


def same_picture(fa, fb):
    """Two shots show the same drawing (another framing of it): enough features match under one zoom/shift."""
    import cv2
    (ka, da), (kb, db) = fa, fb
    if da is None or db is None or len(ka) < 20 or len(kb) < 20:
        return False
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m for m, *n in pairs if n and m.distance < 0.75 * n[0].distance]
    if len(good) < 20:
        return False
    src = np.float32([ka[m.queryIdx].pt for m in good])
    dst = np.float32([kb[m.trainIdx].pt for m in good])
    _, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    return inl is not None and int(inl.sum()) >= 15


def _stills(path, times):
    """One 480x270 grey frame per time, for feature matching."""
    out = []
    for t in times:
        raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-ss', f'{t:.3f}', '-i', str(path), '-frames:v', '1',
                              '-vf', 'scale=480:270,format=gray', '-f', 'rawvideo', '-'], capture_output=True).stdout
        out.append(np.frombuffer(raw, np.uint8).reshape(270, 480) if len(raw) == 480 * 270 else np.zeros((270, 480), np.uint8))
    return out


def measure(path, fps=15):
    dur = _probe(path)
    f = _frames(path, fps)
    c = [0.0] + [t for t in cuts(path, fps, f) if 0.3 < t < dur - 0.3] + [dur]
    shots = [(a, b) for a, b in zip(c, c[1:]) if b - a > 0.15]
    lens = np.array([b - a for a, b in shots])
    mids = [_features(x) for x in _stills(path, [(a + b) / 2 for a, b in shots])]
    new_at, run, worst = [0.0], 1, 1
    for i in range(1, len(shots)):
        if same_picture(mids[i - 1], mids[i]):
            run += 1
            worst = max(worst, run)
        else:
            new_at.append(shots[i][0])
            run = 1
    frozen = 0
    for a, b in shots:
        x, y = _grey(path, a + 0.1), _grey(path, max(a + 0.1, b - 0.15))
        if x is not None and y is not None and float(np.abs(x - y).mean()) < FROZEN_DIFF:
            frozen += 1
    m = {'duration_s': round(dur, 1), 'shots': len(shots), 'median_shot_s': round(float(np.median(lens)), 2),
         'p90_shot_s': round(float(np.percentile(lens, 90)), 2), 'max_shot_s': round(float(lens.max()), 2),
         'max_shot_at_s': round(shots[int(lens.argmax())][0], 1), 'frozen_share': round(frozen / len(shots), 3),
         'new_picture_s': round(dur / len(new_at), 2), 'same_picture_run': worst}
    m['verdict'] = {k: ('ok' if m[k] <= v else f'too high (reference <= {v})') for k, v in REFERENCE.items()}
    m['pass'] = all(v == 'ok' for v in m['verdict'].values())
    return m


def plain(m):
    """The numbers in a few owner-readable lines."""
    lines = [f"{m['shots']} shots in {m['duration_s']} s: a new shot every {m['median_shot_s']} s (typical), "
             f"{m['p90_shot_s']} s (slow end), longest hold {m['max_shot_s']} s at {m['max_shot_at_s']} s; "
             f"{round(m['frozen_share'] * 100)} % of shots barely move. A new picture every {m['new_picture_s']} s; "
             f"up to {m['same_picture_run']} shots in a row of the same picture."]
    bad = [f'{k}: {v}' for k, v in m['verdict'].items() if v != 'ok']
    lines.append('Matches the reference channels.' if not bad else 'Off the reference: ' + '; '.join(bad))
    return '\n'.join(lines)


if __name__ == '__main__':
    r = measure(sys.argv[1])
    print(json.dumps(r, indent=1) if '--json' in sys.argv else plain(r))
