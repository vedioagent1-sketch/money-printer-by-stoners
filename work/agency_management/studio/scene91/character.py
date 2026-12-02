"""Deterministic 2D character motion compiler for the existing cinematic compositor."""
from dataclasses import dataclass
from math import acos, atan2, cos, degrees, hypot, isfinite, radians, sin

from . import assets, cinematic


@dataclass(frozen=True)
class Joint:
    parent: str | None
    offset: tuple[float, float]
    bounds: tuple[float, float]


def order(rig):
    pending = dict(rig)
    done = []
    if sum(j.parent is None for j in rig.values()) != 1:
        raise ValueError('expected one root joint')
    while pending:
        ready = [name for name, joint in pending.items() if joint.parent is None or joint.parent in done]
        if not ready:
            raise ValueError('cyclic rig or missing parent')
        for name in ready:
            joint = pending.pop(name)
            lo, hi = joint.bounds
            if not all(isfinite(v) for v in (*joint.offset, lo, hi)) or not -180 <= lo <= hi <= 180:
                raise ValueError('invalid joint constraints')
            done.append(name)
    return done


def rotate(vector, angle):
    x, y = vector
    a = radians(angle)
    return x*cos(a)-y*sin(a), x*sin(a)+y*cos(a)


def fk(rig, pose, root):
    if set(pose) != set(rig):
        raise ValueError('pose does not cover the rig')
    solved = {}
    for name in order(rig):
        joint = rig[name]
        angle = pose[name]
        if not joint.bounds[0] <= angle <= joint.bounds[1]:
            raise ValueError('pose violates joint constraints')
        px, py, parent_angle = solved[joint.parent] if joint.parent else (*root, 0)
        x, y = rotate(joint.offset, parent_angle)
        solved[name] = px+x, py+y, parent_angle+angle
    return solved


def two_bone(origin, target, first, second, bend, bounds, parent_angle=0):
    """Solve positive-X bone axes and return two local rotations in degrees."""
    if bend not in (-1, 1) or not all(isfinite(v) for v in (*origin, *target, first, second, parent_angle)):
        raise ValueError('invalid IK geometry')
    dx, dy = target[0]-origin[0], target[1]-origin[1]
    distance = hypot(dx, dy)
    if min(first, second, distance) <= 0 or not abs(first-second) <= distance <= first+second:
        raise ValueError('unreachable contact target')
    ratio = (distance**2-first**2-second**2)/(2*first*second)
    elbow = bend*acos(max(-1, min(1, ratio)))
    shoulder = degrees(atan2(dy, dx)-atan2(second*sin(elbow), first+second*cos(elbow)))
    shoulder = (shoulder-parent_angle+180) % 360-180
    angles = shoulder, degrees(elbow)
    if any(not lo <= angle <= hi for angle, (lo, hi) in zip(angles, bounds, strict=True)):
        raise ValueError('contact violates joint bounds')
    return angles


def motion_at(rig, pose, root, contacts):
    pose = dict(pose)
    for upper, lower, tip, target, bend in contacts:
        if rig[lower].parent != upper or rig[tip].parent != lower:
            raise ValueError('contact requires a contiguous two-bone chain')
        first, axis_a = rig[lower].offset
        second, axis_b = rig[tip].offset
        if axis_a or axis_b:
            raise ValueError('contact chain requires positive-X bind axes')
        solved = fk(rig, pose, root)
        parent = rig[upper].parent
        pose[upper], pose[lower] = two_bone(
            solved[upper][:2], target, first, second, bend,
            (rig[upper].bounds, rig[lower].bounds), solved[parent][2] if parent else 0,
        )
    return fk(rig, pose, root)


