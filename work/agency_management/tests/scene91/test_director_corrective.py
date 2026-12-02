"""Phase 9.2 corrective (owner decision 1 Dec 2026): corrective retry that edits instead of regenerating, optional
face channels, held story props on an unchanged cast, valid animated contract examples, the visual development
spec and asset-requirement manifest, traceability statuses, advisory creative diagnostics, evidence stills and
procedural ring diagrams."""
# ruff: noqa: F811 - the cast_dir fixture is reused from test_hybrid_integration
import json
import subprocess

import pytest
from test_hybrid_integration import FONT, OK, cast_dir, png, timing, wave  # noqa: F401 - fixture reuse

from sections.common import AIOutputError
from studio.scene91 import assets, diagnostics, diagrams, director91, episode, visualdev
from studio.scene91 import performance as P

BRIEF = {'channel': 'test channel', 'objective': 'tell it', 'acceptance': {'x': 'y'}}


# ------------------------------------------------------------------------------------------- face channels
def test_unkeyed_face_channel_holds_its_rest_state_and_unknown_channels_fail():
    channels = {'eyes': {'open': 'eyes-open', 'wide': 'eyes-wide'}, 'mouth': {'calm': 'm-calm', 'smile': 'm-smile'}}
    op = P.channel_opacity(channels, {'mouth': [[0, 'smile']]}, (0, 10))
    assert all(v == 1.0 for _, v in op['eyes-open']) and all(v == 0.0 for _, v in op['eyes-wide'])
    assert P.ghosting_check(op, channels) == []
    op = P.channel_opacity(channels, {}, (0, 5))                       # no face at all: every channel at rest
    assert op['m-calm'][0][1] == 1.0 and op['eyes-open'][0][1] == 1.0
    with pytest.raises(ValueError, match='not in the cast'):
        P.channel_opacity(channels, {'nose': [[0, 'x']]}, (0, 5))


def test_director_documents_face_channels_as_optional_matching_the_implementation():
    text = director91.capabilities()['performance']
    assert 'optional' in text and 'rest state' in text


# ------------------------------------------------------------------------------------------- held props
def test_a_held_prop_follows_the_gripping_joint_and_rests_elsewhere():
    props = {'sheet': {'z': 5, 'size': [.1, .1], 'at': [100, 200], 'states': {'rest': 'paper', 'held': 'paper'},
                       'grip': {'state': 'held', 'joint': 'hand', 'offset': [10, -20]}}}
    joints = {'hand': [(270 + f, 500) for f in range(20)]}
    layers = P.prop_layers(props, {'sheet': {'state': [[0, 'rest'], [10, 'held']]}}, (0, 20), joints)
    rest = next(l for l in layers if l['id'] == 'sheet-rest')
    held = next(l for l in layers if l['id'] == 'sheet-held')
    assert rest['position'] == [[0, [100 / 540, 200 / 960]]]
    assert held['position'][15] == [15, [round((285 + 10) / 540, 5), round((500 - 20) / 960, 5)]]
    assert [v for _, v in held['opacity']][:10] == [0.0] * 10 and held['opacity'][10][1] == 1.0
    with pytest.raises(ValueError, match='not solved'):
        P.prop_layers(props, {'sheet': {'state': [[0, 'held']]}}, (0, 5), None)


def test_episode_props_join_an_unchanged_cast_with_pinned_digests(cast_dir, tmp_path):
    folder, store, recs = cast_dir
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    extra = tmp_path / 'episode_props.json'
    extra.write_text(json.dumps({'props': {'sheet': {'z': 15, 'size': [.1, .1], 'at': [200, 500],
                                                     'states': {'rest': 'plate', 'held': 'plate'},
                                                     'grip': {'state': 'held', 'joint': 'hand', 'offset': [0, 0]}}},
                                 'asset_digests': {'plate': recs['plate']['sha256']}}))
    cast = P.load_cast(folder, store, episode_props=extra)
    assert 'sheet' in cast['set']['props'] and {f.name: f.read_bytes() for f in folder.iterdir()} == before
    assert director91.cast_inventory({'c': cast})['c']['props']['sheet']['held_by'] == 'hand'
    extra.write_text(json.dumps({'props': {'sheet': {'z': 15, 'size': [.1, .1], 'at': [0, 0],
                                                     'states': {'rest': 'plate'}}}, 'asset_digests': {'plate': '0' * 64}}))
    with pytest.raises((ValueError, RuntimeError, PermissionError)):
        P.load_cast(folder, store, episode_props=extra)              # wrong digest
    extra.write_text(json.dumps({'props': {'sheet': {'z': 1, 'size': [.1, .1], 'at': [0, 0], 'states': {'rest': 'plate'},
                                                     'grip': {'state': 'held', 'joint': 'tail'}}},
                                 'asset_digests': {'plate': recs['plate']['sha256']}}))
    with pytest.raises(ValueError, match='grip'):
        P.load_cast(folder, store, episode_props=extra)


