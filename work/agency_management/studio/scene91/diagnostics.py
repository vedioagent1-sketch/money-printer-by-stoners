"""Pre-render creative diagnostics (advisory; Phase 9.2 corrective, reusable).

Measured from the compiled cinematic-v1 scenes before anything renders. They flag likely under-developed visuals:
excessively static compositions, sparse coverage, unused portrait canvas, repetitive treatments and missing
story-specific assets. They are indicators for the director and the owner, NOT a score:

* they never pass or reject a plan, and nothing here rewards more layers, camera moves, transitions, pixel
  activity, effects or coverage for their own sake;
* a scene may declare intentional stillness (`"stillness": "<narrative reason>"` in its directive); its static
  measure is then reported as intentional, not as a defect;
* every warning names the scene, the evidence, the narrative consequence and the smallest appropriate correction.

Coverage uses layer boxes on a coarse grid (text boxes are estimated from size and character count); it is an
approximation and is reported as such."""
import itertools

GRID_W, GRID_H = 54, 96
RESERVED = ('rights_backing', 'rights_credit', 'illustration_label', 'narration_captions')
TRACKS = ('position', 'scale', 'rotation', 'opacity', 'reveal', 'focus', 'zoom', 'progress', 'blur')
STATIC_LIMIT = 0.6
COVERAGE_LIMIT = 0.15
EMPTY_BAND_LIMIT = 0.35
REPEAT_RUN = 3


def _changes(track, ease, frames):
    """Frames at which a keyed track changes the picture: interpolated spans move, held steps change once."""
    out = set()
    a, b = frames
    for (f0, v0), (f1, v1) in itertools.pairwise(track):
        if v0 == v1:
            continue
        if ease == 'hold':
            if a <= f1 < b:
                out.add(f1)
        else:
            out.update(range(max(a, f0 + 1), min(b, f1 + 1)))
    return out


def _motion_frames(scene, records):
    a, b = scene['frames']
    moving = set()
    for l in scene['layers']:
        if l['id'] in RESERVED or l['type'] == 'captions':
            continue
        fa, fb = l.get('frames', [a, b])
        if l['type'] == 'media' and (records.get(l.get('asset')) or {}).get('kind') == 'video':
            moving.update(range(max(a, fa), min(b, fb)))
        ease = l.get('easing') or {}
        for k in TRACKS:
            t = l.get(k)
            if isinstance(t, list) and len(t) > 1:
                moving |= _changes(t, ease.get(k, 'smoothstep') if isinstance(ease, dict) else ease, (a, b))
        if isinstance(l.get('mask'), dict) and len(l['mask'].get('rect', [])) > 1:
            moving |= _changes(l['mask']['rect'], l['mask'].get('easing', 'smoothstep'), (a, b))
        if fa > a:
            moving.add(fa)
    cam = scene.get('camera') or {}
    for k in ('position', 'zoom'):
        t = cam.get(k)
        if isinstance(t, list) and len(t) > 1:
            moving |= _changes(t, cam.get('easing', 'smoothstep'), (a, b))
    return moving


def _value(track, f):
    if not isinstance(track, list) or not track:
        return None
    best = track[0][1]
    for k, v in track:
        if k <= f:
            best = v
    return best


def _box(l, f):
    """Approximate normalized [x0, y0, x1, y1] of a visible layer at frame f (None when invisible/unknown)."""
    if (_value(l.get('opacity'), f) if 'opacity' in l else 1) in (0, 0.0):
        return None
    pos = _value(l.get('position'), f) or [0, 0]
    sc = _value(l.get('scale'), f) or [1, 1]
    anchor = l.get('anchor', [0, 0])
    t = l['type']
    if t in ('media', 'solid', 'gradient', 'texture', 'ellipse'):
        w, h = l.get('size', [1, 1])
    elif t == 'text':
        lines = str(l.get('text', '')).split('\n')
        size = l.get('size', .05)
        w = min(l.get('maxWidth', 1.0), max(len(s) for s in lines) * size * 0.55 * 960 / 540)
        h = size * 1.2 * len(lines)
    elif t == 'path':
        pts = l.get('points') or [[0, 0]]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return [min(xs), min(ys), max(xs) + .005, max(ys) + .005]
    else:
        return None
    w, h = w * sc[0], h * sc[1]
    x0, y0 = pos[0] - anchor[0] * w, pos[1] - anchor[1] * h
    return [max(0, x0), max(0, y0), min(1, x0 + w), min(1, y0 + h)]


def _is_backdrop(l, layers):
    if l['type'] not in ('solid', 'gradient', 'texture'):
        return False
    w, h = l.get('size', [1, 1])
    return w >= .95 and h >= .95


def _occupancy(scene, f):
    grid = [[False] * GRID_W for _ in range(GRID_H)]
    for l in scene['layers']:
        if l['id'] in RESERVED or l['type'] == 'captions' or _is_backdrop(l, scene['layers']):
            continue
        fa, fb = l.get('frames', scene['frames'])
        if not fa <= f < fb:
            continue
        box = _box(l, f)
        if not box:
            continue
        x0, y0, x1, y1 = box
        for gy in range(int(y0 * GRID_H), min(GRID_H, int(y1 * GRID_H) + 1)):
            for gx in range(int(x0 * GRID_W), min(GRID_W, int(x1 * GRID_W) + 1)):
                grid[gy][gx] = True
    return grid


