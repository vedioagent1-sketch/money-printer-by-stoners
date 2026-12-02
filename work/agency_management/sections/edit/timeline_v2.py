"""documentary_v2 timeline (Phase 8.3): built AFTER the narration is aligned. Beats get their exact spoken spans from
the word timings; each beat's realised shots share its span by their planned durations, with cuts snapped to the
nearest pause between words; everything is converted to integer frames - contiguous, no gap, no overlap, ending
exactly on the narration (+ a short tail). Every still gets a motivated camera move expressed as start/end crop
rectangles in source pixels that always contain the protected subject (ROI); when a 9:16 crop cannot hold it, the
whole picture is shown ("contain") inside a designed matte. The first meaningful visual change comes by the profile
limit (a cut, or an evidence label on a single-source opening, recorded as an exception)."""
from __future__ import annotations

import re
from typing import Any

Rect = tuple[float, float, float, float]          # x0, y0, x1, y1 in source pixels
MOVES = {'evidence_hold': (1.0, 0.97), 'reveal_detail': (1.0, None), 'establish': (0.92, 1.0), 'payoff': (0.98, 1.0),
         'comparison': (1.0, 1.0), 'process': (1.0, 1.0), 'action': (1.0, 1.0)}
TAIL_SECONDS = 0.6
SNAP_SECONDS = 0.35
MAX_UPSCALE = 2.0
SOFT_LIMIT = 2.5         # cover above this enlargement looks soft on a phone (26 Nov review, D5)


def tokens(text: str) -> list[str]:
    return re.findall(r"[\w'’-]+", text)


def beat_spans(words: list[dict[str, Any]], beats: list[dict[str, Any]], total: float) -> list[tuple[float, float]]:
    """[start, end) seconds of every beat from word timings in script order (beat 0 starts at 0, the last ends at
    total). A beat whose words were not recognised inherits the previous boundary (never a negative span)."""
    spans: list[list[float]] = []
    k = 0
    tagged = bool(words) and all('beat_id' in w for w in words)     # aligned words carry their beat (Phase 8.5)
    for b in beats:
        if tagged:
            own = [w for w in words if w['beat_id'] == b['id']]
            start = float(own[0]['start']) if own else (spans[-1][0] if spans else 0.0)
        else:
            start = float(words[k]['start']) if k < len(words) else (spans[-1][0] if spans else 0.0)
        spans.append([start, 0.0])
        k += len(tokens(str(b.get('text') or '')))
    spans[0][0] = 0.0
    for i in range(len(spans)):
        spans[i][1] = spans[i + 1][0] if i + 1 < len(spans) else total
        if spans[i][1] < spans[i][0]:
            spans[i][1] = spans[i][0]
    return [(a, b) for a, b in spans]


def snap(t: float, words: list[dict[str, Any]], lo: float, hi: float) -> float:
    """Move a cut to the middle of the nearest pause between two words (within SNAP_SECONDS and the beat)."""
    gaps = [(float(a['end']) + float(b['start'])) / 2 for a, b in zip(words, words[1:])
            if lo + 0.3 < (float(a['end']) + float(b['start'])) / 2 < hi - 0.3]
    near = [g for g in gaps if abs(g - t) <= SNAP_SECONDS]
    return min(near, key=lambda g: abs(g - t)) if near else t


# ---------------------------------------------------------------- framing
def base_rect(img_w: int, img_h: int, out_w: int, out_h: int, cx: float) -> Rect:
    """Largest output-aspect rectangle inside the picture, centred on cx (source pixels) where possible."""
    a = out_w / out_h
    if img_w / img_h > a:
        h, w = float(img_h), img_h * a
    else:
        w, h = float(img_w), img_w / a
    x0 = min(max(cx - w / 2, 0.0), img_w - w)
    y0 = (img_h - h) / 2
    return (x0, y0, x0 + w, y0 + h)


def scale_rect(r: Rect, k: float, cx: float, cy: float, img_w: int, img_h: int) -> Rect:
    w, h = (r[2] - r[0]) * k, (r[3] - r[1]) * k
    x0 = min(max(cx - w / 2, 0.0), img_w - w)
    y0 = min(max(cy - h / 2, 0.0), img_h - h)
    return (x0, y0, x0 + w, y0 + h)


def contains(r: Rect, roi: Rect, tol: float = 1.0) -> bool:
    return r[0] - tol <= roi[0] and r[1] - tol <= roi[1] and r[2] + tol >= roi[2] and r[3] + tol >= roi[3]


PAN_ASPECT = 2.2          # a picture this much wider than tall (a ship profile, a panorama) ...
PAN_SECONDS_PER_WIDTH = 0.7   # ... is panned at full height when the shot is long enough to follow the move