def test_a_held_prop_compiles_inside_a_performance(cast_dir, tmp_path):
    folder, store, recs = cast_dir
    extra = tmp_path / 'episode_props.json'
    extra.write_text(json.dumps({'props': {'sheet': {'z': 15, 'size': [.1, .1], 'at': [200, 500],
                                                     'states': {'rest': 'plate', 'held': 'plate'},
                                                     'grip': {'state': 'held', 'joint': 'hand', 'offset': [5, -5]}}},
                                 'asset_digests': {'plate': recs['plate']['sha256']}}))
    cast = P.load_cast(folder, store, episode_props=extra)
    direction = {**wave((0, 60), every=20), 'environment': False, 'props': {'sheet': {'state': [[0, 'rest'], [20, 'held']]}}}
    del direction['face']                                             # optional
    layers, *_ = P.performance_layers(cast, direction, (0, 60), 0, 60)
    held = next(l for l in layers if l['id'] == 'sheet-held')
    hand = [P.solve(cast['rig'], direction, f)[0]['hand'] for f in (30, 59)]
    assert len(held['position']) > 1 and (hand[0][0] != hand[1][0] or hand[0][1] != hand[1][1])


# ------------------------------------------------------------------------------------------- corrective retry
def _plan():
    return {'scenes': [{'id': 'a', 'span': [0, 80], 'intent': 'open', 'layers': [{'id': 'x', 'z': 1}]},
                       {'id': 'b', 'span': [80, 150], 'intent': 'explain', 'layers': [{'id': 'y', 'z': 2}]},
                       {'id': 'c', 'span': [150, 200], 'intent': 'payoff', 'layers': [{'id': 'z', 'z': 3}]}],
            'decisions': {'a': 'A', 'b': 'B', 'c': 'C'}, 'music': [{'cue': 1}], 'mix': {},
            'development': {'L1': {'understand': 'u'}}}


def test_corrective_retry_edits_only_the_failing_scene_and_keeps_everything_else():
    calls = []
    original = _plan()
    fixed_b = {'id': 'b', 'span': [80, 150], 'intent': 'explain', 'layers': [{'id': 'y', 'z': 4}]}

    def ask(text, **kw):
        calls.append(text)
        return json.loads(json.dumps(original)) if len(calls) == 1 else {'scenes': [fixed_b], 'decisions': {'b': 'B2'}}

    def check(c):
        return [] if c['scenes'][1]['layers'][0]['z'] == 4 else ['b/y: z must be 4']
    ledger = []
    out, info = director91.correcting_call('PROMPT', check, ask, brief=BRIEF, rules={'caps': 1}, ledger=ledger,
                                           stage='initial')
    assert info['changed_scenes'] == ['b']
    assert out['scenes'][0] == original['scenes'][0] and out['scenes'][2] == original['scenes'][2]   # byte-identical
    assert out['decisions'] == {'a': 'A', 'b': 'B2', 'c': 'C'} and out['music'] == original['music']
    assert out['development'] == original['development']
    second = calls[1]
    assert 'SMALLEST correction' in second and 'b/y: z must be 4' in second
    assert json.dumps(BRIEF, ensure_ascii=False) in second and json.dumps(original, ensure_ascii=False) in second
    assert ledger[-1]['preserved_scenes'] == ['a', 'c']


@pytest.mark.parametrize('fix, why', [
    ({'scenes': [{'id': 'a', 'span': [0, 80], 'intent': 'rewritten', 'layers': []}]}, 'has no error'),
    ({'scenes': [{'id': 'b', 'span': [80, 140], 'layers': []}]}, 'keep its span'),
    ({'scenes': [{'id': 'new', 'span': [0, 80]}]}, 'unknown scene'),
    ({'scenes': [], 'music': []}, 'music has no error'),
    ({'scenes': [], 'brief': {}}, 'return only'),
])
def test_corrective_retry_refuses_to_regenerate_or_touch_unaffected_parts(fix, why):
    original = _plan()
    answers = iter([json.loads(json.dumps(original)), fix])
    ledger = []
    with pytest.raises(AIOutputError, match=why):
        director91.correcting_call('P', lambda c: ['b/y: wrong'], lambda t, **k: next(answers), brief=BRIEF,
                                   rules={}, ledger=ledger, stage='initial')


