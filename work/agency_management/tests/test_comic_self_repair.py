"""The comic art step repairs its own opening: landscape briefs, a shared setting per place, a cast check against the
character sheet, and redraws of the pictures the opening review names (bounded). No AI or browser traffic."""
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from sections.engine.context import Hold
from studio import comic_pilot as pilot, stages_comic as C
from studio.state import read_json, write_json
from tests.test_comic_pilot import mock_work
from tests.test_stages_comic import cfg, ctx_for  # noqa: F401  (fixture)

NAME_PLACES = C._name_places        # conftest replaces it in every test; the location tests use the real one
REWORD = C._reword


def test_vertical_shot_wording_becomes_landscape():
    assert C._landscape('Vertical locked wide of the entrance.') == 'landscape locked wide of the entrance.'
    assert C._landscape('Locked vertical knee-up in the lab.') == 'Locked landscape knee-up in the lab.'
    assert C._landscape('Vertical stripes on a wall; a portrait on the rack.') == \
        'Vertical stripes on a wall; a portrait on the rack.'


def test_scene_location_must_be_a_short_id():
    chapters = [{'id': f'c{i}', 'title': 't', 'ref': 'r', 'hook': 'a fine hook', 'text': 'word ' * 120, 'art': ['A1', 'A2']}
                for i in range(8)]
    d = {'title': 'T', 'description': 'D', 'chapters': chapters,
         'art_plan': {'cast': [{'name': 'REED', 'look': 'x'}],
                      'scenes': {'A1': {'prompt': 'p', 'location': 'Baxter Lab, upstairs'}, 'A2': {'prompt': 'p', 'location': 'lab'}}}}
    problems = C._script_problems(d, 10, 40)
    assert any('scene A1: "location"' in p for p in problems)
    assert not any('scene A2' in p for p in problems)


def fake_draw(calls):
    def draw(ep, key, text, refs, **kw):
        calls.append((key, text, list(refs)))
        assert all(p.is_file() for p in refs)
        Image.new('RGB', (80, 60), (len(calls) * 20 % 256, 9, 9)).save(ep / 'art' / 'inbox' / f'{key}.png')
        return {'images': [{'file': f'inbox/{key}.png'}], 'error': '', 'chat': '', 'refused': False, 'limit': False}
    return draw


def art_ctx(cfg, tmp_path, monkeypatch, scenes, art):  # noqa: F811
    from sections.platform.paths import add_comic_lib
    add_comic_lib()
    import chatgpt_image as cg
    monkeypatch.setattr(C, 'STYLE_REFS', tmp_path / 'no-style')
    monkeypatch.setattr(C, '_tidy_chats', lambda ctx: None)
    folder = cfg.daily / '2099-12-31' / 'L20991231_1'
    ctx = ctx_for(folder, {'id': folder.name, 'format': 'long', 'profile': 'comic_story_v1'}, 'art', cfg)
    write_json(folder / 'script.json', {'chapters': [{'id': 'c1', 'art': art}]})
    write_json(folder / 'art_plan.json', {'cast': [{'name': 'REED', 'look': 'glasses, light shirt'}], 'scenes': scenes})
    calls = []
    monkeypatch.setattr(cg, 'draw', fake_draw(calls))
    return ctx, folder, calls


def test_first_picture_of_a_place_is_the_setting_reference_for_the_rest(cfg, tmp_path, monkeypatch):  # noqa: F811
    scenes = {'A1': {'prompt': 'A street.', 'characters': []},
              'A2': {'prompt': 'Vertical locked wide of the lab door.', 'characters': [], 'location': 'lab'},
              'A3': {'prompt': 'The lab bench.', 'characters': [], 'location': 'lab'},
              'A4': {'prompt': 'The lab window.', 'characters': [], 'location': 'lab'}}
    ctx, folder, calls = art_ctx(cfg, tmp_path, monkeypatch, scenes, ['A1', 'A2', 'A3', 'A4'])
    assert C.art(ctx).startswith('4/4 pictures')
    order = [key for key, *_ in calls]
    assert order.index('A2') < order.index('A3') and order.index('A2') < order.index('A4')
    by_key = {key: (text, refs) for key, text, refs in calls}
    assert 'SETTING' not in by_key['A2'][0] and 'landscape locked wide' in by_key['A2'][0]
    for key in ('A3', 'A4'):
        assert 'SETTING REFERENCE' in by_key[key][0] and folder / 'art/inbox/A2.png' in by_key[key][1]
    assert 'SETTING' not in by_key['A1'][0]