def compile_shot(scene, pack, records, samples, rig=None):
    """Add hashed character artwork to a normal scene without a new renderer type.

    Samples are global world-space FK transforms at consecutive scene frames. With `rig`, every part is PARENTED to
    the part carrying its parent joint (cinematic-v1 layer parents): a constant bone offset plus a local-rotation
    track, so joints are seam-exact by construction and tracks need few keys; only the root part moves in world
    space. Parts whose parent joint carries no part (or without `rig`) are placed in world space. Tracks are reduced
    to linear keys within POS_TOL/ROT_TOL; KeyOverflow asks the caller to split the shot.
    """
    start, end = scene['frames']
    if not 1 <= end-start <= MAX_SHOT or len(samples) != end-start:
        raise ValueError(f'expected consecutive samples for a 1-{MAX_SHOT} frame shot')
    if pack['version'] != 1 or not pack['identity'] or not pack['provenance']:
        raise ValueError('missing pack identity or provenance')
    if not pack['parts']:
        raise ValueError('missing character art')
    refs = {ref['id']: ref for ref in scene['rights']['assets']}
    layers = list(scene['layers'])
    carrier = {}
    for part in pack['parts']:                                # the always-visible part that represents each joint
        if 'opacity' not in part:
            carrier.setdefault(part['joint'], part['id'])
    for part in pack['parts']:
        aid = part['asset']
        record = records.get(aid)
        if not record or record.get('sha256') != part['sha256']:
            raise ValueError('missing or stale character art')
        problem = assets.rights_problem(record)
        if problem:
            raise PermissionError(problem)
        refs[aid] = {'id': aid, 'sha256': part['sha256']}
        joint = part['joint']
        layer = {
            'id': part['id'], 'type': 'media', 'asset': aid, 'z': part['z'],
            'frames': [start, end], 'anchor': part['anchor'], 'size': part['size'], 'fit': 'contain',
            'easing': {'position': 'linear', 'rotation': 'linear'},
        }
        own = carrier.get(joint)
        up = rig[joint].parent if rig else None
        if rig and own and own != part['id']:                 # a further part on the same joint (face, accessory)
            layer.update(parent=own, position=[[start, [0, 0]]], rotation=[[start, 0]])
        elif rig and up and carrier.get(up):
            ox, oy = rig[joint].offset
            ease, rot = best_keys([[f, round(s[joint][2] - s[up][2], 3)] for f, s in enumerate(samples, start)], (ROT_TOL,))
            layer.update(parent=carrier[up], position=[[start, [round(ox / 540, 6), round(oy / 960, 6)]]], rotation=rot)
            layer['easing']['rotation'] = ease
        else:
            pe, pos = best_keys([[f, [round(s[joint][0]/540, 5), round(s[joint][1]/960, 5)]]
                                 for f, s in enumerate(samples, start)], (POS_TOL/540, POS_TOL/960))
            re_, rot = best_keys([[f, round(s[joint][2], 3)] for f, s in enumerate(samples, start)], (ROT_TOL,))
            layer.update(position=pos, rotation=rot, easing={'position': pe, 'rotation': re_})
        for k in ('position', 'rotation'):
            if len(layer[k]) > MAX_KEYS:
                raise KeyOverflow(f'{part["id"]} {k} needs {len(layer[k])} keys in {start}-{end}')
        if 'opacity' in part:
            layer['opacity'] = compact(part['opacity'])
        layers.append(layer)
    result = {**scene, 'layers': layers, 'rights': {'assets': list(refs.values())}}
    cinematic.validate(result, records)
    return result


MAX_SHOT = 180          # the production scene limit (cinematic-v1 frames)
MAX_KEYS = 60           # cinematic-v1 keys per track
POS_TOL = 0.25          # px: linear key reduction may deviate this much from the exact per-frame solve
ROT_TOL = 0.1           # degrees per joint (~0.1 px at the end of a 60 px bone; chains add up)


class KeyOverflow(ValueError):
    """A shot's motion needs more than MAX_KEYS keys on some track: split the shot (no visible cut)."""


def best_keys(keys, tol):
    """(easing, keys): the smaller of a linear and a smoothstep reduction, both within `tol` of every frame."""
    lin, smo = reduce_keys(keys, tol), reduce_keys(keys, tol, ease='smoothstep')
    return ('smoothstep', smo) if len(smo) < len(lin) else ('linear', lin)