def test_a_still_invalid_correction_is_rejected_after_one_edit():
    original = _plan()
    answers = iter([json.loads(json.dumps(original)), {'scenes': [original['scenes'][1]]}])
    with pytest.raises(AIOutputError, match='after one corrective edit'):
        director91.correcting_call('P', lambda c: ['b: still broken'], lambda t, **k: next(answers), brief=BRIEF,
                                   rules={}, ledger=[], stage='initial')


def test_validator_attributes_compile_failures_to_their_scene(cast_dir):
    folder, store, recs = cast_dir
    cast = P.load_cast(folder, store)
    assets.register_font(store, 'font', FONT, {**OK, 'basis': 'font-licence'}, {'file': str(FONT)})
    fid = json.loads((store / 'font' / 'asset.json').read_text())['sha256']
    records = assets.verify(store, [{'id': 'plate', 'sha256': recs['plate']['sha256']}, {'id': 'font', 'sha256': fid}])
    t, w = timing()
    plan = {'lines': [{'id': 'L1', 'text': 'one two three'}], 'assets': []}
    check = director91.validator(plan, t, w, records, {'cast': cast}, {}, 'font', 'ILLUSTRATION', development=True,
                                 asset_ids={'plate'})
    dev = {'L1': {f: ([] if f in ('props', 'missing_assets', 'artwork', 'evidence') else 'x')
                  for f in visualdev.BEAT_FIELDS}}
    good = {'development': dev,
            'scenes': [{'id': 'a', 'span': [0, 80], 'intent': 'x', 'layers': [
                {'id': 'plate', 'type': 'media', 'asset': 'plate', 'z': 1, 'size': [1, 1], 'position': [['s', [0, 0]]]}]},
                {'id': 'b', 'span': [80, 150], 'intent': 'y', 'layers': [
                    {'id': 'bg', 'type': 'solid', 'z': 0, 'size': [1, 1], 'color': '#102030'}]}],
            'decisions': {'a': 'x', 'b': 'y'}, 'music': [{'from': 0, 'to': 150, 'chord': ['D3'], 'bass': 'D2'}],
            'mix': {}}
    assert check(good) == []
    bad = json.loads(json.dumps(good))
    bad['scenes'][1]['layers'][0]['position'] = [['s', [0, 0]], [200, [0, 0]]]      # key outside the span
    problems = check(bad)
    assert problems and all(p.startswith('b: cannot compile') for p in problems)
    assert director91.scenes_named(problems, {'a', 'b'}) == {'b'}
    nodev = {k: v for k, v in good.items() if k != 'development'}
    assert any('development' in p for p in check(nodev))
    thin = json.loads(json.dumps(good))
    del thin['development']['L1']['emotion']
    assert any("missing ['emotion']" in p for p in check(thin))


# ------------------------------------------------------------------------------------------- contract examples
def test_every_contract_example_is_valid_and_states_its_purpose(cast_dir):
    _, store, recs = cast_dir
    assets.register_font(store, 'font', FONT, {**OK, 'basis': 'font-licence'}, {'file': str(FONT)})
    fid = json.loads((store / 'font' / 'asset.json').read_text())['sha256']
    records = assets.verify(store, [{'id': 'plate', 'sha256': recs['plate']['sha256']},
                                    {'id': 'wall', 'sha256': recs['wall']['sha256']}, {'id': 'font', 'sha256': fid}])
    swap = {'STILL_ASSET_ID': 'plate', 'ENVIRONMENT_ASSET_ID': 'wall', 'FOREGROUND_ASSET_ID': 'wall',
            'FONT_ASSET_ID': 'font'}
    ex = director91.capabilities()['examples']
    assert set(ex) == {'animated_composition', 'layered_environment', 'character_acting', 'object_interaction',
                       'foreground_background', 'motivated_camera', 'integrated_graphics', 'footage_annotation',
                       'visual_metaphor', 'narrative_payoff'}
    assert all(e['purpose'] for e in ex.values())
    t, w = timing()
    scenes = []
    for name, e in ex.items():
        layers = e.get('layers') or ([e['layer']] if 'layer' in e else [])
        if not layers and 'camera' not in e:
            continue
        text = json.dumps(layers or [{'id': 'bg', 'type': 'solid', 'z': 0, 'size': [1, 1], 'color': '#000000'}])
        for k, v in swap.items():
            text = text.replace(k, v)
        scenes.append({'id': name, 'span': [0, 140], 'intent': e['purpose'], 'layers': json.loads(text),
                       **({'camera': e['camera']} if 'camera' in e else {})})
    for sc in scenes:
        plan = {'lines': [{'id': 'L1', 'text': 'one two three'}], 'assets': [], 'scenes': [sc]}
        out = episode.compile_scenes(plan, t, w, records)
        assert out and out[0]['sceneId'] == sc['id']
        moving = [l for l in out[0]['layers'] if any(isinstance(l.get(k), list) and len(l[k]) > 1 for k in
                                                     ('position', 'scale', 'zoom', 'progress', 'reveal'))]
        assert moving or out[0].get('camera'), f'{sc["id"]}: example shows no purposeful motion'
    frag = ex['character_acting']['direction_fragment']
    assert set(frag) <= {'root', 'angles', 'gait', 'contacts', 'face', 'camera', 'props', 'sounds'}
    assert 'PROP_ID' in ex['object_interaction']['direction_fragment']['props']