def test_text_free_art_rule_overrides_an_existing_brief_and_redraw_note(cfg, tmp_path, monkeypatch):  # noqa: F811
    brief = "An open book with a portrait on one page and the creators' names on the title leaf."
    ctx, folder, calls = art_ctx(cfg, tmp_path, monkeypatch,
                                 {'A1': {'prompt': brief, 'characters': []}}, ['A1'])
    note = 'Remove the invented bylines or use verified credits.'
    write_json(folder / 'art' / 'redraw.json', {'keys': ['A1'], 'notes': {'A1': note}})

    assert C.art(ctx).startswith('1/1 pictures')
    prompt = next(prompt for key, prompt, _ in calls if key == 'A1')
    scene, rule = prompt.split('FINAL ART RULE:')
    assert note in scene and brief in scene
    assert 'Ignore any request for visible text in the scene brief, correction or references.' in rule
    assert 'Do not draw titles, creator credits' in rule


def test_wrong_cast_is_redrawn_once_and_kept_for_the_record(cfg, tmp_path, monkeypatch):  # noqa: F811
    scenes = {'A1': {'prompt': 'Reed at the bench.', 'characters': ['REED']},
              'A2': {'prompt': 'An empty street.', 'characters': []}}
    ctx, folder, calls = art_ctx(cfg, tmp_path, monkeypatch, scenes, ['A1', 'A2'])
    checks = []

    def likeness(_folder, cast):
        checks.append(sorted(cast))
        return {k: {'match': False, 'why': 'an olive jacket and no glasses'} for k in cast}

    monkeypatch.setattr(C, '_likeness', likeness)
    assert C.art(ctx).startswith('2/2 pictures')
    a1 = [text for key, text, _ in calls if key == 'A1']
    assert len(a1) == 2 and 'CORRECTION' in a1[1] and 'olive jacket' in a1[1]
    assert checks == [['A1']]                      # the one redraw is not checked again: no loop
    assert list((folder / 'art/replaced').glob('A1-likeness-*'))
    record = read_json(folder / 'art/likeness.json')['A1']
    assert record['retried'] and not record['match']
    C.art(ctx)                                     # a retry of the stage checks nothing again
    assert checks == [['A1']] and len([k for k, *_ in calls if k == 'A1']) == 2


def test_cast_check_failure_never_blocks_the_pictures(cfg, tmp_path, monkeypatch):  # noqa: F811
    scenes = {'A1': {'prompt': 'Reed at the bench.', 'characters': ['REED']}, 'A2': {'prompt': 'A street.', 'characters': []}}
    ctx, folder, calls = art_ctx(cfg, tmp_path, monkeypatch, scenes, ['A1', 'A2'])
    monkeypatch.setattr(C, '_likeness', lambda *_: (_ for _ in ()).throw(RuntimeError('AI unavailable')))
    assert C.art(ctx).startswith('2/2 pictures')
    assert (folder / 'art/inbox/A1.png').is_file() and len(calls) == 3   # sheet, A1, A2


