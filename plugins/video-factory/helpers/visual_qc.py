"""Perceptual picture checks the hash/sync QC cannot do.

- Burned-in third-party overlays: edges that stay fixed across many *different* shots
  (watermarks, channel bugs, other players' UI). Reported per screen region.
- Black-bar waste: share of the frame that is near-black letterbox/pillarbox.
- Text-heavy frames: frames where most of the picture is static text cards.

Usage: python visual_qc.py VIDEO [--samples 48] [--json OUT]
"""
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

REGIONS = {  # (x0, y0, x1, y1) as fractions of the frame
    'top_left': (0, 0, .35, .22), 'top_right': (.65, 0, 1, .22),
    'bottom_left': (0, .78, .35, 1), 'bottom_right': (.65, .78, 1, 1),
    'top_center': (.30, 0, .70, .10), 'bottom_center': (.30, .90, .70, 1),
}


STALE_WARN, STALE_FAIL = 8.0, 12.0  # calibrated 16 Nov: Mysterio Short 2 s, LF01 10 s, old Doom long-form 13 s


def sample_frames(path, count):
    cap = cv2.VideoCapture(str(path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    frames, times = [], []
    for i in range(count):
        idx = int((i + .5) * total / count)
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if ok:
            frames.append(frame)
            times.append(round(idx / fps, 2))
    cap.release()
    return frames, times


def dead_share(gray):
    """Share of the frame that is flat dead space: near-uniform rows or columns.

    Catches black letterbox bars and flat-colour (e.g. navy) panels alike; a row that
    carries a caption is not counted because its pixels vary.
    """
    # 2026-11-19: only runs of flat rows/cols touching an EDGE count (real letterbox/pillarbox bars). Before, any flat
    # row anywhere counted, so dark moody film stills (night sky, black suit) failed Shorts as "13-19% black bars".
    def edge_runs(flat):
        n = len(flat)
        top = next((i for i, f in enumerate(flat) if not f), n)
        bottom = next((i for i, f in enumerate(flat[::-1]) if not f), n)
        return min(n, top + bottom) / n
    rows = edge_runs(gray.std(axis=1) < 5)
    cols = edge_runs(gray.std(axis=0) < 5)
    return float(rows + cols - rows * cols)


def default_samples(path):
    cap = cv2.VideoCapture(str(path))
    seconds = (cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) / (cap.get(cv2.CAP_PROP_FPS) or 30)
    cap.release()
    return int(min(400, max(48, seconds / 2.5)))  # roughly one frame every 2.5 s


def analyse(path, samples=None, ignore_until=None):
    """ignore_until: seconds at the start where OUR OWN hook title sits on screen. Vertical Shorts open with a
    2.6 s hook card (comic_video.HOOK_SECS); 22 Nov: the shorter 20-30 s Shorts change shots under it, and the
    watermark check flagged our own title on 4 of 5 Shorts. Default: 3.0 s for vertical video, 0 otherwise."""
    frames, times = sample_frames(path, samples or default_samples(path))
    if len(frames) < 8:
        raise ValueError('Too few decodable frames for visual QC')
    h, w = frames[0].shape[:2]
    if ignore_until is None:
        ignore_until = 3.0 if h > w else 0.0
    small = [cv2.resize(f, (w // 2, h // 2)) for f in frames]
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in small]
    edges = np.stack([cv2.Canny(g, 80, 180) > 0 for g in grays]).astype(np.float32)

    # Black-bar share per frame.
    bar_share = np.array([dead_share(g) for g in grays])

    # Shot diversity: only count persistence over frames that really differ.
    diffs = [np.mean(np.abs(grays[i].astype(int) - grays[i - 1].astype(int))) for i in range(1, len(grays))]
    distinct = int(1 + sum(d > 12 for d in diffs))

    # An overlay pixel is an edge in >=70% of samples while the underlying picture changes.
    # Watermarks often cover only one source segment, so test sliding windows of samples.
    stack = np.stack(grays)
    hh, ww = grays[0].shape
    window = min(4, len(grays))
    regions = {k: 0.0 for k in REGIONS}
    hits = {k: 0 for k in REGIONS}
    where = {}
    for start in range(0, len(grays) - window + 1, max(1, window // 2)):
        if float(times[start]) < ignore_until:
            continue  # this window contains our own hook title, not a foreign watermark
        seg = slice(start, start + window)
        seg_diffs = diffs[start:start + window - 1]
        if sum(d > 12 for d in seg_diffs) < window // 2:
            continue  # one static shot: persistence means nothing here
        overlay = (edges[seg].mean(axis=0) >= .99).astype(np.uint8)
        # Bar/panel boundaries are long straight lines; text and logos are compact strokes.
        lines = cv2.morphologyEx(overlay, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (41, 1)))
        lines |= cv2.morphologyEx(overlay, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 41)))
        overlay = overlay.astype(bool) & ~cv2.dilate(lines, np.ones((3, 3), np.uint8)).astype(bool)
        bright = np.ones_like(overlay)
        for name, (fx0, fy0, fx1, fy1) in REGIONS.items():
            x0, y0, x1, y1 = int(fx0 * ww), int(fy0 * hh), int(fx1 * ww), int(fy1 * hh)
            density = float((overlay[y0:y1, x0:x1] & bright[y0:y1, x0:x1]).mean())
            if density >= .012:
                hits[name] += 1
            if density > regions[name]:
                regions[name] = round(density, 4)
                where[name] = [float(times[start]), float(times[start + window - 1])]
    # A real watermark persists across overlapping windows; a single hit is coincidence.
    flagged = {k: {'density': v, 'windows': hits[k], 'seconds': where.get(k)} for k, v in regions.items() if hits[k] >= 2}

    # Text-card frames: high edge density but almost no motion vs. neighbours.
    card_frames = [float(times[i]) for i in range(1, len(grays)) if edges[i].mean() > .09 and diffs[i - 1] < 4]

    report = {
        'file': str(path), 'frame_size': [w, h], 'samples': len(frames), 'distinct_shots_sampled': distinct,
        'black_bar_share_mean': round(float(bar_share.mean()), 3),
        'black_bar_share_p90': round(float(np.percentile(bar_share, 90)), 3),
        'static_overlay_density': regions, 'static_overlay_flags': flagged,
        'text_card_sample_times': card_frames,
    }
    report['longest_stale_sec'], report['longest_stale_at'] = stale_runs(path)
    if report['longest_stale_sec'] > STALE_WARN:
        report.setdefault('warnings', []).append(f"Picture static for {report['longest_stale_sec']} s from {report['longest_stale_at']} s")
    report['fail_reasons'] = reasons(report)
    report['visual_pass'] = not report['fail_reasons']
    return report


def stale_runs(path, step=1.0, threshold=6.0):
    """Longest stretch where the picture shows nothing new.

    Compares frames `step` seconds apart (downscaled). A slow push-in on one panel changes
    little per second, so it counts as stale; a cut, a new panel, a graphic build or a reveal
    does not. Returns the longest run in seconds and where it starts.
    """
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    every = max(1, int(round(fps * step)))
    prev, run, best, best_at, t, idx = None, 0.0, 0.0, 0.0, 0.0, 0
    while True:  # sequential grab/retrieve: far faster than seeking every second
        if not cap.grab():
            break
        idx += 1
        if (idx - 1) % every:
            continue
        ok, frame = cap.retrieve()
        if not ok:
            break
        g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90)).astype(np.float32)
        if prev is not None:
            if float(np.abs(g - prev).mean()) < threshold:
                run += step
                if run > best:
                    best, best_at = run, t - run
            else:
                run = 0.0
        prev, t = g, t + step
    cap.release()
    return round(best, 1), round(best_at, 1)


def reasons(r):
    out = []
    # bottom_left is where this channel prints its own source-credit line, so a hit there is a
    # warning for human review (see source audit), not an automatic fail.
    corners = [k for k in r['static_overlay_flags'] if k in ('top_left', 'top_right', 'bottom_right')]
    if 'bottom_left' in r['static_overlay_flags']:
        r.setdefault('warnings', []).append('Static text bottom-left: confirm it is our own credit line, not a foreign logo')
    if corners and r['distinct_shots_sampled'] >= 8:
        out.append('Static overlay in ' + ', '.join(corners) + ' across changing shots: likely burned-in watermark or foreign UI')
    if r['black_bar_share_mean'] > .12:
        out.append(f"Black bars waste {r['black_bar_share_mean']:.0%} of the frame on average")
    if r.get('longest_stale_sec', 0) > STALE_FAIL:
        out.append(f"Nothing new on screen for {r['longest_stale_sec']} s (from {r['longest_stale_at']} s); limit is {STALE_FAIL} s")
    if r['samples'] and len(r['text_card_sample_times']) / r['samples'] > .25:
        out.append('Over 25% of sampled frames are static text cards')
    return out


def contact_sheet(path, out, count=24, cols=6):
    frames, times = sample_frames(path, count)
    h, w = frames[0].shape[:2]
    tw = 320 if w >= h else 180
    th = int(h * tw / w)
    sheet = np.full((((len(frames) + cols - 1) // cols) * (th + 20), cols * tw, 3), 16, np.uint8)
    for i, (f, t) in enumerate(zip(frames, times)):
        x, y = (i % cols) * tw, (i // cols) * (th + 20)
        sheet[y + 20:y + 20 + th, x:x + tw] = cv2.resize(f, (tw, th))
        cv2.putText(sheet, f'{t:.1f}s', (x + 4, y + 15), cv2.FONT_HERSHEY_SIMPLEX, .45, (255, 255, 255), 1)
    cv2.imwrite(str(out), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return str(out)


if __name__ == '__main__':
    args = sys.argv[1:]
    video = Path(args[0])
    n = int(args[args.index('--samples') + 1]) if '--samples' in args else None
    result = analyse(video, n)
    text = json.dumps(result, indent=1)
    if '--json' in args:
        Path(args[args.index('--json') + 1]).write_text(text, encoding='utf-8')
    print(text)
