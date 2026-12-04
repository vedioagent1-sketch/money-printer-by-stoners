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
    assert 'A3 2.5-5.0s: wooden door' in seen['prompt']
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
