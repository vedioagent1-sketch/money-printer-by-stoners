"""Reusable character performance layer on top of character.py (Phase 9.2 character corrections).

Everything here is declarative data -> per-frame transforms; nothing is specific to one character, prop or story.

* Blended contacts: approach -> engage -> hold -> release -> settle weights blend the authored pose into the two-bone
  IK solution in angle space, so a limb never snaps onto or off a target. Targets may be keyframed (a button press).
* Locomotion: alternating steps with world-space foot anchors. A planted foot is IK-locked to its anchor (heel-off
  rolls about the toe), a swinging foot follows an arc to its next anchor with toe-off/heel-strike pitch, and the root
  can bob with weight transfer. Knees come from the IK bend.
* Face channels: eyes, brows, mouth (any named channel) switch between component parts as steps, never cross-fades,
  so two states of one feature are never visible together.
* Props: named state images (step switches), optional position path, colliders for QC.
* Camera: framing keys (world target, zoom, screen anchor) with hard cuts, converted to cinematic-v1 camera tracks and
  clamped so the depth-1 artwork always covers the frame.
* QC: measured contact approach/onset/hold/release, stance slide, per-frame joint jumps and rotation snaps (a spike
  against both neighbours, so smooth fast motion passes), floor and collider penetration, ghosting and timing.
"""
from math import atan2, degrees, dist, pi, radians, sin, cos

from . import character

W, H = 540, 960


def smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def lerp(a, b, t):
    return a + (b - a) * t


def sample(keys, frame, ease=smooth):
    """Sample [[frame, value]] keys (scalar or vector) with easing; hold the ends."""
    if frame <= keys[0][0]:
        return keys[0][1]
    for (f0, a), (f1, b) in zip(keys, keys[1:]):
        if frame < f1:
            t = ease((frame - f0) / (f1 - f0))
            if isinstance(a, (list, tuple)):
                return [lerp(x, y, t) for x, y in zip(a, b, strict=True)]
            return lerp(a, b, t)
    return keys[-1][1]


def step(keys, frame):
    """Step function over [[frame, state]] keys."""
    state = keys[0][1]
    for f, v in keys:
        if frame >= f:
            state = v
    return state


# ------------------------------------------------------------------------------------------------ rig helpers
def scaled(rig, s):
    """The same rig at another character scale (offsets scale, bounds unchanged)."""
    return {n: character.Joint(j.parent, (j.offset[0] * s, j.offset[1] * s), j.bounds) for n, j in rig.items()}


# ------------------------------------------------------------------------------------------------ contacts
def contact_weight(c, f):
    """0 before approach, eased to 1 at engage, 1 while held, eased to 0 from release to settle."""
    a, e, r, s = c['approach'], c['engage'], c['release'], c['settle']
    if f < a or f >= s:
        return 0.0
    if f < e:
        return smooth((f - a) / max(1, e - a))
    if f < r:
        return 1.0
    return 1.0 - smooth((f - r) / max(1, s - r))


def check_contact(c, rig):
    need = {'chain', 'target', 'bend', 'approach', 'engage', 'release', 'settle'}
    if not need <= set(c):
        raise ValueError(f'contact needs {sorted(need)}')
    if not c['approach'] <= c['engage'] < c['release'] <= c['settle']:
        raise ValueError('contact phases must satisfy approach <= engage < release <= settle')
    up, low, tip = c['chain']
    if rig[low].parent != up or rig[tip].parent != low:
        raise ValueError('contact requires a contiguous two-bone chain')
    if c['bend'] not in (-1, 1):
        raise ValueError('contact bend must be -1 or 1')


def target_at(c, f):
    t = c['target']
    return list(t) if isinstance(t[0], (int, float)) else sample(t, f, smooth)


def _wrap(a):
    return (a + 180) % 360 - 180


