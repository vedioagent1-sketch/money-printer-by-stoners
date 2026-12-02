from math import hypot

import pytest

from studio.scene91.character import Joint, fk, motion_at, order, two_bone


def rig():
    return {
        'root': Joint(None, (0, 0), (-90, 90)),
        'hip': Joint('root', (5, 0), (-180, 180)),
        'knee': Joint('hip', (30, 0), (-160, 160)),
        'foot': Joint('knee', (30, 0), (-180, 180)),
    }


def test_cycle_and_bad_bounds():
    with pytest.raises(ValueError, match='cyclic'):
        order({**rig(), 'hip': Joint('knee', (5, 0), (-180, 180))})
    with pytest.raises(ValueError, match='constraints'):
        order({**rig(), 'hip': Joint('root', (5, 0), (30, 10))})


def test_positive_and_negative_bend_and_unreachable():
    bounds = ((-180, 180), (-160, 160))
    assert two_bone((0, 0), (20, 20), 30, 30, 1, bounds)[1] > 0
    assert two_bone((0, 0), (20, 20), 30, 30, -1, bounds)[1] < 0
    with pytest.raises(ValueError, match='unreachable'):
        two_bone((0, 0), (100, 0), 30, 30, 1, bounds)


def test_fk_constraints_and_moving_root_with_planted_contact():
    r = rig()
    p = {name: 0 for name in r}
    assert fk(r, p, (0, 0))['foot'][:2] == (65, 0)
    with pytest.raises(ValueError, match='pose violates'):
        fk(r, {**p, 'knee': 170}, (0, 0))
    target = (40, 36)
    for x in range(20):
        position = motion_at(r, p, (x, 0), [('hip', 'knee', 'foot', target, 1)])['foot']
        assert hypot(position[0]-target[0], position[1]-target[1]) < 1e-10


def test_transparent_art_retains_alpha(tmp_path):
    from PIL import Image

    from studio.scene91.assets import ingest_image, verify
    from studio.scene91.cinematic import Media

    source = tmp_path / 'part.png'
    im = Image.new('RGBA', (4, 4), (100, 200, 210, 0))
    im.putpixel((2, 2), (100, 200, 210, 140))
    im.save(source)
    store = tmp_path / 'assets'
    record = ingest_image(store, 'part', source, {
        'status': 'cleared', 'basis': 'original', 'credit': 'fixture', 'evidence': 'drawn for test',
    }, {}, preserve_alpha=True)
    verified = verify(store, [{'id': 'part', 'sha256': record['sha256']}])['part']
    rendered = Media(verified, verified['path'], 0).frame(0)
    assert rendered.getpixel((2, 2))[3] == 140
    assert rendered.getpixel((0, 0))[3] == 0


def test_compiler_checks_identity_assets_and_ordinary_scene():
    from studio.scene91.character import compile_shot

    base = {
        'schemaVersion': 2, 'profile': 'cinematic-v1', 'sceneId': 'shot', 'seed': 1,
        'frames': [60, 62], 'fps': [30, 1], 'canvas': [540, 960], 'intent': 'fixture',
        'fallback': 'hold-job', 'rights': {'assets': []}, 'layers': [],
    }
    part = {'id': 'arm', 'asset': 'part', 'sha256': 'a'*64, 'joint': 'root',
            'anchor': [.5, .5], 'size': [.2, .2], 'z': 1}
    pack = {'version': 1, 'identity': 'test-character', 'provenance': 'fixture', 'parts': [part]}
    sample = [dict(root=(100, 110, 20)), dict(root=(100, 120, 30))]
    rec = {'id': 'part', 'sha256': 'a'*64, 'kind': 'image',
           'rights': {'status': 'cleared', 'basis': 'original', 'credit': 'test', 'evidence': 'fixture'}}
    result = compile_shot(base, pack, {'part': rec}, sample)
    assert result['layers'][0]['rotation'] == [[60, 20], [61, 30]]
    with pytest.raises(ValueError, match='missing or stale'):
        compile_shot(base, pack, {'part': {**rec, 'sha256': 'b'*64}}, sample)
    with pytest.raises(ValueError, match='missing or stale'):
        compile_shot(base, pack, {}, sample)
    with pytest.raises(PermissionError):
        compile_shot(base, pack, {'part': {**rec, 'rights': {}}}, sample)


def test_pose_and_contact_share_episode_frame_grid():
    from studio.scene91.character import compile_sequence

    def shot(name, a, b):
        return {
            'sceneId': name, 'frames': [a, b], 'schemaVersion': 2,
            'profile': 'cinematic-v1', 'seed': 1, 'fps': [30, 1], 'canvas': [540, 960],
            'intent': 'contact across cut', 'fallback': 'hold-job', 'rights': {'assets': []}, 'layers': [],
        }

    r = rig()
    scene_a, scene_b = shot('wide', 0, 10), shot('close', 10, 20)
    rec = {'id': 'part', 'sha256': 'a'*64, 'kind': 'image',
           'rights': {'status': 'cleared', 'basis': 'original', 'credit': 'test', 'evidence': 'fixture'}}
    pack = {'version': 1, 'identity': 'test-character', 'provenance': 'fixture',
            'parts': [{'id': 'foot', 'asset': 'part', 'sha256': rec['sha256'], 'joint': 'foot',
                       'anchor': [.5, .5], 'size': [.2, .2], 'z': 1}]}
    direction = {'root': [(0, (0, 0)), (19, (19, 0))],
                 'angles': {name: [(0, 0)] for name in r},
                 'contacts': [(0, 20, 'hip', 'knee', 'foot', (40, 36), 1)]}
    args = ([scene_a, scene_b], pack, {'part': rec}, r, direction)
    a, b = compile_sequence(*args)
    assert compile_sequence(*args) == [a, b]
    assert a['rights'] == b['rights']
    for item in (a, b):
        # positions are stored to 5 decimals of the canvas (<= 0.005 px) to keep scene files within budget
        assert all(hypot(p[0]*540-40, p[1]*960-36) < 0.01 for _, p in item['layers'][0]['position'])
    with pytest.raises(ValueError, match='not contiguous'):
        compile_sequence([scene_a, shot('bad-cut', 11, 20)], pack, {'part': rec}, r, direction)