GENERIC = ('illustrative', 'same_type_example')
GENERIC_PAN_ASPECT = 0.8      # a generic picture has no subject that must stay whole in every frame


def pan_fits(img_w: int, img_h: int, out_w: int, out_h: int, seconds: float | None, depiction: str | None = None) -> bool:
    """Full-height pan across a wide picture instead of a small picture in a matte (pilot review, 27 Nov: wide
    pictures read small on a phone): only when full height stays sharp and the shot gives the eye time. Evidence of a
    specific subject pans only when very wide; a generic (illustrative / same-type) picture from 1.3:1."""
    least = GENERIC_PAN_ASPECT if depiction in GENERIC else PAN_ASPECT
    if seconds is None or img_w / max(1, img_h) < least or out_h / max(1, img_h) > SOFT_LIMIT:
        return False
    widths = img_w / (img_h * out_w / out_h)              # how many frame-widths the pan crosses
    return seconds >= 1.0 + PAN_SECONDS_PER_WIDTH * (widths - 1)


def camera(img_w: int, img_h: int, out_w: int, out_h: int, mode: str, roi_norm: Any, move: str,
           seconds: float | None = None, depiction: str | None = None) -> dict[str, Any]:
    """Start / end crop rectangles for one still. Contain = whole picture in a matte (rects = full picture, a gentle
    push of at most 4 % for evidence; never cropping the subject). Pan = a very wide picture crossed at full height,
    so the whole subject is shown over the shot."""
    full: Rect = (0.0, 0.0, float(img_w), float(img_h))
    if pan_fits(img_w, img_h, out_w, out_h, seconds, depiction):
        w = img_h * out_w / out_h
        return {'mode': 'cover', 'start': (0.0, 0.0, w, float(img_h)), 'end': (img_w - w, 0.0, float(img_w), float(img_h)),
                'zoom': [1.0, 1.0], 'roi': None, 'pan': True}
    roi: Rect | None = None
    if roi_norm and len(roi_norm) == 4:
        roi = (roi_norm[0] * img_w, roi_norm[1] * img_h, roi_norm[2] * img_w, roi_norm[3] * img_h)
    cx = (roi[0] + roi[2]) / 2 if roi else img_w / 2
    cy = (roi[1] + roi[3]) / 2 if roi else img_h / 2
    if mode == 'contain':
        k = 0.96 if move in ('evidence_hold', 'reveal_detail') else 1.0
        return {'mode': 'contain', 'start': full, 'end': full, 'zoom': [1.0, 1 / k], 'roi': roi}
    base = base_rect(img_w, img_h, out_w, out_h, cx)
    if roi and not contains(base, roi):
        return camera(img_w, img_h, out_w, out_h, 'contain', roi_norm, move)
    if out_w / (base[2] - base[0]) > SOFT_LIMIT:      # a small source stretched to full frame reads soft: show it whole
        return camera(img_w, img_h, out_w, out_h, 'contain', roi_norm, move)
    k0, k1 = MOVES.get(move, (1.0, 1.0))
    start = scale_rect(base, k0, cx, cy, img_w, img_h)
    if k1 is None:                                   # reveal: from the whole frame to the protected detail
        tight = 1.0
        if roi:
            need = max((roi[2] - roi[0]) * 1.3 / (base[2] - base[0]), (roi[3] - roi[1]) * 1.3 / (base[3] - base[1]))
            tight = max(need, (out_w / MAX_UPSCALE) / (base[2] - base[0]), 0.55)
        end = scale_rect(base, min(1.0, tight), cx, cy, img_w, img_h)
    else:
        end = scale_rect(base, k1, cx, cy, img_w, img_h)
    if roi and not (contains(start, roi) and contains(end, roi)):
        start, end = base, base
    if out_w / min(start[2] - start[0], end[2] - end[0]) > SOFT_LIMIT:
        start, end = base, base                     # a push-in that would end soft holds the base framing instead
    return {'mode': 'cover', 'start': start, 'end': end, 'zoom': [1.0, 1.0], 'roi': roi}