def blend_chain(rig, pose, root, chain, target, bend, weight):
    """Blend pose[upper], pose[lower] toward the IK solution by weight (angle space, shortest path)."""
    if weight <= 0:
        return pose
    up, low, tip = chain
    first, ax = rig[low].offset
    second, bx = rig[tip].offset
    if ax or bx:
        raise ValueError('contact chain requires positive-X bind axes')
    solved = character.fk(rig, pose, root)
    parent = rig[up].parent
    if weight < 1:                                  # engaging/releasing: reach toward the target as far as possible
        o = solved[up][:2]
        d = dist(o, target)
        lo_r, hi_r = abs(first - second) + 1e-3, (first + second) * 0.999
        if d > hi_r or d < lo_r:
            k = (hi_r if d > hi_r else lo_r) / max(d, 1e-9)
            target = (o[0] + (target[0] - o[0]) * k, o[1] + (target[1] - o[1]) * k)
    try:
        ik = character.two_bone(solved[up][:2], target, first, second, bend, (rig[up].bounds, rig[low].bounds),
                                solved[parent][2] if parent else 0)
    except ValueError as e:
        reach = dist(solved[up][:2], target)
        raise ValueError(f'{e}: {up}->{tip} target {[round(v, 1) for v in target]} is {reach:.1f} px from {up} '
                         f'(reach {abs(first - second):.0f}-{first + second:.0f})') from None
    out = dict(pose)
    for name, goal in zip((up, low), ik):
        cur = pose[name]
        val = cur + _wrap(goal - cur) * weight
        lo, hi = rig[name].bounds
        if not lo <= val <= hi:                         # the shortest path left the joint range: take the in-range path
            val = cur + (goal - cur) * weight
        out[name] = val
    return out


# ------------------------------------------------------------------------------------------------ locomotion
def check_gait(g, rig):
    for k in ('floor', 'feet', 'steps'):
        if k not in g:
            raise ValueError(f'gait needs {k}')
    for name, foot in g['feet'].items():
        up, low, tip = foot['chain']
        if rig[low].parent != up or rig[tip].parent != low or foot['toe'] not in rig or rig[foot['toe']].parent != tip:
            raise ValueError(f'foot {name}: chain and toe must be contiguous')
    swings = []
    last = {}
    for s in g['steps']:
        if s['foot'] not in g['feet'] or not s['lift'] < s['land']:
            raise ValueError('each step needs a known foot and lift < land')
        if s['lift'] < last.get(s['foot'], -1):
            raise ValueError('steps of one foot must be in order')
        last[s['foot']] = s['land']
        swings.append((s['lift'], s['land']))
    swings.sort()
    for (a0, a1), (b0, b1) in zip(swings, swings[1:]):
        if b0 < a1:
            raise ValueError('two feet swing at once: one foot must stay planted')


def foot_state(g, name, f):
    """(ankle target, foot world angle, planted?, contact point) for one foot at frame f."""
    foot = g['feet'][name]
    floor = g['floor']
    length = foot['length']
    roll = g.get('roll', 18)
    heel_off = g.get('heelOff', 5)
    at = foot['start']
    steps = [s for s in g['steps'] if s['foot'] == name]
    for s in steps:
        to = s['to']
        if f < s['lift']:
            # planted at `at`; heel lifts about the toe just before take-off
            k = smooth((f - (s['lift'] - heel_off)) / max(1, heel_off)) if heel_off else 0
            angle = roll * 0.6 * k                       # heel up: the foot pitches toe-down (+, y-down) about the toe
            toe = (at + length, floor + foot.get('drop', 0))
            ankle = (toe[0] - length * cos(radians(angle)), toe[1] - length * sin(radians(angle)) - foot.get('drop', 0))
            return ankle, angle, True, (toe if k > 0 else (at, floor))
        if f < s['land']:
            t = (f - s['lift']) / (s['land'] - s['lift'])
            x = lerp(at, to, smooth(t))
            y = floor - g.get('height', 14) * sin(pi * t)
            angle = roll * 1.6 * sin(pi * t) * (1 - 2 * t)  # toe-off pitch (+) easing to heel-strike pitch (-)
            return (x, y), angle, False, None
        at = to
    return (at, floor), 0.0, True, (at, floor)


def root_bob(g, f):
    bob = g.get('bob', 0)
    if not bob:
        return 0.0
    for s in g['steps']:
        if s['lift'] <= f < s['land']:
            return -bob * sin(pi * (f - s['lift']) / (s['land'] - s['lift']))
    return 0.0


# ------------------------------------------------------------------------------------------------ solve
def solve(rig, direction, f):
    """World transforms of every joint at frame f, plus per-frame facts for QC."""
    try:
        return _solve(rig, direction, f)
    except ValueError as e:
        raise ValueError(f'frame {f}: {e}') from None