def repair_world(tmp_path, monkeypatch, review):
    script, scenes, events, draw, generate = mock_work(tmp_path, monkeypatch)
    write_json(tmp_path / 'script.json', {**script, 'format_review_version': C.FORMAT_REVIEW_VERSION})
    monkeypatch.setattr(C, '_budget', lambda _: {'images': 40, 'clips': 3})
    monkeypatch.setattr(C, '_pilot_generator', lambda *a: generate)
    monkeypatch.setattr(C, '_tidy_chats', lambda _: None)
    monkeypatch.setattr(C, 'STYLE_REFS', tmp_path / 'no-style-files')
    calls = []

    def provider(ep, key, text, refs, **kwargs):
        calls.append((key, text, list(refs)))
        Image.new('RGB', (32, 32), (len(calls) * 7 % 256, 2, 3)).save(ep / 'art/inbox' / f'{key}.png')
        return {'images': ['ok'], 'error': '', 'chat': '', 'refused': False, 'limit': False}

    monkeypatch.setitem(sys.modules, 'chatgpt_image', SimpleNamespace(draw=provider, recover_pending=lambda *_: None))
    monkeypatch.setattr(C, '_review_opening', review)
    ctx = SimpleNamespace(cfg=SimpleNamespace(studio_dir=tmp_path / '_studio'), dir=tmp_path, stage={'id': 'art'})
    return ctx, calls


def holding(fixes, passes_after=None):
    reviews = []

    def review(ctx):
        reviews.append(1)
        if passes_after is not None and len(reviews) > passes_after:
            return
        write_json(ctx.dir / 'reports/opening_creative_review.json',
                   {'decision': 'HOLD', 'findings': ['0:05 the door changes'], 'fixes': fixes})
        raise Hold('Opening creative review held bulk artwork: 0:05 the door changes')
    return review, reviews


def test_review_hold_redraws_the_named_picture_and_continues(tmp_path, monkeypatch):
    review, reviews = holding([{'key': 'A3', 'why': 'Show the same metal door as A2.'}], passes_after=1)
    ctx, calls = repair_world(tmp_path, monkeypatch, review)
    C.art(ctx)
    a3 = [(text, refs) for key, text, refs in calls if key == 'A3']
    assert len(a3) == 2 and len(reviews) == 2
    text, refs = a3[1]
    assert 'CORRECTION' in text and 'same metal door as A2' in text and 'PREVIOUS SHOT' in text
    assert 'follow the correction' in text and text.index('CORRECTION') < text.rindex('\n\n')   # before the brief
    assert tmp_path / 'art/inbox/A2.png' in refs
    state = read_json(tmp_path / 'art/redraw.json')
    assert state['rounds'] == 1 and state['keys'] == ['A3']
    assert list((tmp_path / 'art/replaced').glob('A3-review1-*'))
    assert pilot.valid_pass(tmp_path, read_json(tmp_path / 'script.json'))
    assert ('A8' in [k for k, *_ in calls])          # bulk art went on after the repaired opening passed


def test_repairs_stop_after_the_limit_and_the_owner_decides(tmp_path, monkeypatch):
    review, reviews = holding([{'key': 'A3', 'why': 'Show the same metal door as A2.'}])
    ctx, calls = repair_world(tmp_path, monkeypatch, review)
    with pytest.raises(Hold, match='door changes'):
        C.art(ctx)
    assert len(reviews) == C.FIX_ROUNDS + 1
    assert len([k for k, *_ in calls if k == 'A3']) == C.FIX_ROUNDS + 1
    assert 'A8' not in [k for k, *_ in calls]         # bulk art never started


def test_hold_without_a_picture_to_redraw_waits_for_the_owner(tmp_path, monkeypatch):
    review, reviews = holding([])
    ctx, calls = repair_world(tmp_path, monkeypatch, review)
    with pytest.raises(Hold):
        C.art(ctx)
    assert len(reviews) == 1 and not (tmp_path / 'art/redraw.json').exists()


