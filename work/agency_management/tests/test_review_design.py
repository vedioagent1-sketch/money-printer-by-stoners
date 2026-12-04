"""Audit design limits fixed (5 Dec 2026): editing is rated from the measured edit, not guessed from stills; the
final review sees every picture; a different model gives the final verdict; a short allowance redraws worst first."""
from pathlib import Path
from types import SimpleNamespace

from studio import stages_comic as C
from studio.pro import ai
from studio.state import write_json

OK = {k: 'ok' for k in ('median_shot_s', 'p90_shot_s', 'max_shot_s', 'frozen_share', 'new_picture_s',
                        'same_picture_run')}


def _rv(rating):
    return {'ratings': {'editing': {'rating': rating, 'note': 'seen'}}, 'defects': []}


def test_editing_rating_comes_from_the_measured_edit():
    assert C.measured_editing({}) is None
    assert C.measured_editing({'verdict': OK}) == 5
    assert C.measured_editing({'verdict': {**OK, 'new_picture_s': 'too high'}}) == 4
    assert C.measured_editing({'verdict': {**OK, 'new_picture_s': 'too high', 'p90_shot_s': 'too high'}}) == 3
    assert C.measured_editing({'verdict': {**OK, 'same_picture_run': 'too high'}}) == 3


def test_stills_cannot_lower_editing_below_what_the_reviewer_saw_and_measures_cap_it():
    rv = _rv(4)                                    # good visible variety; one measure outside reference (Doom)
    C._edit_findings(rv, {'verdict': {**OK, 'new_picture_s': 'too high'}, 'new_picture_s': 3.29})
    assert rv['ratings']['editing']['rating'] == 4 and 'measured pacing and motion: 4' in rv['ratings']['editing']['note']
    rv = _rv(5)                                    # the reviewer cannot rate pacing up past the measurement
    C._edit_findings(rv, {'verdict': {**OK, 'frozen_share': 'too high'}, 'frozen_share': .3})
    assert rv['ratings']['editing']['rating'] == 3
    rv = _rv(3)                                    # nor down: the lower of the two always stands
    C._edit_findings(rv, {'verdict': OK})
    assert rv['ratings']['editing']['rating'] == 3


def test_review_prompt_does_not_let_stills_judge_motion(tmp_path, monkeypatch):
    src = Path(C.__file__).read_text()
    assert 'never lower this rating' in src and 'because still frames cannot show motion' in src


def test_the_final_review_sees_one_frame_of_every_picture(tmp_path):
    inbox = tmp_path / 'art/inbox'
    shots = [('A1', 0, 4), ('A2', 4, 6), ('A1', 6, 8), ('A3', 8, 12)]   # A1 shown twice: one frame for it
    write_json(tmp_path / 'storyboard.json', {'shots': [{'src': str(inbox / f'{k}.png'), 'start': a, 'end': b}
                                                        for k, a, b in shots]})
    assert C._picture_times(SimpleNamespace(dir=tmp_path)) == [2.0, 5.0, 10.0]


def test_frames_at_picture_times_are_thinned_evenly_past_the_cap(tmp_path, monkeypatch):
    taken = []
    monkeypatch.setattr(C.subprocess, 'run', lambda args, **k: (taken.append(args[args.index('-ss') + 1]),
                                                                Path(args[-1]).write_bytes(b'j')))
    stamps: dict = {}
    files = C._frames(tmp_path / 'v.mp4', tmp_path / 'f', every=12, max_n=3, timestamps=stamps,
                      at=[1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    assert taken == ['1.00', '3.00', '5.00'] and len(files) == 3


def test_the_final_review_uses_a_different_model_than_the_checks():
    assert ai.OPUS != ai.SONNET and C.ai_model() == ai.SONNET


def test_a_short_allowance_redraws_the_worst_flaws_first():
    fixes = {'A1': 'unclear: show the crowd', 'A2': 'mismatch: draw the castle', 'A3': 'text: no sign',
             'A4': 'unclear: closer', 'A5': 'the reviewer named it'}
    assert C.most_serious_first(fixes) == ['A3', 'A5', 'A2', 'A1', 'A4']


def test_codex_never_answers_a_review_it_cannot_see_all_pictures_of(tmp_path):
    imgs = [tmp_path / f'f{i:03}.jpg' for i in range(ai.CODEX_MAX_IMAGES + 1)]
    for p in imgs:
        p.write_bytes(b'j')
    prompt = ' '.join(str(p) for p in imgs)
    assert ai.codex_with_tools(['codex', 'exec', '-'], ('Read',), prompt) is None
    cmd = ai.codex_with_tools(['codex', 'exec', '-'], ('Read',), ' '.join(str(p) for p in imgs[:3]))
    assert cmd is not None and cmd.count('-i') == 3