def _solve(rig, direction, f):
    pose = {n: sample(track, f) for n, track in direction['angles'].items()}
    root = list(sample(direction['root'], f))
    g = direction.get('gait')
    facts = {'planted': {}, 'contacts': {}}
    if g:
        root[1] += root_bob(g, f)
        for name, foot in g['feet'].items():
            ankle, angle, planted, point = foot_state(g, name, f)
            pose = blend_chain(rig, pose, root, foot['chain'], ankle, foot['bend'], 1.0)
            solved = character.fk(rig, pose, root)
            tip = foot['chain'][2]
            parent_world = solved[foot['chain'][1]][2]
            local = _wrap(angle - parent_world)
            lo, hi = rig[tip].bounds
            pose[tip] = max(lo, min(hi, local))
            facts['planted'][name] = point if planted else None
    for i, c in enumerate(direction.get('contacts', [])):
        w = contact_weight(c, f)
        facts['contacts'][i] = w
        if w > 0:
            pose = blend_chain(rig, pose, root, c['chain'], target_at(c, f), c['bend'], w)
            if 'orient' in c:                       # world angle of the tip (fingers onto a control), same blend
                kids = [n for n, j in rig.items() if j.parent == c['chain'][2]]
                if kids:
                    world = character.fk(rig, pose, root)[c['chain'][1]][2]
                    tip = c['chain'][2]
                    lo, hi = rig[tip].bounds
                    pose[tip] = max(lo, min(hi, pose[tip] + _wrap(c['orient'] - world - pose[tip]) * w))
    return character.fk(rig, pose, root), facts


def check_direction(rig, direction, span):
    if set(direction['angles']) != set(rig):
        raise ValueError('angle tracks must cover every joint')
    for track in (direction['root'], *direction['angles'].values()):
        times = [t for t, _ in track]
        if times != sorted(set(times)) or times[0] != span[0] or times[-1] >= span[1]:
            raise ValueError('invalid motion key times')
    if direction.get('gait'):
        check_gait(direction['gait'], rig)
    for c in direction.get('contacts', []):
        check_contact(c, rig)


# ------------------------------------------------------------------------------------------------ face, props
def channel_opacity(channels, face, frames):
    """Per-part 0/1 opacity per frame from step tracks: exactly one state per channel is visible. Face channels are
    optional: a channel without a track holds its rest state (the first state the cast lists) for the whole span."""
    out = {}
    for ch in set(face) - set(channels):
        raise ValueError(f'face channel {ch} is not in the cast')
    for ch, states in channels.items():
        keys = face.get(ch) or [[frames[0], next(iter(states))]]
        for _, s in keys:
            if s not in states:
                raise ValueError(f'face channel {ch}: unknown state {s}')
        for state, part in states.items():
            out[part] = [[f, 1.0 if step(keys, f) == state else 0.0] for f in range(*frames)]
    return out


def camera_at(cam, f):
    """(target, zoom, screen) at frame f; a cut starts a new eased segment."""
    keys = cam['keys']
    cuts = sorted(cam.get('cuts', []))
    lo = max([c for c in cuts if c <= f], default=keys[0][0])
    hi = min([c for c in cuts if c > f], default=10 ** 9)
    seg = [k for k in keys if lo <= k[0] < hi]
    if not seg or seg[0][0] != lo:
        raise ValueError(f'camera: a key is required at frame {lo}')
    v = {k: sample([[t, x[k]] for t, x in seg], f) for k in ('target', 'zoom', 'screen')}
    return v['target'], v['zoom'], v['screen']


def camera_tracks(cam, frames):
    """cinematic-v1 camera tracks (one key per frame, linear) that put target at screen with zoom, clamped so the
    depth-1 artwork covers the frame."""
    pos, zoom = [], []
    for f in range(*frames):
        (tx, ty), z, (sx, sy) = camera_at(cam, f)
        if not 1 <= z <= 3:
            raise ValueError('camera zoom must be 1-3')
        lim = (1 - 1 / z) / 2
        cx = max(-lim, min(lim, (tx - W / 2 - (sx * W - W / 2) / z) / W))
        cy = max(-lim, min(lim, (ty - H / 2 - (sy * H - H / 2) / z) / H))
        pos.append([f, [round(cx, 5), round(cy, 5)]])
        zoom.append([f, round(z, 5)])
    return {'position': pos, 'zoom': zoom, 'easing': 'linear'}