def test_review_names_only_opening_pictures_and_old_reviews_are_redone(tmp_path, monkeypatch):
    (tmp_path / 'reports').mkdir()
    (tmp_path / pilot.VIDEO).write_bytes(b'opening video')
    write_json(tmp_path / pilot.REPORT, {'timeline': [['A1', 0, 2.5], ['A3', 2.5, 5.0]]})
    write_json(tmp_path / 'art_plan.json', {'scenes': {'A1': {'prompt': 'metal door'}, 'A3': {'prompt': 'wooden door'}}})
    # a review written before reviews named pictures (no version) is not reused
    write_json(tmp_path / 'reports/opening_creative_review.json',
               {'decision': 'HOLD', 'findings': ['old'], 'video_sha256': C._sha(tmp_path / pilot.VIDEO)})
    monkeypatch.setattr(C, '_frames', lambda *a, **k: [tmp_path / f'f{i}.jpg' for i in range(6)])
    seen = {}

    def ask(prompt, check, **kw):
        seen['prompt'] = prompt
        assert check({'decision': 'HOLD', 'findings': ['x'], 'fixes': [{'key': 'A9', 'why': 'not in the opening'}]})
        assert check({'decision': 'HOLD', 'findings': ['x'], 'fixes': [{'key': 'A3', 'why': ''}]})
        good = {'decision': 'HOLD', 'findings': ['0:03 the door changes'], 'fixes': [{'key': 'A3', 'why': 'metal door as A1'}]}
        assert check(good) == []
        return good

    monkeypatch.setattr(C, '_ask', ask)
    ctx = SimpleNamespace(dir=tmp_path, cfg=SimpleNamespace(studio_dir=tmp_path), stage={'id': 'art'})
    monkeypatch.setattr(C, '_status', lambda *a: None)
    with pytest.raises(Hold, match='door changes'):
        C._review_opening(ctx)
    assert 'A3 2.5-5.0s (still picture): wooden door' in seen['prompt']
    assert 'never ask for text in a picture' in seen['prompt']
    rec = read_json(tmp_path / 'reports/opening_creative_review.json')
    assert rec['version'] == C.OPENING_REVIEW_VERSION and rec['fixes'][0]['key'] == 'A3'


def test_existing_unchecked_pictures_are_checked_once_in_small_batches(cfg, tmp_path, monkeypatch):  # noqa: F811
    keys = [f'A{i}' for i in range(1, 9)]
    scenes = {k: {'prompt': f'Reed {k}.', 'characters': ['REED']} for k in keys}
    ctx, folder, calls = art_ctx(cfg, tmp_path, monkeypatch, scenes, keys)
    C.art(ctx)                                     # stub: everything matches
    write_json(folder / 'art/likeness.json', {})   # as for pictures drawn before the check existed
    batches = []

    def likeness(_folder, cast):
        batches.append(sorted(cast))
        return {k: {'match': k != 'A4', 'why': 'different person' if k == 'A4' else ''} for k in cast}

    monkeypatch.setattr(C, '_likeness', likeness)
    before = len(calls)
    C.art(ctx)
    assert [len(b) for b in batches] == [6, 2]
    assert [k for k, *_ in calls[before:]] == ['A4']


def test_off_model_picture_is_fixed_before_the_review_sees_it(tmp_path, monkeypatch):
    reviews = []

    def review(ctx):
        reviews.append(read_json(ctx.dir / 'art/likeness.json'))
    ctx, calls = repair_world(tmp_path, monkeypatch, review)
    monkeypatch.setattr(C, '_likeness', lambda _f, cast: {k: {'match': k != 'A4', 'why': 'olive jacket, no glasses'}
                                                         for k in cast})
    C.art(ctx)
    a4 = [text for key, text, _ in calls if key == 'A4']
    assert len(a4) == 2 and 'olive jacket' in a4[1]
    assert reviews and reviews[0]['A4']['retried']        # the review only ever saw the redrawn A4


def test_review_is_told_the_character_sheet_is_the_authority(tmp_path, monkeypatch):
    (tmp_path / 'reports').mkdir()
    (tmp_path / 'art/inbox').mkdir(parents=True)
    (tmp_path / 'art/inbox/sheet.png').write_bytes(b'sheet')
    (tmp_path / pilot.VIDEO).write_bytes(b'opening video')
    write_json(tmp_path / pilot.REPORT, {'timeline': [['A1', 0, 2.5]]})
    write_json(tmp_path / 'art_plan.json', {'cast': [{'name': 'DOOM'}, {'name': 'REED'}], 'scenes': {'A1': {'prompt': 'p'}}})
    monkeypatch.setattr(C, '_frames', lambda *a, **k: [tmp_path / f'f{i}.jpg' for i in range(6)])
    monkeypatch.setattr(C, '_status', lambda *a: None)
    seen = {}
    monkeypatch.setattr(C, '_ask', lambda prompt, check, **kw: seen.update(prompt=prompt) or {'decision': 'PASS', 'findings': []})
    C._review_opening(SimpleNamespace(dir=tmp_path, cfg=None, stage={'id': 'art'}))
    assert 'left to right: DOOM, REED' in seen['prompt'] and 'never ask a picture to copy a look' in seen['prompt']