def test_prompt_no_longer_rewards_simplicity():
    import inspect
    src = inspect.getsource(director91.direct)
    assert 'simple supported layers' not in src and 'seven to nine' not in src
    assert 'never imitate missing artwork with plain shapes' in src and '"stillness"' in src


# ------------------------------------------------------------------------------------------- visual development
MANIFEST = {'assets': [
    {'id': 'still', 'role': 'evidence', 'class': 'acquirable', 'asset': 'plate', 'need': 'the real thing', 'beats': ['L1']},
    {'id': 'chart', 'role': 'diagram', 'class': 'procedural', 'asset': 'chart', 'method': 'gen', 'need': 'exact chart',
     'beats': ['L1']},
    {'id': 'town', 'role': 'environment', 'class': 'illustration', 'need': 'a painted town', 'beats': ['L1'],
     'essential': False},
    {'id': 'hero', 'role': 'character', 'class': 'available', 'cast': 'cast', 'need': 'the explainer', 'beats': ['L1']}]}


def test_asset_manifest_classifies_and_resolves_requirements(cast_dir):
    folder, store, recs = cast_dir
    cast = P.load_cast(folder, store)
    assert visualdev.manifest_problems(MANIFEST) == []
    assert any('class must be' in p for p in visualdev.manifest_problems({'assets': [
        {'id': 'x', 'role': 'prop', 'class': 'magic', 'need': 'n'}]}))
    assert any('method' in p for p in visualdev.manifest_problems({'assets': [
        {'id': 'x', 'role': 'diagram', 'class': 'procedural', 'asset': 'x', 'need': 'n'}]}))
    rows = {r['id']: r for r in visualdev.manifest_status(MANIFEST, {'plate': recs['plate']}, {'cast': cast})}
    assert rows['still']['status'] == 'ready' and rows['hero']['status'] == 'ready'
    assert rows['chart']['status'] == 'missing' and rows['town']['reason'] == 'requires original illustration'
    assert [r['id'] for r in visualdev.blocking(list(rows.values()))] == ['chart']


def test_trace_marks_omitted_unsupported_and_leaves_quality_to_review(cast_dir):
    _, _, recs = cast_dir
    rows = visualdev.manifest_status(MANIFEST, {'plate': recs['plate'], 'chart': recs['wall']}, {})
    t, _ = timing()
    dev = {'L1': {'understand': 'u', 'see': 's', 'emotion': 'e', 'artwork': ['chart'], 'evidence': ['still'],
                  'missing_assets': ['a painted town']}}
    compiled = [{'sceneId': 'a', 'frames': [0, 150], 'layers': [{'id': 'p', 'type': 'media', 'asset': 'plate'}]}]
    beat = visualdev.trace(t, dev, [{'id': 'a', 'span': [0, 150], 'intent': 'x'}], compiled, rows,
                           rendered={'a': 'strip.jpg'})[0]
    status = {r['requirement']: r['status'] for r in beat['requirements']}
    assert status['still'] == 'PENDING-REVIEW'            # present; quality is a review judgement, never automatic
    assert status['chart'] == 'OMITTED' and status['town'] == 'UNSUPPORTED' and status['a painted town'] == 'UNSUPPORTED'
    assert beat['rendered'] == ['strip.jpg'] and not any(r['status'] == 'PRESERVED' for r in beat['requirements'])
    dev['L1']['evidence'] = ['still', 'C1']
    perf = [{'id': 'a', 'span': [0, 150], 'intent': 'x', 'performance': {'cast': 'cast', 'direction': {}}}]
    hero = visualdev.manifest_status(MANIFEST, {'plate': recs['plate'], 'chart': recs['wall']}, {'cast': {'set': {}}})
    beat = visualdev.trace(t, dev, perf, compiled, hero, claims=['C1'])[0]
    status = {r['requirement']: r['status'] for r in beat['requirements']}
    assert status['C1'] == 'PENDING-REVIEW' and status['hero'] == 'PENDING-REVIEW'