def _signature(scene, records, directive):
    """The treatment of a scene: which techniques carry it (character, footage, still, graphics only) and whether
    the frame itself moves. Coarse on purpose: layer-type details do not make two slides different treatments."""
    media = {(records.get(l.get('asset')) or {}).get('kind') for l in scene['layers'] if l['type'] == 'media'
             and l['id'] not in RESERVED}
    perf = bool(directive.get('performance'))
    return {'character': perf, 'footage': 'video' in media, 'still': 'image' in media and not perf,
            'graphics_only': not perf and not media, 'camera': bool(scene.get('camera'))}


def diagnose(directives, compiled, records, manifest_rows=None, development=None):
    """Advisory warnings for a directing plan. `directives`: the plan's scenes (for declared stillness and
    performance); `compiled`: episode.compile_scenes output (a split scene keeps its directive id as prefix)."""
    by_id = {d['id']: d for d in directives}
    groups = {}
    for c in compiled:
        sid = c['sceneId'] if c['sceneId'] in by_id else c['sceneId'].rsplit('-', 1)[0]
        groups.setdefault(sid, []).append(c)
    warnings, measures = [], {}
    sigs = []
    for sid, parts in groups.items():
        d = by_id.get(sid, {})
        a, b = parts[0]['frames'][0], parts[-1]['frames'][1]
        n = b - a
        moving = set()
        for c in parts:
            moving |= _motion_frames(c, records)
        static = round(1 - len(moving) / n, 3) if n else 0
        mid = (a + b) // 2
        part = next(c for c in parts if c['frames'][0] <= mid < c['frames'][1])
        grid = _occupancy(part, mid)
        cover = round(sum(map(sum, grid)) / (GRID_W * GRID_H), 3)
        rows = [any(r) for r in grid]
        band, run = 0, 0
        for r in rows:
            run = 0 if r else run + 1
            band = max(band, run)
        band = round(band / GRID_H, 3)
        measures[sid] = {'frames': [a, b], 'static_share': static, 'coverage_mid': cover, 'largest_empty_band': band}
        still = d.get('stillness')
        if static > STATIC_LIMIT:
            warnings.append({
                'kind': 'static', 'scene': sid, 'intentional': bool(still),
                'evidence': f'{round(static * 100)} % of frames {a}-{b} have no picture change' +
                            (f'; declared stillness: {still}' if still else ''),
                'consequence': 'intentional hold' if still else
                'the beat may read as a held slide: the picture does not develop while the narration explains',
                'smallest_correction': 'none required if the hold serves the beat' if still else
                'let the explanation happen in the picture (reveal, build or move the subject on the spoken '
                'words), or declare the stillness and its narrative reason'})
        if cover < COVERAGE_LIMIT:
            warnings.append({
                'kind': 'sparse', 'scene': sid, 'intentional': False,
                'evidence': f'approx. {round(cover * 100)} % of the frame carries content at frame {mid}',
                'consequence': 'the subject is small on a phone and the frame looks unfinished',
                'smallest_correction': 'give the primary subject (evidence, diagram or character) a larger share of '
                                       'the frame, or place it in an environment'})
        if band > EMPTY_BAND_LIMIT:
            warnings.append({
                'kind': 'unused-canvas', 'scene': sid, 'intentional': False,
                'evidence': f'an empty horizontal band of {round(band * 100)} % of the frame height at frame {mid}',
                'consequence': 'the portrait canvas is partly unused; composition feels top- or bottom-heavy',
                'smallest_correction': 'compose for the full 9:16 frame (subject, context and text in distinct '
                                       'vertical zones)'})
        sigs.append((sid, _signature(part, records, d)))
    i = 0
    while i < len(sigs):
        j = i
        while j + 1 < len(sigs) and sigs[j + 1][1] == sigs[i][1]:
            j += 1
        if j - i + 1 >= REPEAT_RUN:
            ids = [s for s, _ in sigs[i:j + 1]]
            warnings.append({
                'kind': 'repetitive', 'scene': ids, 'intentional': False,
                'evidence': f'{len(ids)} consecutive scenes share one treatment {sigs[i][1]}',
                'consequence': 'visual monotony; the viewer cannot tell the beats apart by picture',
                'smallest_correction': 'vary the treatment where the story changes (evidence, character, diagram, '
                                       'environment), not for its own sake'})
        i = j + 1
    for row in manifest_rows or []:
        if row['essential'] and row['status'] != 'ready':
            warnings.append({
                'kind': 'missing-asset', 'scene': row['beats'], 'intentional': False,
                'evidence': f"{row['id']} ({row['role']}, {row['class']}): {row['reason']}",
                'consequence': f"the beat cannot show: {row['need']}",
                'smallest_correction': 'produce or acquire the asset; never substitute generic geometry silently'})
    used = {l.get('asset') for c in compiled for l in c['layers']}
    props = {p for d in directives for p in (((d.get('performance') or {}).get('direction') or {}).get('props') or {})}
    used |= {(d.get('performance') or {}).get('cast') for d in directives}
    for row in manifest_rows or []:
        if row['status'] == 'ready' and row['essential'] and row['fulfilled_by'] not in used | props:
            warnings.append({
                'kind': 'unused-story-asset', 'scene': row['beats'], 'intentional': False,
                'evidence': f"{row['fulfilled_by']} is ready but appears in no compiled scene",
                'consequence': f"the story-specific picture is missing: {row['need']}",
                'smallest_correction': f"use {row['fulfilled_by']} in its beat or explain why it is not needed"})
    return {'advisory': True, 'note': 'indicators only; not a creative score and not an acceptance gate',
            'measures': measures, 'warnings': warnings}