def test_old_script_without_location_ids_gets_them_once_for_setting_references(cfg, tmp_path, monkeypatch):  # noqa: F811
    scenes = {'A1': {'prompt': 'Open metal doors of the lab, daylight.', 'characters': []},
              'A2': {'prompt': 'A boot crosses the sill.', 'characters': []},
              'A3': {'prompt': 'A map of Europe.', 'characters': []}}
    ctx, folder, calls = art_ctx(cfg, tmp_path, monkeypatch, scenes, ['A1', 'A2', 'A3'])
    asked = []

    def ask(prompt, check, **kw):
        asked.append(prompt)
        assert check({'A1': 'lab door'}) and check({'A1': 'x', 'A2': 'x', 'A3': 'Lab, upstairs'})
        answer = {'A1': 'Lab_Entrance', 'A2': 'lab_entrance', 'A3': 'europe_map'}
        assert check(answer) == []
        return answer

    monkeypatch.setattr(C, '_ask', ask)
    monkeypatch.setattr(C, '_name_places', NAME_PLACES)     # the real one, with the AI answer above
    C.art(ctx)
    by_key = {key: (text, refs) for key, text, refs in calls}
    assert 'SETTING REFERENCE' in by_key['A2'][0] and folder / 'art/inbox/A1.png' in by_key['A2'][1]
    assert 'SETTING' not in by_key['A1'][0] and 'SETTING' not in by_key['A3'][0]
    assert read_json(folder / 'art/locations.json')['places']['A1'] == 'lab_entrance'
    assert read_json(folder / 'art_plan.json')['scenes']['A1'].get('location') is None   # the plan is unchanged
    C.art(ctx)
    assert len(asked) == 1                                                                # saved, not asked again


def test_location_naming_failure_never_blocks_the_pictures(cfg, tmp_path, monkeypatch):  # noqa: F811
    scenes = {'A1': {'prompt': 'A door.', 'characters': []}, 'A2': {'prompt': 'A bench.', 'characters': []}}
    ctx, folder, calls = art_ctx(cfg, tmp_path, monkeypatch, scenes, ['A1', 'A2'])

    def broken(plan, order):
        raise RuntimeError('provider down')
    monkeypatch.setattr(C, '_name_places', broken)
    assert C.art(ctx).startswith('2/2 pictures')
    assert all('SETTING' not in text for _, text, _ in calls)


def test_review_judges_stills_as_stills_and_only_clips_must_move(tmp_path, monkeypatch):
    (tmp_path / 'reports').mkdir()
    (tmp_path / pilot.VIDEO).write_bytes(b'opening video')
    write_json(tmp_path / pilot.REPORT, {'timeline': [['A1', 0, 2.5], ['A2', 2.5, 5.0]],
                                         'motion': {'A1': {'accepted': True}, 'A2': {'accepted': False}}})
    write_json(tmp_path / 'art_plan.json', {'scenes': {'A1': {'prompt': 'Doom steps in'}, 'A2': {'prompt': 'boot lands'}}})
    monkeypatch.setattr(C, '_frames', lambda *a, **k: [tmp_path / f'f{i}.jpg' for i in range(6)])
    monkeypatch.setattr(C, '_status', lambda *a: None)
    seen = {}
    monkeypatch.setattr(C, '_ask', lambda prompt, check, **kw: seen.update(prompt=prompt) or {'decision': 'PASS', 'findings': []})
    C._review_opening(SimpleNamespace(dir=tmp_path, cfg=None, stage={'id': 'art'}))
    assert 'A1 0.0-2.5s (moving clip): Doom steps in' in seen['prompt']
    assert 'A2 2.5-5.0s (still picture): boot lands' in seen['prompt']
    assert 'never hold a still or ask its fix for movement inside it' in seen['prompt']
    assert C.OPENING_REVIEW_VERSION == 5