# ------------------------------------------------------------------------------------------- diagnostics
def _scene(sid, span, layers, camera=None):
    return {'sceneId': sid, 'frames': span, 'layers': layers, 'camera': camera or {}}


def test_diagnostics_flag_static_sparse_unused_and_repetitive_but_respect_declared_stillness():
    slide = [{'id': 'bg', 'type': 'solid', 'z': 0, 'size': [1, 1], 'color': '#000000', 'position': [[0, [0, 0]]]},
             {'id': 't', 'type': 'text', 'text': 'HI', 'size': .03, 'position': [[0, [.5, .2]]], 'anchor': [.5, 0]}]
    moving = [{'id': 'm', 'type': 'media', 'asset': 'clip', 'size': [1, .9], 'position': [[0, [0, .05]]]}]
    compiled = [_scene('a', [0, 60], slide), _scene('b', [60, 120], slide), _scene('c', [120, 180], slide),
                _scene('d', [180, 240], moving)]
    directives = [{'id': 'a'}, {'id': 'b', 'stillness': 'a pause to read the answer'}, {'id': 'c'}, {'id': 'd'}]
    rec = {'clip': {'kind': 'video'}}
    out = diagnostics.diagnose(directives, compiled, rec)
    kinds = {(w['kind'], json.dumps(w['scene'])) for w in out['warnings']}
    assert ('static', '"a"') in kinds and ('sparse', '"a"') in kinds and ('unused-canvas', '"a"') in kinds
    assert ('repetitive', '["a", "b", "c"]') in kinds
    b = next(w for w in out['warnings'] if w['kind'] == 'static' and w['scene'] == 'b')
    assert b['intentional'] and 'declared stillness' in b['evidence']
    assert not any(w['scene'] == 'd' for w in out['warnings'])
    assert all({'evidence', 'consequence', 'smallest_correction'} <= set(w) for w in out['warnings'])
    assert out['advisory'] and 'score' not in json.dumps(out).replace('not a creative score', '')


def test_diagnostics_report_missing_and_unused_story_assets(cast_dir):
    _, _, recs = cast_dir
    rows = visualdev.manifest_status(MANIFEST, {'plate': recs['plate']}, {})
    out = diagnostics.diagnose([{'id': 'a'}], [_scene('a', [0, 30], [])], {}, rows)
    kinds = {w['kind'] for w in out['warnings']}
    assert {'missing-asset', 'unused-story-asset'} <= kinds


# ------------------------------------------------------------------------------------------- story assets
def test_evidence_still_carries_parent_rights_and_provenance(tmp_path):
    store = tmp_path / 'assets'
    clip = tmp_path / 'clip.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=size=64x48:rate=30', '-frames:v', '10',
                    '-pix_fmt', 'yuv420p', str(clip)], check=True)
    rights = {'status': 'cleared', 'basis': 'nasa-media-policy', 'credit': 'NASA/JPL-Caltech', 'evidence': 'policy'}
    parent = assets._write(store, 'clip', 'video', clip, {'width': 64, 'height': 48, 'frames': 10, 'fps': 30}, rights,
                           {'file': 'test'})
    rec = assets.still_from_video(store, 'still', 'clip', 4, use='evidence still')
    assert rec['kind'] == 'image' and (rec['width'], rec['height']) == (64, 48)
    assert rec['rights']['credit'] == 'NASA/JPL-Caltech' and rec['rights']['use'] == 'evidence still'
    assert rec['source'] == {'derived_from': 'clip', 'parent_sha256': parent['sha256'], 'frame': 4,
                             'parent_source': {'file': 'test'}}
    with pytest.raises(ValueError):
        assets.still_from_video(store, 'x', 'clip', 10, use='u')


def test_ring_diagram_reads_back_exactly_and_rejects_bad_bits():
    bits = ('000' + '0000100' + '000' + '0000001' + '000').ljust(80, '1')
    img = diagrams.ring_code([{'r0': .2, 'r1': .5, 'bits': bits}, {'r0': .6, 'r1': .8, 'bits': None}], size=600,
                             start_deg=[37.5, 0])
    assert diagrams.read_ring(img, .2, .5, start_deg=37.5) == bits
    assert diagrams.read_ring(img, .6, .8) == '0' * 80                 # neutral ring carries no claimed bits
    with pytest.raises(ValueError):
        diagrams.ring_code([{'r0': .2, 'r1': .5, 'bits': '0101'}])
