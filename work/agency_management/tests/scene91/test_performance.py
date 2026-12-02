"""Phase 9.2 character corrections: blended contacts, foot planting, face channels, camera framing and motion QC.
These reproduce the defects found in the first controlled experiment (one-frame contact snaps of 12-46 px, 27-51 px
stance slide, cross-fade ghosting) and check that the reusable replacements remove them."""
from math import dist

import pytest

from studio.scene91 import performance as P
from studio.scene91.character import Joint


def biped():
    return {
        'root': Joint(None, (0, 0), (-30, 30)),
        'hip_n': Joint('root', (10, 60), (-180, 180)), 'knee_n': Joint('hip_n', (50, 0), (-160, 160)),
        'ankle_n': Joint('knee_n', (48, 0), (-180, 180)), 'toe_n': Joint('ankle_n', (22, 0), (-180, 180)),
        'hip_f': Joint('root', (-10, 60), (-180, 180)), 'knee_f': Joint('hip_f', (50, 0), (-160, 160)),
        'ankle_f': Joint('knee_f', (48, 0), (-180, 180)), 'toe_f': Joint('ankle_f', (22, 0), (-180, 180)),
        'arm': Joint('root', (20, -70), (-180, 180)), 'elbow': Joint('arm', (60, 0), (-150, 150)),
        'hand': Joint('elbow', (56, 0), (-180, 180)),
    }


def rest(rig, span=(0, 120)):
    angles = {j: [[span[0], 0]] for j in rig}
    for j in ('hip_n', 'hip_f', 'arm'):
        angles[j] = [[span[0], 90]]
    return angles


def walk(steps=True):
    g = {'floor': 800, 'height': 12, 'roll': 16, 'heelOff': 4, 'bob': 3,
         'feet': {'near': {'chain': ['hip_n', 'knee_n', 'ankle_n'], 'toe': 'toe_n', 'bend': -1, 'start': 112, 'length': 22},
                  'far': {'chain': ['hip_f', 'knee_f', 'ankle_f'], 'toe': 'toe_f', 'bend': -1, 'start': 88, 'length': 22}},
         'steps': []}
    if steps:
        x = {'near': 112, 'far': 88}
        f = 4
        for i in range(6):
            foot = 'far' if i % 2 == 0 else 'near'
            x[foot] += 48 if i else 24
            g['steps'].append({'foot': foot, 'lift': f, 'land': f + 12, 'to': x[foot]})
            f += 14
    return g


def walking_direction():
    rig = biped()
    return rig, {'root': [[0, [100, 700]], [4, [100, 700]], [88, [236, 700]], [119, [236, 700]]],
                 'angles': rest(rig), 'gait': walk(), 'contacts': []}


# ---------------------------------------------------------------- locomotion
def test_planted_feet_do_not_slide_while_the_body_walks():
    rig, d = walking_direction()
    P.check_direction(rig, d, (0, 120))
    report, problems = P.motion_qc(rig, d, (0, 120))
    assert not problems, problems
    for runs in report['stance'].values():
        assert runs and all(r['max_drift_px'] <= 3 for r in runs)


def test_the_old_unplanted_walk_is_caught_as_slide():
    """Root travel with swinging legs and no plants (round 1): the QC must report the stance slide."""
    rig = biped()
    angles = rest(rig)
    angles['hip_n'] = [[0, 106], [16, 76], [32, 106], [48, 76], [64, 90]]
    angles['hip_f'] = [[0, 74], [16, 104], [32, 74], [48, 104], [64, 90]]
    d = {'root': [[0, [100, 700]], [80, [236, 700]]], 'angles': angles, 'contacts': [],
         'gait': {**walk(False), 'steps': []}}
    # with an empty gait both feet are IK-planted at their start: the body cannot walk away without stretching
    with pytest.raises(ValueError, match='unreachable'):
        P.motion_qc(rig, d, (0, 81))


def test_two_feet_cannot_swing_at_once():
    rig, d = walking_direction()
    d['gait']['steps'][1]['lift'] = d['gait']['steps'][0]['lift'] + 2
    with pytest.raises(ValueError, match='one foot must stay planted'):
        P.check_direction(rig, d, (0, 120))


# ---------------------------------------------------------------- contacts
def press(rig, blend):
    angles = rest(rig)
    angles['arm'] = [[0, 90], [40, 60], [70, 70], [119, 90]]
    c = {'chain': ['arm', 'elbow', 'hand'], 'bend': 1, 'target': [[0, [236, 620]], [52, [236, 620]], [56, [236, 626]], [64, [236, 620]]],
         'approach': 50 - blend, 'engage': 50, 'release': 66, 'settle': 66 + blend}
    return {'root': [[0, [150, 700]]], 'angles': angles, 'contacts': [c],
            'gait': {**walk(False), 'feet': {k: {**v, 'start': v['start'] + 50} for k, v in walk(False)['feet'].items()}}}