def test_codex_failure_switches_the_shot_to_a_local_2_5d_move(tmp_path, monkeypatch):
    from sections.platform.paths import add_comic_lib
    add_comic_lib()
    import codex_animate as ca
    import motion25d
    (tmp_path / 'art/inbox').mkdir(parents=True)
    (tmp_path / 'art/inbox/A8.png').write_bytes(b'picture')
    calls = []
    monkeypatch.setattr(ca, 'animate', lambda *a, **k: calls.append(a[1]) or {'files': [], 'limit': False})

    def render(src, out, *a, **k):
        out.write_bytes(b'2.5d clip')
        return out
    monkeypatch.setattr(motion25d, 'render_shot', render)
    ctx = SimpleNamespace(dir=tmp_path, cfg=SimpleNamespace(studio_dir=tmp_path))
    generate = C._pilot_generator(ctx, 3)
    path, note = generate('A8', 'Reed steps into the aisle')
    assert path == tmp_path / 'animation-test/mp4/A8.mp4' and path.read_bytes() == b'2.5d clip'
    assert note.startswith('local 2.5D move') and 'Codex returned no finished clip' in note
    assert read_json(tmp_path / 'animation-test/local-A8.json')['method'] == 'local 2.5D'
    assert generate('A8', 'again')[1].startswith('local 2.5D move') and calls == ['A8']   # reused, Codex not asked again
    C._set_aside(tmp_path, ['A8'], 'review1')                     # a redrawn picture gets a fresh chance at Codex
    assert not (tmp_path / 'animation-test/local-A8.json').exists()


def test_review_treats_a_local_stand_in_as_a_still(tmp_path, monkeypatch):
    (tmp_path / 'reports').mkdir()
    (tmp_path / pilot.VIDEO).write_bytes(b'opening video')
    write_json(tmp_path / pilot.REPORT, {'timeline': [['A8', 0, 2.5]],
                                         'motion': {'A8': {'accepted': True, 'local': True}}})
    write_json(tmp_path / 'art_plan.json', {'scenes': {'A8': {'prompt': 'Reed steps'}}})
    monkeypatch.setattr(C, '_frames', lambda *a, **k: [tmp_path / f'f{i}.jpg' for i in range(6)])
    monkeypatch.setattr(C, '_status', lambda *a: None)
    seen = {}
    monkeypatch.setattr(C, '_ask', lambda prompt, check, **kw: seen.update(prompt=prompt) or {'decision': 'PASS', 'findings': []})
    C._review_opening(SimpleNamespace(dir=tmp_path, cfg=None, stage={'id': 'art'}))
    assert 'A8 0.0-2.5s (still picture): Reed steps' in seen['prompt']


def test_review_remembers_earlier_fixes_and_holds_only_for_serious_problems(tmp_path, monkeypatch):
    (tmp_path / 'reports').mkdir()
    (tmp_path / pilot.VIDEO).write_bytes(b'opening video')
    write_json(tmp_path / pilot.REPORT, {'timeline': [['A5', 0, 2.5]]})
    write_json(tmp_path / 'art_plan.json', {'scenes': {'A5': {'prompt': 'reverse exterior angle'}}})
    write_json(tmp_path / 'art/redraw.json', {'rounds': 2, 'history': [
        {'round': 1, 'fixes': {'A5': 'From the reverse exterior angle, Doom just inside the sill.'}}]})
    monkeypatch.setattr(C, '_frames', lambda *a, **k: [tmp_path / f'f{i}.jpg' for i in range(6)])
    monkeypatch.setattr(C, '_status', lambda *a: None)
    seen = {}

    def ask(prompt, check, **kw):
        seen['prompt'] = prompt
        assert check({'decision': 'PASS', 'findings': [], 'notes': 'not a list'})
        answer = {'decision': 'PASS', 'findings': [], 'notes': ['the map could show more roads']}
        assert check(answer) == []
        return answer

    monkeypatch.setattr(C, '_ask', ask)
    C._review_opening(SimpleNamespace(dir=tmp_path, cfg=None, stage={'id': 'art'}))   # a note never holds
    assert 'round 1: A5: From the reverse exterior angle' in seen['prompt']
    assert 'never ask for the opposite of an earlier fix' in seen['prompt']
    assert 'HOLD only for a serious problem' in seen['prompt'] and '"notes"' in seen['prompt']
    assert read_json(tmp_path / 'reports/opening_creative_review.json')['notes'] == ['the map could show more roads']


