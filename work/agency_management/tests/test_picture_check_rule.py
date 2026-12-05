"""The picture check keeps its word (5 Dec 2026): a redrawn picture is judged against the instruction it was drawn
from, not against a new idea of the scene; redraws judged by the older rule are judged again without a new picture."""
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

from studio import stages_comic as comic
from studio.state import read_json, write_json

NOTE = "mismatch: Show Victor as a child grieving across from Cynthia's empty chair, with her portrait and a candle."
SC = {'chapters': [{'id': 'c1', 'art': ['A19'], 'text': 'She died when Victor was young.',
                    'cues': {'A19': 'She died when Victor was young'}}]}
PLAN = {'scenes': {'A19': {'prompt': 'Victor mourns his mother.'}}}


def redrawn(tmp_path):
    """A19 as Codex redrew it to carry out NOTE: its receipt and the request it was drawn from."""
    (tmp_path / 'art/inbox').mkdir(parents=True)
    (tmp_path / 'art/raw').mkdir()
    pic = tmp_path / 'art/inbox/A19.png'
    Image.new('RGB', (64, 40), (90, 60, 30)).save(pic)
    sha = comic._sha(pic)
    write_json(tmp_path / 'art/raw/20261205-074855-A19.json', {'key': 'A19', 'images': [{'sha256': sha}]})
    (tmp_path / 'art/raw/20261205-074855-A19.prompt.txt').write_text(
        'Create an image.\n\nCORRECTION: an earlier version of this picture was rejected in review: '
        f'{NOTE} Fix that. Where this correction and the shot description below disagree, follow the correction.')
    return SimpleNamespace(dir=tmp_path, stage={'id': 'art'}), sha


def test_the_instruction_a_picture_was_drawn_from_is_read_from_its_own_request(tmp_path):
    ctx, sha = redrawn(tmp_path)
    assert comic._drawn_from(tmp_path, 'A19', sha) == NOTE
    assert comic._drawn_from(tmp_path, 'A19', 'another picture') == ''


def test_a_redraw_is_judged_against_its_instruction(tmp_path, monkeypatch):
    ctx, _ = redrawn(tmp_path)
    seen = []

    def ask(prompt, check, **kw):
        seen.append(prompt)
        return {'A19': {'ok': True, 'problem': '', 'fix': ''}}
    monkeypatch.setattr(comic, '_ask', ask)
    assert comic._check_pictures(ctx, SC, PLAN, ['A19']) == {}
    assert f'REDRAWN to carry out: "{NOTE}"' in seen[0]
    assert 'never reject it only because you would now picture the scene differently' in seen[0]


def test_redraws_flagged_by_the_older_rule_are_judged_again_without_a_new_picture(tmp_path, monkeypatch):
    ctx, sha = redrawn(tmp_path)
    write_json(tmp_path / 'art' / comic.PICTURE_CHECK, {        # judged before the rule: flagged with a new idea
        'checked': {'A19': sha}, 'redrawn': ['A19'], 'tries': {'A19': 2},
        'pending': {'A19': "mismatch: Show Victor holding Cynthia's hand as she lies still."}, 'unfixed': []})
    monkeypatch.setattr(comic, '_ask', lambda prompt, check, **kw: {'A19': {'ok': True, 'problem': '', 'fix': ''}})
    assert comic._check_pictures(ctx, SC, PLAN, ['A19']) == {}
    state = read_json(tmp_path / 'art' / comic.PICTURE_CHECK)
    assert state['rule'] == comic.PICTURE_CHECK_RULE and state['pending'] == {} and state['unfixed'] == []
    monkeypatch.setattr(comic, '_ask', Mock(side_effect=AssertionError('judged once by this rule')))
    assert comic._check_pictures(ctx, SC, PLAN, ['A19']) == {}