def to_screen(cam_track_frame, p, depth=1.0):
    """World px -> screen px for a frame's camera values (for QC of framing)."""
    (cx, cy), z = cam_track_frame
    zz = 1 + (z - 1) * depth
    return zz * (p[0] - W / 2 - cx * W * depth) + W / 2, zz * (p[1] - H / 2 - cy * H * depth) + H / 2


# ------------------------------------------------------------------------------------------------ QC
CRITERIA = {
    'planted_drift_px': 3.0,            # owner tolerance: planted foot drift
    'hand_contact_px': 5.0,             # owner tolerance: hand on target while held
    'contact_timing_frames': 2,         # owner tolerance: engage vs the event it causes
    'jump_px': 6.0,                     # a per-frame displacement spike above this ...
    'jump_ratio': 2.5,                  # ... and this many times both neighbours' displacement is a discontinuity
    'rotation_snap_deg': 20.0,          # same spike test on per-frame joint rotation (degrees)
    'onset_ratio': 2.0,                 # tip speed at engage/release vs the mean of the 3 frames before
    'floor_penetration_px': 2.0,
    'collider_margin_px': 1.0,
}


def _spikes(series, floor, ratio):
    bad = []
    for i in range(1, len(series) - 1):
        d = series[i]
        if d > floor and d > ratio * max(series[i - 1], series[i + 1], 1e-9):
            bad.append((i, round(d, 2)))
    return bad