# ---------------------------------------------------------------- the timeline
def build(plan: dict[str, Any], decisions: dict[str, Any], beats: list[dict[str, Any]], words: list[dict[str, Any]],
          narration_seconds: float, profile: dict[str, Any], sizes: dict[str, tuple[int, int]]) -> dict[str, Any]:
    """-> timeline_v2 payload. `sizes`: source pixel size of every selected still (path -> (w, h))."""
    fps = int(profile['fps'])
    out_w, out_h = int(profile['width']), int(profile['height'])
    total = narration_seconds + TAIL_SECONDS
    total_frames = int(round(total * fps))
    spans = beat_spans(words, beats, total)
    rows = {r['shot_id']: r for r in decisions.get('shots') or []}
    planned = {s['shot_id']: s for s in plan.get('shots') or []}
    shots: list[dict[str, Any]] = []
    exceptions: list[dict[str, Any]] = []
    for bi, beat in enumerate(beats):
        lo, hi = spans[bi]
        real = [s for s in plan['shots'] if s['beat_id'] == beat['id']
                and (rows.get(s['shot_id'], {}).get('selected') or (rows.get(s['shot_id'], {}).get('fallback') or {}).get('kind') == 'graphic')]
        if not real:
            raise ValueError(f"beat {beat['id']} has no realised shot")
        weights = [sum(s.get('seconds') or [2, 3]) / 2 for s in real]
        cuts, t = [lo], lo
        for w in weights[:-1]:
            t += (hi - lo) * w / sum(weights)
            cuts.append(snap(t, words, lo, hi))
        cuts.append(hi)
        for k, s in enumerate(real):
            shots.append({'shot_id': s['shot_id'], 'beat_id': beat['id'], 'claims': s.get('claims', []), 'purpose': s.get('purpose'),
                          'motion': s.get('motion'), 't0': cuts[k], 't1': cuts[k + 1]})
    # integer frames, contiguous, ending exactly at total_frames
    for i, s in enumerate(shots):
        s['start_frame'] = 0 if i == 0 else shots[i - 1]['end_frame']
        s['end_frame'] = total_frames if i == len(shots) - 1 else max(s['start_frame'] + 1, int(round(s['t1'] * fps)))
    for s in shots:
        row = rows[s['shot_id']]
        sel, fb = row.get('selected'), row.get('fallback') or {}
        dur = (s['end_frame'] - s['start_frame']) / fps
        if sel:
            path = str(sel['path'])
            s.update(kind='clip' if not path.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')) else 'still', asset=path,
                     asset_sha256=sel.get('sha256'), role=sel.get('role'), credit=sel.get('attribution') or '',
                     provider=sel.get('provider') or '', date=str(sel.get('date') or sel.get('date_created') or ''),
                     depiction=sel.get('depiction'), context_label=str(sel.get('context_label') or ''),
                     crop_mode=(sel.get('crop') or {}).get('mode', 'cover'),
                     # 28 Nov: the critic's box around the NEEDED subject (the crop roi protects faces, not seals)
                     subject_box=((sel.get('critic') or {}).get('subject_box') if isinstance(sel.get('critic'), dict) else None))
            if s['kind'] == 'still':
                w, h = sizes.get(path, (out_w, out_h))
                move = str(s.get('motion') or 'evidence_hold')
                if move == 'evidence_hold' and dur > float(profile['static_hold_flag_seconds']) and (sel.get('crop') or {}).get('roi'):
                    move = 'reveal_detail'               # a long hold becomes a motivated reveal of the protected detail
                    exceptions.append({'shot_id': s['shot_id'], 'kind': 'long_hold_to_reveal', 'seconds': round(dur, 2)})
                s['camera'] = camera(w, h, out_w, out_h, s['crop_mode'], (sel.get('crop') or {}).get('roi'), move, seconds=dur,
                                     depiction=sel.get('depiction'))
                if s['camera'].get('pan'):
                    move = 'pan'
                s['move'] = move
        else:
            s.update(kind='graphic', graphic=fb.get('graphic') or planned[s['shot_id']].get('graphic'))
        if dur > float(profile['static_hold_flag_seconds']) and s.get('move') in (None, 'evidence_hold') and s['kind'] != 'clip':
            exceptions.append({'shot_id': s['shot_id'], 'kind': 'static_hold', 'seconds': round(dur, 2), 'needs_review': True})
    # a wide evidence photo shown whole ("contain") is small on a phone: a long contain OPENING starts on a full-frame
    # detail of the same photo and cuts to the whole picture before the first-change limit (editorial exception)
    head = shots[0]
    limit = float(profile['first_change_seconds'])
    if head.get('kind') == 'still' and (head.get('camera') or {}).get('mode') == 'contain' \
            and (head['end_frame'] - head['start_frame']) / fps > limit + 1.0:
        w, h = sizes.get(head['asset'], (out_w, out_h))
        cam = head['camera']
        roi = cam.get('roi')
        cx = (roi[0] + roi[2]) / 2 if roi else w / 2
        cy = (roi[1] + roi[3]) / 2 if roi else h / 2
        base = base_rect(w, h, out_w, out_h, cx)
        cut_s = snap(min(2.0, limit - 0.4), words, 0.0, (head['end_frame'] / fps))
        cut = max(int(round(cut_s * fps)), int(1.2 * fps))
        detail = {**head, 'shot_id': head['shot_id'] + '~detail', 'end_frame': cut, 'move': 'detail_open',
                  'camera': {'mode': 'cover', 'start': base, 'end': scale_rect(base, 0.94, cx, cy, w, h), 'zoom': [1.0, 1.0],
                             'roi': None, 'detail_of': head['shot_id']}}
        head['start_frame'] = cut
        shots.insert(0, detail)
        exceptions.append({'shot_id': head['shot_id'], 'kind': 'detail_open', 'seconds': round(cut / fps, 2),
                           'reason': 'wide evidence photo: opens on a full-frame detail of the same photo, then shows '
                                     'the whole picture (the subject is complete from the cut on)'})
    first_cut = shots[1]['start_frame'] / fps if len(shots) > 1 else total
    events: list[dict[str, Any]] = []
    if first_cut > limit:
        events.append({'kind': 'evidence_label', 'frame': int(round(min(1.5, limit - 0.5) * fps)), 'shot_id': shots[0]['shot_id']})
        exceptions.append({'shot_id': shots[0]['shot_id'], 'kind': 'first_change_by_label', 'first_cut_seconds': round(first_cut, 2),
                           'reason': 'single-source opening: an evidence label appears before the limit'})
    statement = sum(s['end_frame'] - s['start_frame'] for s in shots
                    if s['kind'] == 'graphic' and (s.get('graphic') or {}).get('type') == 'statement')
    metrics = {'total_frames': total_frames, 'seconds': round(total_frames / fps, 3), 'shots': len(shots),
               'first_cut_seconds': round(first_cut, 2),
               'first_change_seconds': round(min(first_cut, (events[0]['frame'] / fps) if events else first_cut), 2),
               'text_card_share': round(statement / total_frames, 3),
               'graphic_share': round(sum(s['end_frame'] - s['start_frame'] for s in shots if s['kind'] == 'graphic')
                                      / total_frames, 3),
               'longest_shot_seconds': round(max((s['end_frame'] - s['start_frame']) / fps for s in shots), 2)}
    # how much each still is enlarged at its tightest framing (> MAX_UPSCALE reads soft on a phone): evidence for review
    for sh in shots:
        cam = sh.get('camera')
        if not cam:
            continue
        if cam['mode'] == 'cover':
            tight = min(cam['start'][2] - cam['start'][0], cam['end'][2] - cam['end'][0])
            sh['upscale'] = round(out_w / max(1.0, tight), 2)
        else:
            w, h = cam['start'][2] - cam['start'][0], cam['start'][3] - cam['start'][1]
            sh['upscale'] = round(min(out_w * .94 / max(1.0, w), out_h * .52 / max(1.0, h)) * cam['zoom'][1], 2)
        if sh['upscale'] > MAX_UPSCALE:
            exceptions.append({'shot_id': sh['shot_id'], 'kind': 'soft_upscale', 'upscale': sh['upscale'], 'needs_review': True})
    metrics['max_upscale'] = max((sh.get('upscale', 0) for sh in shots), default=0)
    gmax = profile.get('graphic_share_max')
    if gmax is not None and metrics['graphic_share'] > gmax:
        exceptions.append({'shot_id': '', 'kind': 'graphic_share', 'share': metrics['graphic_share'], 'max': gmax,
                           'needs_review': True})
    return {'schema_version': 1, 'fps': fps, 'width': out_w, 'height': out_h, 'duration_frames': total_frames,
            'narration_seconds': narration_seconds, 'shots': shots, 'events': events, 'exceptions': exceptions, 'metrics': metrics}


def problems(tl: dict[str, Any]) -> list[str]:
    """Structural checks (T04): contiguous integer frames from 0 to the end, positive lengths, ROI inside every crop."""
    out = []
    prev = 0
    for s in tl.get('shots') or []:
        if s['start_frame'] != prev or s['end_frame'] <= s['start_frame']:
            out.append(f"{s['shot_id']}: frames {s['start_frame']}-{s['end_frame']} are not contiguous / positive")
        prev = s['end_frame']
        cam = s.get('camera')
        if cam and cam.get('roi') and cam['mode'] == 'cover':
            if not (contains(tuple(cam['start']), tuple(cam['roi'])) and contains(tuple(cam['end']), tuple(cam['roi']))):
                out.append(f"{s['shot_id']}: the protected subject leaves the frame")
    if prev != tl.get('duration_frames'):
        out.append(f"timeline ends at frame {prev}, the narration needs {tl.get('duration_frames')}")
    return out
