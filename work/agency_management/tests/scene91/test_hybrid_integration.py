"""Phase 9.2 hybrid integration: reusable casts, narration-anchored performances inside episode scenes, automatic
segmentation with continuity, and the generic director's validation, bounded revision and ledger."""
import json
from pathlib import Path

import pytest
from PIL import Image

from studio.scene91 import assets, character, director91, episode, performance as P
from studio.scene91.character import Joint

FONT = next((p for p in (Path(__file__).resolve().parents[3] / 'comic_pipeline' / 'fonts' / 'Anton-Regular.ttf',
                         Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')) if p.is_file()), None)
OK = {'status': 'cleared', 'basis': 'original', 'credit': 'test', 'evidence': 'made in the test'}
RIG = {'root': Joint(None, (0, 0), (-30, 30)), 'arm': Joint('root', (10, -60), (-180, 180)),
       'elbow': Joint('arm', (50, 0), (-150, 150)), 'hand': Joint('elbow', (45, 0), (-90, 90))}


def png(path, color, size=(40, 40)):
    Image.new('RGBA', size, color).save(path)
    return path


@pytest.fixture
def cast_dir(tmp_path):
    store = tmp_path / 'ws' / 'assets'
    (tmp_path / 'ws').mkdir()
    (tmp_path / 'ws' / '.scene91-isolated').touch()
    recs = {}
    for aid, col in (('body', (200, 60, 60, 255)), ('upper', (60, 200, 60, 255)), ('fore', (60, 60, 200, 255)),
                     ('mouth-a', (250, 250, 0, 255)), ('mouth-b', (0, 250, 250, 255)), ('wall', (30, 30, 30, 255)),
                     ('plate', (90, 90, 140, 255))):
        recs[aid] = assets.ingest_image(store, aid, png(tmp_path / f'{aid}.png', col), OK, {'file': aid},
                                        preserve_alpha=True)
    size = [80 / 540, 80 / 960]
    pack = {'version': 1, 'identity': 'tester', 'provenance': OK, 'channels': {'mouth': {'a': 'mouth-a', 'b': 'mouth-b'}},
            'parts': [{'id': p, 'asset': p, 'sha256': recs[p]['sha256'], 'joint': j, 'z': z, 'anchor': [.5, .5], 'size': size}
                      for p, j, z in (('body', 'root', 10), ('upper', 'arm', 11), ('fore', 'elbow', 12),
                                      ('mouth-a', 'root', 13), ('mouth-b', 'root', 14))]}
    folder = tmp_path / 'cast'
    folder.mkdir()
    (folder / 'pack.json').write_text(json.dumps(pack))
    (folder / 'rig.json').write_text(json.dumps({k: {'parent': v.parent, 'offset': v.offset, 'bounds': v.bounds} for k, v in RIG.items()}))
    (folder / 'set.json').write_text(json.dumps({'env': [{'id': 'wall', 'type': 'media', 'asset': 'wall', 'z': 0, 'size': [1, 1]}],
                                                 'props': {}, 'colliders': [], 'asset_digests': {'wall': recs['wall']['sha256']}}))
    return folder, store, recs


def wave(span=(0, 150), anchor=False, every=2):
    """An arm that keeps waving; every=2 is dense enough to need more keys than one 150-frame shot carries."""
    a, b = span
    arm = [[f, 60 + (25 if (f // every) % 2 else -25)] for f in range(a, b, every)]
    return {'root': [[a, [270, 600]], [b - 1, [300, 600]]], 'angles': {'root': [[a, 0]], 'arm': arm, 'elbow': [[a, -20]], 'hand': [[a, 0]]},
            'face': {'mouth': [[a, 'a'], ['L1:two' if anchor else a + 30, 'b']]}, 'contacts': []}


def test_cast_loads_with_verified_digests_and_rejects_tampering(cast_dir):
    folder, store, recs = cast_dir
    cast = P.load_cast(folder, store)
    assert set(cast['rig']) == set(RIG) and cast['channels'] == {'mouth': {'a': 'mouth-a', 'b': 'mouth-b'}}
    (store / 'upper' / 'image.png').write_bytes(b'tampered')
    with pytest.raises(PermissionError):
        P.load_cast(folder, store)


def test_cast_with_unpinned_set_asset_is_refused(cast_dir):
    folder, store, _ = cast_dir
    s = json.loads((folder / 'set.json').read_text())
    s['asset_digests'] = {}
    (folder / 'set.json').write_text(json.dumps(s))
    with pytest.raises(ValueError, match='no pinned digest'):
        P.load_cast(folder, store)


def test_segmentation_uses_the_longest_shots_and_stays_continuous(cast_dir):
    folder, store, _ = cast_dir
    cast = P.load_cast(folder, store)
    d = wave((0, 150))
    segs = P.segments(cast, d, (0, 150))
    assert segs[0][0] == 0 and segs[-1][1] == 150 and all(x[1] == y[0] for x, y in zip(segs, segs[1:]))
    assert 2 <= len(segs) <= 4                                 # split only as far as the motion needs
    short = {'root': [[0, [270, 600]]], 'angles': {'root': [[0, 0]], 'arm': [[0, 60], [100, 80]], 'elbow': [[0, -20]],
                                                   'hand': [[0, 0]]}, 'face': {'mouth': [[0, 'a']]}, 'contacts': []}
    assert P.segments(cast, short, (0, 150)) == [(0, 150)]   # smooth motion: one shot, no split
    # continuity: every boundary samples the same global solve (root carrier position, arm local rotation)
    for x, y in segs[1:]:
        layers, *_ = P.performance_layers(cast, d, (0, 150), x, y)
        body = next(l for l in layers if l['id'] == 'body')
        upper = next(l for l in layers if l['id'] == 'upper')
        solved = P.solve(cast['rig'], d, x)[0]
        assert abs(body['position'][0][1][0] * 540 - solved['root'][0]) < .3
        assert upper['parent'] == 'body' and abs(upper['rotation'][0][1] - (solved['arm'][2] - solved['root'][2])) < .2


def test_parented_parts_have_constant_bone_offsets(cast_dir):
    folder, store, _ = cast_dir
    cast = P.load_cast(folder, store)
    layers, *_ = P.performance_layers(cast, wave((0, 60)), (0, 60), 0, 60)
    fore = next(l for l in layers if l['id'] == 'fore')
    assert fore['parent'] == 'upper' and fore['position'] == [[0, [round(50 / 540, 6), 0.0]]]
    mouth = [l for l in layers if l['id'].startswith('mouth')]
    assert all(m['parent'] == 'body' for m in mouth)


def timing():
    t = {'total_frames': 150, 'lines': [{'id': 'L1', 'text': 'one two three', 'start_frame': 0, 'end_frame': 140}]}
    w = [{'word': x, 'start': i * 1.5, 'end': i * 1.5 + 1.0, 'p': .9} for i, x in enumerate(('one', 'two', 'three'))]
    return t, w


def episode_plan(scene_extra=None, layers=None):
    return {'lines': [{'id': 'L1', 'text': 'one two three'}], 'assets': [], 'music': [], 'mix': {},
            'scenes': [{'id': 'a', 'span': [0, 150], 'intent': 'test', **(scene_extra or {}),
                        'layers': layers or [{'id': 'plate', 'type': 'media', 'asset': 'plate', 'z': 1, 'size': [1, 1],
                                              'position': [['s', [0, 0]], ['e', [0, .01]]]}]}]}


def test_performance_inside_an_episode_scene_resolves_anchors_and_splits_invisibly(cast_dir):
    folder, store, recs = cast_dir
    cast = P.load_cast(folder, store)
    t, w = timing()
    plan = episode_plan({'performance': {'cast': 'cast', 'direction': {**wave((0, 150), anchor=True), 'environment': False}}})
    recs = assets.verify(store, [{'id': 'plate', 'sha256': recs['plate']['sha256']}])
    out = episode.compile_scenes(plan, t, w, recs, {'cast': cast})
    assert len(out) >= 2 and out[0]['frames'][0] == 0 and out[-1]['frames'][1] == 150
    assert all(a['frames'][1] == b['frames'][0] for a, b in zip(out, out[1:]))
    assert all(any(l['id'] == 'plate' for l in s['layers']) for s in out)                  # footage carried into each piece
    assert not any(l['id'] == 'wall' for s in out for l in s['layers'])                    # environment: false
    mouth_b = [l for s in out for l in s['layers'] if l['id'] == 'mouth-b']
    assert mouth_b and min(s['frames'][0] for s in out if any(l['id'] == 'mouth-b' for l in s['layers'])) <= 45
    first_b = next(f for s in out for l in s['layers'] if l['id'] == 'mouth-b' for f, v in l['opacity'] if v > 0)
    assert first_b == 45                                       # 'L1:two' = 1.5 s = frame 45


def test_clipping_a_layer_keeps_its_motion_and_video_offset():
    layer = {'id': 'v', 'type': 'media', 'asset': 'x', 'z': 1, 'frames': [0, 100], 'sourceStart': 10,
             'position': [[0, [0, 0]], [99, [0, .99]]], 'easing': {'position': 'linear'}}
    c = episode._clip_layer(layer, 50, 100)
    assert c['frames'] == [50, 100] and c['sourceStart'] == 60 and c['position'][0] == [50, [0.0, 0.5]]
    assert episode._clip_layer(layer, 100, 120) is None


@pytest.mark.skipif(FONT is None, reason='needs a TrueType font')
def test_director_validation_rejects_bad_plans_and_accepts_a_valid_one(cast_dir, tmp_path):
    folder, store, recs = cast_dir
    cast = P.load_cast(folder, store)
    assets.register_font(store, 'font', FONT, {**OK, 'basis': 'font-licence'}, {'file': str(FONT)})
    fid = json.loads((store / 'font' / 'asset.json').read_text())['sha256']
    records = assets.verify(store, [{'id': 'plate', 'sha256': recs['plate']['sha256']}, {'id': 'font', 'sha256': fid}])
    t, w = timing()
    check = director91.validator(episode_plan(), t, w, records, {'cast': cast}, {}, 'font', 'ILLUSTRATION')
    good = {'scenes': [{'id': 'a', 'span': [0, 80], 'intent': 'x', 'layers': [
        {'id': 'plate', 'type': 'media', 'asset': 'plate', 'z': 1, 'size': [1, 1], 'position': [['s', [0, 0]]]}]},
        {'id': 'b', 'span': [80, 150], 'intent': 'y', 'layers': [{'id': 'bg', 'type': 'solid', 'z': 0, 'size': [1, 1],
                                                                  'color': '#102030'}],
         'performance': {'cast': 'cast', 'direction': {**wave((80, 150)), 'environment': False}}}],
        'decisions': {'a': 'establish', 'b': 'explain'}, 'music': [{'from': 0, 'to': 150, 'chord': ['D3', 'A3'], 'bass': 'D2'}],
        'mix': {}}
    assert check(good) == []
    for broken, why in ((lambda c: c['scenes'][0]['layers'].append({'id': 'x', 'type': 'shader', 'z': 2}), 'type'),
                        (lambda c: c['scenes'][0]['layers'][0].update(asset='nope'), 'unknown asset'),
                        (lambda c: c['scenes'][0]['layers'][0].update(z=950), 'reserved'),
                        (lambda c: c['scenes'][1].update(span=[90, 150]), 'partition'),
                        (lambda c: c['scenes'][1]['performance'].update(cast='ghost'), 'known cast'),
                        (lambda c: c['music'][0].update(bass='H9'), 'music')):
        bad = json.loads(json.dumps(good))
        broken(bad)
        assert any(why in p for p in check(bad)), (why, check(bad))
    missing_motion = json.loads(json.dumps(good))
    direction = missing_motion['scenes'][1]['performance']['direction']
    del direction['root']
    missing_joint = next(iter(direction['angles']))
    del direction['angles'][missing_joint]
    errors = check(missing_motion)
    assert any('performance.direction.root' in problem for problem in errors)
    assert any(f"missing {[missing_joint]}" in problem for problem in errors)

    duplicate = json.loads(json.dumps(good))
    duplicate['scenes'][0]['layers'].append({'id': 'extra', 'type': 'captions', 'z': 2})
    assert any('type must' in problem for problem in check(duplicate))
    prepared = director91._prepare(good, {}, 'font', 'ILLUSTRATION')
    compiled = episode.compile_scenes({**episode_plan(), **prepared}, t, w, records, {'cast': cast})
    captions = [l for sc in compiled for l in sc['layers'] if l['type'] == 'captions']
    assert captions and all(l['id'] == 'narration_captions' and l['anchor'][0] == .5 for l in captions)
    assert any(l['id'] == 'illustration_label' for l in prepared['scenes'][1]['layers'])        # deterministic disclosure
    assert not any(l['id'] == 'illustration_label' for l in prepared['scenes'][0]['layers'])


def test_recording_ledger_keeps_every_call():
    ledger = []
    ask = director91.recording(lambda text, **kw: {'ok': True}, ledger, 'initial')
    assert ask('PROMPT', tools=('Read',), effort='high') == {'ok': True}
    assert ledger[0]['stage'] == 'initial' and ledger[0]['prompt'] == 'PROMPT' and ledger[0]['options']['tools'] == ['Read']


def test_revision_may_only_replace_existing_scenes_once(monkeypatch):
    raw = {'scenes': [{'id': 'a', 'span': [0, 80]}, {'id': 'b', 'span': [80, 150]}], 'decisions': {'a': 'x', 'b': 'y'},
           'music': [], 'mix': {}}
    calls = []

    def fake_ask_json(prompt, check, **kw):
        calls.append(kw)
        assert check({'critique': {}, 'scenes': [{'id': 'a', 'span': [0, 90]}], 'decisions': {'a': 'z'}})  # span change
        assert check({'critique': {}, 'scenes': [{'id': 'c', 'span': [0, 80]}], 'decisions': {'c': 'z'}})  # new scene
        return {'critique': {'rhythm': 'slow'}, 'scenes': [{'id': 'a', 'span': [0, 80], 'layers': []}], 'decisions': {'a': 'tighter'}}
    monkeypatch.setattr(director91, 'ask_json', fake_ask_json)
    monkeypatch.setattr(director91, 'validator', lambda *a, **k: (lambda c: []))
    monkeypatch.setattr(director91, '_prepare', lambda c, *a: c)
    directed = {'direction_raw': raw, 'lines': []}
    out, ledger = director91.revise(directed, {'total_frames': 150, 'lines': []}, [], {'f': {'kind': 'font', 'rights': {}}},
                                    {}, {}, {'frames': []}, ask=lambda *a, **k: None)
    assert out['revision']['changed'] == ['a'] and out['direction_raw']['decisions']['a'] == 'tighter'
    assert calls[0]['tools'] == ('Read',) and calls[0]['tools_required'] is True
    assert ledger[-1]['stage'] == 'revision-accepted'


def test_normalization_only_wraps_unambiguous_static_values():
    c = {'scenes': [{'id': 'a', 'camera': {'zoom': 1.1}, 'layers': [
        {'id': 'm', 'position': [0.1, 0.2], 'opacity': [['s', 0], ['e', 1]], 'points': [[0, 0], [1, 1]], 'text': 'x'}]}]}
    log = []
    director91.normalize(c, log)
    layer = c['scenes'][0]['layers'][0]
    assert layer['position'] == [['s', [0.1, 0.2]]] and layer['opacity'] == [['s', 0], ['e', 1]]
    assert layer['points'] == [[0, 0], [1, 1]] and c['scenes'][0]['camera']['zoom'] == [['s', 1.1]]
    assert len(log) == 2


def test_director_normalizes_saved_effect_and_easing_shapes():
    plan = {'scenes': [None, {'id': 's02', 'layers': [
        {'id': 'ring', 'glow': 10, 'shadow': {'blur': 6, 'color': '#000000'},
         'zoom': [['s', 1], ['e', 1.25]], 'scale': [['s', .4], ['e', [1, 1]]], 'position': [.5, .5], 'easing': 'smoothstep'},
        {'id': 'conflicting', 'shadow': {'blur': 10, 'radius': 5}, 'easing': 'unknown'},
    ], 'camera': {'easing': 'linear'}}]}
    log = []
    director91.normalize(plan, log)
    scene = plan['scenes'][1]
    ring, conflict = scene['layers']
    assert ring['glow'] == {'radius': 10}
    assert ring['shadow'] == {'radius': 6, 'color': '#000000'}
    assert ring['easing'] == {'zoom': 'smoothstep', 'scale': 'smoothstep'}
    assert ring['scale'] == [['s', [.4, .4]], ['e', [1, 1]]]
    assert ring['position'] == [['s', [.5, .5]]]
    assert scene['camera']['easing'] == 'linear'
    assert conflict['shadow'] == {'blur': 10, 'radius': 5}
    assert conflict['easing'] == 'unknown'
    assert len(log) == 5


def test_director_advertises_renderer_text_bounds_and_valid_ids():
    from studio.scene91 import cinematic

    caps = director91.capabilities()
    text = caps['text_safe_area']
    assert tuple(text[k] for k in ('left', 'top', 'right', 'bottom')) == cinematic.SAFE_AREA
    assert text['minimum_headline_size'] == cinematic.HEADLINE
    assert cinematic.ID.pattern in caps['ids']