def reduce_keys(keys, tol, ease='linear'):
    """Fewest keys whose interpolation with `ease` (cinematic-v1: 'linear' or 'smoothstep') stays within `tol`
    (per component) of every per-frame key (Ramer-Douglas-Peucker on the frame grid). Endpoints are kept."""
    if len(keys) <= 2:
        return [list(k) for k in keys]
    shape = (lambda t: t) if ease == 'linear' else (lambda t: t * t * (3 - 2 * t))
    vec = lambda v: v if isinstance(v, (list, tuple)) else [v]                       # noqa: E731
    keep, stack = {0, len(keys) - 1}, [(0, len(keys) - 1)]
    while stack:
        i, j = stack.pop()
        (fa, va), (fb, vb) = keys[i], keys[j]
        worst, at = 0.0, None
        for k in range(i + 1, j):
            t = shape((keys[k][0] - fa) / (fb - fa))
            err = max(abs(x + (y - x) * t - z) / m for x, y, z, m in zip(vec(va), vec(vb), vec(keys[k][1]), tol))
            if err > worst:
                worst, at = err, k
        if worst > 1 and at is not None:
            keep.add(at)
            stack += [(i, at), (at, j)]
    return [list(keys[k]) for k in sorted(keep)]


def compact(keys):
    """Drop keys inside constant runs (a key equal to both neighbours). Exact under any easing: between two equal
    keys every easing returns that value, so the sampled track is unchanged; it only keeps scene files small."""
    if len(keys) <= 2:
        return [list(k) for k in keys]
    out = [list(keys[0])]
    for prev, cur, nxt in zip(keys, keys[1:], keys[2:]):
        if not (cur[1] == prev[1] == nxt[1]):
            out.append(list(cur))
    out.append(list(keys[-1]))
    return out


def sample_track(keys, frame):
    """Smoothly sample a scalar/vector track in the shared episode frame grid."""
    for (start, a), (end, b) in zip(keys, keys[1:]):
        if frame < end:
            t = (frame-start)/(end-start)
            t = t*t*(3-2*t)
            if isinstance(a, (tuple, list)):
                return tuple(x+(y-x)*t for x, y in zip(a, b, strict=True))
            return a+(b-a)*t
    return keys[-1][1]


def compile_sequence(scenes, pack, records, rig, direction, opacity_tracks=None):
    """Compile one continuous performance across a set of consecutive scene spans.

    Direction contains root/angle tracks and bounded contact intervals. It changes
    motion only. Asset identity, scenery, camera and sound remain separately owned.
    """
    if not scenes:
        raise ValueError('missing scene spans')
    opacity_tracks = opacity_tracks or {}
    if set(opacity_tracks) - {part['id'] for part in pack['parts']}:
        raise ValueError('opacity track refers to an unknown part')
    start = scenes[0]['frames'][0]
    end = scenes[-1]['frames'][1]
    if any(a['frames'][1] != b['frames'][0] for a, b in zip(scenes, scenes[1:])):
        raise ValueError('scene spans are not contiguous')
    order(rig)
    if set(direction) != {'root', 'angles', 'contacts'} or set(direction['angles']) != set(rig):
        raise ValueError('unexpected direction or missing joint track')
    for track in (direction['root'], *direction['angles'].values(), *opacity_tracks.values()):
        times = [frame for frame, _ in track]
        if not times or times != sorted(set(times)) or times[0] != start or times[-1] >= end:
            raise ValueError('invalid motion key times')
    for begin, finish, *_ in direction['contacts']:
        if not start <= begin < finish <= end:
            raise ValueError('contact falls outside episode')
    output = []
    for scene in scenes:
        samples = []
        for frame in range(*scene['frames']):
            contacts = [
                contact for begin, finish, *contact in direction['contacts'] if begin <= frame < finish
            ]
            joints = [name for contact in contacts for name in contact[:2]]
            if len(joints) != len(set(joints)):
                raise ValueError('simultaneous contacts modify the same joints')
            samples.append(motion_at(
                rig, {name: sample_track(track, frame) for name, track in direction['angles'].items()},
                sample_track(direction['root'], frame), contacts,
            ))
        part_set = []
        for part in pack['parts']:
            track = opacity_tracks.get(part['id'])
            if track:
                part = {**part, 'opacity': [[f, sample_track(track, f)] for f in range(*scene['frames'])]}
            part_set.append(part)
        output.append(compile_shot(scene, {**pack, 'parts': part_set}, records, samples))
    return output