def refusing_draw(calls, banned):
    def draw(ep, key, text, refs, **kw):
        calls.append((key, text))
        if banned in text:
            return {'images': [], 'error': 'ChatGPT declined the image for similarity to third-party content; '
                    'no duplicate was sent', 'chat': 'https://chatgpt.com/c/x', 'refused': True, 'limit': False}
        Image.new('RGB', (80, 60), (9, 9, 9)).save(ep / 'art' / 'inbox' / f'{key}.png')
        return {'images': [{'file': f'inbox/{key}.png'}], 'error': '', 'chat': 'https://chatgpt.com/c/y',
                'refused': False, 'limit': False}
    return draw


def test_a_refused_bulk_picture_is_reworded_once_and_drawn_by_the_factory(cfg, tmp_path, monkeypatch):  # noqa: F811
    import chatgpt_image as cg
    scenes = {'A1': {'prompt': 'A street.', 'characters': []},
              'A2': {'prompt': 'Index tabs for Doom and Iron Man on a binder.', 'characters': []}}
    ctx, folder, _ = art_ctx(cfg, tmp_path, monkeypatch, scenes, ['A1', 'A2'])
    calls, asked = [], []
    monkeypatch.setattr(cg, 'draw', refusing_draw(calls, 'Iron Man'))

    def ask(prompt, check, **kw):
        asked.append(prompt)
        assert check({'prompt': 'Index tabs for Doom and Iron Man on a binder.'})      # must differ
        answer = {'prompt': 'Index tabs for Doom and an armoured rival on a binder.'}
        assert check(answer) == []
        return answer
    monkeypatch.setattr(C, '_ask', ask)
    monkeypatch.setattr(C, '_reword', REWORD)
    assert C.art(ctx).startswith('2/2 pictures')
    a2 = [text for k, text in calls if k == 'A2']                    # pictures are drawn in parallel: any order
    assert len(a2) == 2 and 'Iron Man' in a2[0] and 'armoured rival' in a2[1]
    assert 'similarity' in asked[0]
    saved = read_json(folder / 'art/reworded.json')['A2']
    assert saved['was'].endswith('Iron Man on a binder.') and 'armoured rival' in saved['prompt']


def test_a_picture_refused_again_after_rewording_is_skipped_not_held(cfg, tmp_path, monkeypatch):  # noqa: F811
    import chatgpt_image as cg
    scenes = {'A1': {'prompt': 'A street.', 'characters': []},
              'A2': {'prompt': 'Iron Man tabs.', 'characters': []}}
    ctx, folder, _ = art_ctx(cfg, tmp_path, monkeypatch, scenes, ['A1', 'A2'])
    calls = []
    monkeypatch.setattr(cg, 'draw', refusing_draw(calls, 'Iron Man'))
    rewords = []
    monkeypatch.setattr(C, '_reword', lambda prompt, why: rewords.append(prompt) or 'Iron Man tabs, but plain.')
    assert C.art(ctx) == '1/2 pictures; missing A2'
    assert sorted(k for k, _ in calls if k != 'sheet') == ['A1', 'A2', 'A2'] and len(rewords) == 1
    C.art(ctx)                                                       # a retry keeps the reworded brief, never rewords again
    assert len(rewords) == 1 and calls[-1] == ('A2', calls[-2][1])