def motion_qc(rig, direction, frames, colliders=(), events=(), criteria=CRITERIA):
    """Measure the performance on its own world grid. `colliders`: [{'id','rect':[x0,y0,x1,y1],'allow':[joint..]}];
    `events`: [{'contact': i, 'frame': f, 'what': str}] checks engage timing. Returns (report, problems)."""
    a, b = frames
    seq = [solve(rig, direction, f) for f in range(a, b)]
    pts = {j: [s[0][j][:2] for s in seq] for j in rig}
    ang = {j: [s[0][j][2] for s in seq] for j in rig}
    report, problems = {'frames': [a, b], 'criteria': criteria}, []

    # discontinuities: positional and rotational spikes against both neighbours
    jumps = {}
    for j in rig:
        d = [0.0] + [dist(p, q) for p, q in zip(pts[j], pts[j][1:])]
        r = [0.0] + [abs(_wrap(y - x)) for x, y in zip(ang[j], ang[j][1:])]
        sp = _spikes(d, criteria['jump_px'], criteria['jump_ratio'])
        sr = _spikes(r, criteria['rotation_snap_deg'], criteria['jump_ratio'])
        jumps[j] = {'max_step_px': round(max(d), 2), 'max_rot_deg': round(max(r), 2),
                    'spikes': [[a + i, v] for i, v in sp], 'snaps': [[a + i, v] for i, v in sr]}
        for i, v in sp:
            problems.append(f'{j}: {v} px jump at frame {a + i} (neighbours much smaller)')
        for i, v in sr:
            problems.append(f'{j}: {v} deg rotation snap at frame {a + i}')
    report['continuity'] = jumps

    # stance slide: every planted interval, contact point drift from where it was planted
    g = direction.get('gait')
    stance = {}
    if g:
        for name in g['feet']:
            runs, cur = [], None
            for i, s in enumerate(seq):
                p = s[1]['planted'][name]
                if p is not None:
                    if cur is None:
                        cur = {'start': a + i, 'anchor': p, 'max': 0.0}
                    real = _contact_point(rig, s[0], g['feet'][name], p)
                    cur['max'] = max(cur['max'], dist(real, cur['anchor'] if dist(p, cur['anchor']) < 1e-6 else p))
                    cur['end'] = a + i + 1
                elif cur:
                    runs.append(cur)
                    cur = None
            if cur:
                runs.append(cur)
            stance[name] = [{'frames': [r['start'], r['end']], 'max_drift_px': round(r['max'], 4)} for r in runs]
            for r in runs:
                if r['max'] > criteria['planted_drift_px']:
                    problems.append(f'foot {name}: {r["max"]:.2f} px drift while planted {r["start"]}-{r["end"]}')
            tip = g['feet'][name]['chain'][2]
            low = max(p[1] for p in pts[tip])
            if low > g['floor'] + criteria['floor_penetration_px']:
                problems.append(f'foot {name}: ankle {low - g["floor"]:.1f} px below the floor line')
    report['stance'] = stance

    # contacts: approach, onset, hold, release, post-release
    contacts = []
    for i, c in enumerate(direction.get('contacts', [])):
        tip = c['chain'][2]
        tr = pts[tip]
        idx = lambda f: f - a                                          # noqa: E731
        held = [dist(tr[idx(f)], target_at(c, f)) for f in range(c['engage'], c['release']) if a <= f < b]
        speed = [0.0] + [dist(p, q) for p, q in zip(tr, tr[1:])]

        def onset(f):
            if not a + 4 <= f < b:
                return None
            before = sum(speed[idx(f) - k] for k in (1, 2, 3)) / 3
            return round(speed[idx(f)], 2), round(before, 2)
        approach = [round(dist(tr[idx(f)], target_at(c, f)), 1) for f in range(max(a, c['approach']), min(b, c['engage'] + 1))]
        rec = {'chain': c['chain'], 'phases': [c['approach'], c['engage'], c['release'], c['settle']],
               'hold_max_error_px': round(max(held), 4) if held else None,
               'approach_distance_px': approach[:: max(1, len(approach) // 8)],
               'speed_at_engage_vs_before': onset(c['engage']), 'speed_at_release_vs_before': onset(c['release']),
               'speed_after_settle_px': round(max(speed[idx(c['settle']): idx(c['settle']) + 6] or [0]), 2)
               if a <= c['settle'] < b else None}
        if held and max(held) > criteria['hand_contact_px']:
            problems.append(f'contact {i}: {max(held):.2f} px from target while held')
        for key in ('speed_at_engage_vs_before', 'speed_at_release_vs_before'):
            v = rec[key]
            if v and v[0] > criteria['jump_px'] and v[0] > criteria['onset_ratio'] * max(v[1], 1e-9):
                problems.append(f'contact {i}: {key.split("_")[2]} jump {v[0]} px vs {v[1]} px before')
        contacts.append(rec)
    report['contacts'] = contacts

    # timing of events caused by contacts
    timing = []
    for e in events:
        c = direction['contacts'][e['contact']]
        err = e['frame'] - c['engage']
        timing.append({'what': e['what'], 'event_frame': e['frame'], 'engage': c['engage'], 'error_frames': err})
        if not 0 <= err <= criteria['contact_timing_frames']:
            problems.append(f"{e['what']}: event at {e['frame']} is {err} frames from contact engage {c['engage']}")
    report['timing'] = timing

    # penetration of colliders (joints not allowed on that collider)
    hits = []
    m = criteria['collider_margin_px']
    for col in colliders:
        x0, y0, x1, y1 = col['rect']
        for j in rig:
            if j in col.get('allow', ()):
                continue
            for k, p in enumerate(pts[j]):
                if x0 + m < p[0] < x1 - m and y0 + m < p[1] < y1 - m:
                    hits.append([col['id'], j, a + k])
                    problems.append(f"{j} inside {col['id']} at frame {a + k}")
                    break
    report['penetration'] = hits
    return report, problems


def _contact_point(rig, solved, foot, planted_point):
    """The physical contact point of a planted foot: the toe during heel-off, else the ankle projected to the floor."""
    tip, toe = foot['chain'][2], foot['toe']
    ankle, t = solved[tip][:2], solved[toe][:2]
    if dist(planted_point, (t[0], planted_point[1])) < dist(planted_point, (ankle[0], planted_point[1])):
        return (t[0], planted_point[1] + (t[1] - solved[toe][1]))
    return (ankle[0], planted_point[1])


def ghosting_check(opacity_tracks, channels):
    """Frames where two states of one face channel are both visible (must be none)."""
    bad = []
    for ch, states in channels.items():
        parts = list(states.values())
        frames = {f for p in parts for f, _ in opacity_tracks[p]}
        for f in sorted(frames):
            on = [p for p in parts if dict(map(tuple, opacity_tracks[p])).get(f, 0) > 0]
            if len(on) != 1:
                bad.append([ch, f, on])
    return bad


def angle_of(p, q):
    return degrees(atan2(q[1] - p[1], q[0] - p[0]))


# ------------------------------------------------------------------------------------------------ compile
SOUND_KINDS = {'typewriter', 'bell', 'beep', 'impact', 'riser', 'wind', 'whoosh-soft', 'thud'}


def prop_layers(props, tracks, frames, joints=None):
    """Declarative props -> media layers. `props` (frozen, shared): {id: {'z','size','anchor','depth','states':
    {state: asset}, 'at':[x,y], 'bounds':[x0,y0,x1,y1] (only if the director may move it), 'grip': {'state',
    'joint', 'offset':[dx,dy]} (optional: in that state the prop is held - it follows the joint)}}. `tracks`
    (direction): {id: {'state': [[f, state]], 'path': [[f, [x,y]]]}}. Each state is one layer shown as a step (no
    cross-fade). `joints`: the solved joint positions per frame ({joint: [(x, y), ...]} from frames[0]), needed
    only for a held prop."""
    layers = []
    for pid, p in props.items():
        tr = tracks.get(pid, {})
        states = tr.get('state') or [[frames[0], next(iter(p['states']))]]
        for _, s in states:
            if s not in p['states']:
                raise ValueError(f'prop {pid}: unknown state {s}')
        path = tr.get('path')
        if path and 'bounds' not in p:
            raise ValueError(f'prop {pid} is fixed in place')
        grip = p.get('grip')
        for state, aid in p['states'].items():
            op = [[f, 1.0 if step(states, f) == state else 0.0] for f in range(*frames)]
            if not any(v for _, v in op):
                continue
            if grip and state == grip['state']:
                if not joints or grip['joint'] not in joints:
                    raise ValueError(f'prop {pid}: held by {grip["joint"]}, which is not solved here')
                dx, dy = grip.get('offset', [0, 0])
                pos = [[f, [round((x + dx) / W, 5), round((y + dy) / H, 5)]]
                       for f, (x, y) in zip(range(*frames), joints[grip['joint']])]
            elif path:
                x0, y0, x1, y1 = p['bounds']
                pos = []
                for f in range(*frames):
                    x, y = sample(path, f)
                    if not (x0 <= x <= x1 and y0 <= y <= y1):
                        raise ValueError(f'prop {pid} leaves its bounds at frame {f}')
                    pos.append([f, [round(x / W, 5), round(y / H, 5)]])
            else:
                pos = [[frames[0], [p['at'][0] / W, p['at'][1] / H]]]
            layers.append({'id': f'{pid}-{state}', 'type': 'media', 'asset': aid, 'z': p['z'], 'frames': list(frames),
                           'size': p['size'], 'anchor': p.get('anchor', [.5, .5]), 'fit': 'contain',
                           'depth': p.get('depth', 1), 'position': pos, 'opacity': op})  # compacted per span
    return layers


def load_cast(folder, store, episode_props=None):
    """A reusable cast (character pack + rig + set) from JSON, with every asset digest- and rights-checked.
    Folder: pack.json (parts, channels), rig.json ({joint: {parent, offset, bounds}}), set.json (props, env,
    colliders, feet, floor, contact_points, asset_digests). `episode_props`: optional JSON file
    ({'props': {...}, 'asset_digests': {...}}) adding story-specific props to the unchanged cast for one
    production; an episode prop may not replace a cast prop."""
    import json
    from pathlib import Path
    from . import assets
    folder = Path(folder)
    pack = json.loads((folder / 'pack.json').read_text())
    rig = {n: character.Joint(v['parent'], tuple(v['offset']), tuple(v['bounds']))
           for n, v in json.loads((folder / 'rig.json').read_text()).items()}
    character.order(rig)
    setj = json.loads((folder / 'set.json').read_text())
    if episode_props:
        extra = json.loads(Path(episode_props).read_text())
        clash = set(extra.get('props', {})) & set(setj.get('props', {}))
        if clash:
            raise ValueError(f'episode props would replace cast props {sorted(clash)}')
        for pid, p in extra.get('props', {}).items():
            g = p.get('grip')
            if g and (g.get('joint') not in rig or g.get('state') not in p['states']):
                raise ValueError(f'episode prop {pid}: grip needs a cast joint and one of its states')
        setj = {**setj, 'props': {**setj.get('props', {}), **extra.get('props', {})},
                'asset_digests': {**setj.get('asset_digests', {}), **extra.get('asset_digests', {})}}
    digests = {**setj.get('asset_digests', {}), **{p['asset']: p['sha256'] for p in pack['parts']}}
    needed = {p['asset'] for p in pack['parts']} | {e['asset'] for e in setj.get('env', [])} | {
        a for pr in setj.get('props', {}).values() for a in pr['states'].values()}
    missing = needed - set(digests)
    if missing:
        raise ValueError(f'cast {folder.name}: no pinned digest for {sorted(missing)}')
    records = assets.verify(store, [{'id': a, 'sha256': digests[a]} for a in sorted(needed)])
    joints = {p['joint'] for p in pack['parts']}
    if joints - set(rig):
        raise ValueError(f'cast {folder.name}: parts on unknown joints {sorted(joints - set(rig))}')
    for ch, states in pack.get('channels', {}).items():
        if set(states.values()) - {p['id'] for p in pack['parts']}:
            raise ValueError(f'cast {folder.name}: face channel {ch} names a missing part')
    return {'id': folder.name, 'rig': rig, 'pack': pack, 'set': setj, 'records': records,
            'channels': pack.get('channels', {})}


def resolve_frames(direction, to_frame):
    """Every frame field of a direction may be an int or a narration anchor ('L3:press+2'); returns a copy with
    ints. Keyed tracks, steps, contact phases and keyed targets, camera keys and cuts, prop tracks, sounds."""
    import copy
    d = copy.deepcopy(direction)
    keyed = lambda tr: [[to_frame(f), v] for f, v in tr]                    # noqa: E731
    d['root'] = keyed(d['root'])
    d['angles'] = {k: keyed(v) for k, v in d['angles'].items()}
    for st in d.get('gait', {}).get('steps', []):
        st['lift'], st['land'] = to_frame(st['lift']), to_frame(st['land'])
    for c in d.get('contacts', []):
        for k in ('approach', 'engage', 'release', 'settle'):
            c[k] = to_frame(c[k])
        if not isinstance(c['target'][0], (int, float)):
            c['target'] = keyed(c['target'])
    d['face'] = {k: keyed(v) for k, v in d.get('face', {}).items()}
    if 'camera' in d:
        d['camera'] = {'keys': keyed(d['camera']['keys']), 'cuts': [to_frame(c) for c in d['camera'].get('cuts', [])]}
    for tr in d.get('props', {}).values():
        for k in ('state', 'path'):
            if k in tr:
                tr[k] = keyed(tr[k])
    for snd in d.get('sounds', []):
        snd['frame'] = to_frame(snd['frame'])
    return d


def _clip_keys(rows, a, b, ease):
    from .schema import sample as ssample
    inside = [r for r in rows if a <= r[0] < b]
    if not inside or inside[0][0] != a:
        inside = [[a, ssample(rows, a, ease)]] + inside
    return inside


def performance_layers(cast, direction, span, start, end):
    """Character, prop and set layers (+ camera tracks and sound events) for frames [start, end) of a performance
    whose direction covers `span`. Raises character.KeyOverflow when [start, end) needs more keys than a shot may
    carry; `segments` then splits it. Every sub-span samples the same global solve, so joints, contacts, faces,
    props and camera are continuous across boundaries by construction."""
    rig, pack, st = cast['rig'], cast['pack'], cast['set']
    opacity = channel_opacity(cast['channels'], direction.get('face', {}), tuple(span)) if cast['channels'] else {}
    samples = [solve(rig, direction, f)[0] for f in range(start, end)]
    parts = []
    for part in pack['parts']:
        track = opacity.get(part['id'])
        if track:
            rows = [x for x in track if start <= x[0] < end]
            if not any(v for _, v in rows):
                continue
            if len(character.compact(rows)) > character.MAX_KEYS:
                raise character.KeyOverflow(f'{part["id"]} opacity needs too many keys')
            part = {**part, 'opacity': rows}
        parts.append(part)
    with_set = direction.get('environment', True)            # False: the character alone (e.g. over footage)
    layers = [{**l, 'frames': [start, end], 'position': [[start, l.get('position', [[0, [0, 0]]])[0][1]]]}
              for l in st.get('env', [])] if with_set else []
    props = st.get('props', {}) if with_set else {k: v for k, v in st.get('props', {}).items()
                                                   if k in direction.get('props', {})}
    held = {p['grip']['joint'] for p in props.values() if p.get('grip')}
    joints = {j: [solve(rig, direction, f)[0][j][:2] for f in range(*span)] for j in held} if held else None
    for l in prop_layers(props, direction.get('props', {}), tuple(span), joints):
        l = {**l, 'frames': [start, end], 'easing': {'position': 'linear'}}
        l['position'] = character.reduce_keys(_clip_keys(l['position'], start, end, 'linear'),
                                              (character.POS_TOL / W, character.POS_TOL / H))
        l['opacity'] = character.compact(_clip_keys(l['opacity'], start, end, 'smoothstep'))
        if any(len(l[k]) > character.MAX_KEYS for k in ('position', 'opacity')):
            raise character.KeyOverflow(f'prop {l["id"]} needs too many keys')
        if any(v for _, v in l['opacity']):
            layers.append(l)
    shell = {'schemaVersion': 2, 'profile': 'cinematic-v1', 'sceneId': 'performance', 'seed': 1, 'fps': [30, 1],
             'canvas': [W, H], 'frames': [start, end], 'intent': 'performance', 'fallback': 'hold-job',
             'rights': {'assets': [{'id': l['asset'], 'sha256': cast['records'][l['asset']]['sha256']}
                                   for l in layers]}, 'layers': layers}
    compiled = character.compile_shot(shell, {**pack, 'parts': parts}, cast['records'], samples, rig=rig)
    camera = None
    if 'camera' in direction:
        cam = camera_tracks(direction['camera'], (start, end))
        camera = {k: character.reduce_keys(v, (1e-4, 1e-4) if k == 'position' else (1e-4,)) if k != 'easing' else v
                  for k, v in cam.items()}
        if any(len(camera[k]) > character.MAX_KEYS for k in ('position', 'zoom')):
            raise character.KeyOverflow('camera needs more keys than one shot carries')
    sounds = [dict(x) for x in direction.get('sounds', []) if start <= x['frame'] < end]
    return compiled['layers'], compiled['rights']['assets'], camera, sounds


def segments(cast, direction, whole, span=None, max_len=character.MAX_SHOT):
    """Contiguous sub-spans of `span` (default: the whole performance): from each start, the LONGEST prefix
    (<= max_len frames) whose tracks fit one shot (binary search). Boundaries are invisible: every sub-span samples
    the same global solve. Typical: the whole span if it fits, else ~60-120 frame pieces where motion is dense."""
    a, b = span or whole

    def fits(x, y):
        try:
            performance_layers(cast, direction, whole, x, y)
            return True
        except character.KeyOverflow:
            return False
    out, x = [], a
    while x < b:
        hi = min(b, x + max_len)
        if fits(x, hi):
            y = hi
        else:
            lo, y = x + 1, x + 1                      # a single frame always fits
            while lo <= hi - 1:
                mid = (lo + hi) // 2
                if fits(x, mid):
                    y, lo = mid, mid + 1
                else:
                    hi = mid
        out.append((x, y))
        x = y
    return out


def compile_performance(spans, pack, records, rig, direction, *, env, props, channels, base):
    """Standalone performance (character experiments): one continuous performance -> cinematic-v1 scenes over the
    given contiguous spans (each <= 180 frames; split further only if a track needs it).
    Direction keys: root, angles, gait, contacts, face, camera, props, sounds."""
    start, end = spans[0][0], spans[-1][1]
    if any(a[1] != b[0] for a, b in zip(spans, spans[1:])) or any(not 1 <= b - a <= character.MAX_SHOT for a, b in spans):
        raise ValueError(f'spans must be contiguous, each 1-{character.MAX_SHOT} frames')
    check_direction(rig, direction, (start, end))
    channel_opacity(channels, direction.get('face', {}), (start, end))
    for snd in direction.get('sounds', []):
        if snd['kind'] not in SOUND_KINDS or not start <= snd['frame'] < end:
            raise ValueError(f'sound {snd} not allowed')
    cast = {'rig': rig, 'pack': {**pack, 'channels': channels}, 'set': {'env': env, 'props': props},
            'records': records, 'channels': channels}
    out = []
    for span in spans:
        for a, b in segments(cast, direction, (start, end), span):
            layers, refs, camera, sounds = performance_layers(cast, direction, (start, end), a, b)
            out.append({**base, 'sceneId': f"{base['sceneId']}-{a:04d}", 'frames': [a, b], 'layers': layers,
                        'rights': {'assets': refs}, 'camera': camera or {}, 'sound': sounds})
    return out