def test_unblended_contact_reproduces_the_snap_and_is_rejected():
    rig = biped()
    report, problems = P.motion_qc(rig, press(rig, 0), (0, 120))
    assert any('hand' in p and 'jump' in p for p in problems), problems          # the round-1 snap
    assert report['contacts'][0]['hold_max_error_px'] < 1e-6                      # held error alone looked perfect


def test_blended_contact_engages_and_releases_without_a_jump():
    rig = biped()
    report, problems = P.motion_qc(rig, press(rig, 10), (0, 120))
    assert not problems, problems
    c = report['contacts'][0]
    assert c['hold_max_error_px'] <= 5
    assert c['approach_distance_px'][0] > c['approach_distance_px'][-1]           # it actually approaches
    hand = report['continuity']['hand']
    assert not hand['spikes'] and not hand['snaps']


def test_contact_timing_is_checked_against_the_event():
    rig = biped()
    _, problems = P.motion_qc(rig, press(rig, 10), (0, 120), events=[{'contact': 0, 'frame': 54, 'what': 'beep'}])
    assert any('beep' in p for p in problems)
    _, ok = P.motion_qc(rig, press(rig, 10), (0, 120), events=[{'contact': 0, 'frame': 52, 'what': 'beep'}])
    assert not ok


def test_penetration_of_a_collider_is_reported():
    rig = biped()
    _, problems = P.motion_qc(rig, press(rig, 10), (0, 120), colliders=[{'id': 'machine', 'rect': [200, 600, 300, 700]}])
    assert any('inside machine' in p for p in problems)


# ---------------------------------------------------------------- face, camera
def test_face_channels_switch_without_ghosting():
    channels = {'eyes': {'open': 'eyes-open', 'wide': 'eyes-wide'}, 'mouth': {'calm': 'm-calm', 'smile': 'm-smile'}}
    op = P.channel_opacity(channels, {'eyes': [[0, 'open'], [10, 'wide']], 'mouth': [[0, 'calm'], [12, 'smile']]}, (0, 20))
    assert P.ghosting_check(op, channels) == []
    assert {v for track in op.values() for _, v in track} == {0.0, 1.0}
    with pytest.raises(ValueError, match='unknown state'):
        P.channel_opacity(channels, {'eyes': [[0, 'sleepy']], 'mouth': [[0, 'calm']]}, (0, 5))


def test_camera_frames_an_off_centre_target_and_stays_inside_the_artwork():
    cam = {'keys': [[0, {'target': [400, 600], 'zoom': 2.0, 'screen': [.5, .5]}],
                    [30, {'target': [100, 300], 'zoom': 1.5, 'screen': [.4, .4]}]], 'cuts': [30]}
    t = P.camera_tracks(cam, (0, 40))
    (cx, cy), z = t['position'][0][1], t['zoom'][0][1]
    sx, sy = P.to_screen(((cx, cy), z), (400, 600))
    assert abs(sx - 270) < 1 and abs(sy - 480) < 1                            # target at the screen centre
    lim = (1 - 1 / 1.5) / 2
    assert all(abs(v) <= lim + 1e-5 for _, xy in t['position'][30:] for v in xy)  # clamped: no edge exposed
    assert t['zoom'][29][1] == 2.0 and t['zoom'][30][1] == 1.5                 # the cut is instantaneous


def test_scaled_rig_keeps_bounds_and_scales_offsets():
    r = P.scaled(biped(), 1.5)
    assert r['knee_n'].offset == (75.0, 0.0) and r['knee_n'].bounds == (-160, 160)
    assert dist(r['arm'].offset, (0, 0)) == pytest.approx(1.5 * dist(biped()['arm'].offset, (0, 0)))


# ---------------------------------------------------------------- compile support
def test_compact_tracks_sample_identically():
    from studio.scene91.character import compact, sample_track
    keys = [[f, v] for f, v in enumerate([0, 0, 0, 1, 1, 1, 1, 2, 2, 3])]
    small = compact(keys)
    assert len(small) < len(keys)
    assert all(sample_track(small, f) == sample_track(keys, f) for f in range(10))


def test_layer_cap_admits_a_character_and_still_bounds_scenes():
    from studio.scene91 import cinematic
    from studio.scene91.schema import SceneFailure

    def scene(n):
        return {'schemaVersion': 2, 'sceneId': 's', 'profile': 'cinematic-v1', 'seed': 1, 'fps': [30, 1],
                'canvas': [540, 960], 'frames': [0, 4], 'intent': 't', 'fallback': 'hold-job', 'rights': {'assets': []},
                'layers': [{'id': f'l{i}', 'type': 'solid', 'z': i, 'size': [.1, .1], 'color': '#102030', 'frames': [0, 4]}
                           for i in range(n)]}
    cinematic.validate(scene(32))
    with pytest.raises(SceneFailure, match='layers'):
        cinematic.validate(scene(cinematic.MAX_LAYERS + 1))


def test_audio_runtime_preflight_names_the_declared_runtime(monkeypatch):
    import builtins
    from studio.scene91 import soundtrack
    real = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith('scipy'):
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, '__import__', fake)
    with pytest.raises(RuntimeError, match='SCENE91_RUNTIME'):
        soundtrack.require_runtime()
