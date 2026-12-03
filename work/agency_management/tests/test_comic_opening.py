from copy import deepcopy

import pytest

from studio import comic_opening, comic_pilot, stages_comic
from studio.state import read_json



@pytest.fixture(autouse=True)
def no_browser_requests(monkeypatch):
    stages_comic._lib()
    import chatgpt_image

    def forbidden(*args, **kwargs):
        pytest.fail('test attempted to open the real picture provider')

    monkeypatch.setattr(chatgpt_image, 'Neo', forbidden)

def setup_opening():
    stages_comic._lib()
    chapter = [f'word{i}' for i in range(64)]
    chapter[-1] += '.'
    words = [{'word': word, 'start': i * .4, 'end': (i + 1) * .4, 'measured': True}
             for i, word in enumerate(chapter)]
    spec = {'title': 'Opening', 'narration': ' '.join(chapter), 'budget': {'images': 8, 'clips': 2},
            'cast': [{'name': 'Archivist', 'look': 'Silver curls and an orange apron'}],
            'shots': [{'key': f's{n}', 'brief': 'An original archivist at her desk',
                       'cue': ' '.join(chapter[i:i+2]), 'characters': ['Archivist'],
                       'action': 'The archivist lifts a heavy book and opens it.'}
                      for n, i in enumerate(range(0, 64, 10))]}
    return spec, words


def test_plan_resumes_without_art_or_production_job(tmp_path, monkeypatch):
    spec, words = setup_opening()
    monkeypatch.setattr(comic_pilot, '_voice', lambda *args: (words, 25.6, []))
    def no_provider(*args, **kwargs):
        pytest.fail('planning spent a picture or clip request')
    monkeypatch.setattr(stages_comic, 'art', no_provider)
    plan = comic_opening.run(spec, tmp_path)
    assert plan == comic_opening.run(spec, tmp_path)
    assert read_json(plan)['word_positions']['s3'] == 30
    assert not (tmp_path / 'state.json').exists()
    changed = deepcopy(spec)
    changed['budget']['images'] += 1
    with pytest.raises(ValueError, match='request changed'):
        comic_opening.run(changed, tmp_path)


@pytest.mark.parametrize('failure', ['unmeasured', 'ambiguous', 'out of window', 'budget'])
def test_opening_stops_before_art_when_timing_or_budget_fails(tmp_path, monkeypatch, failure):
    spec, words = setup_opening()
    if failure == 'unmeasured':
        words[10].pop('measured')
    elif failure == 'ambiguous':
        spec['narration'] = spec['narration'].replace('word30 word31', 'word10 word11')
    elif failure == 'out of window':
        words[59]['word'] += '.'
        words[-1].pop('measured')
    elif failure == 'budget':
        spec['budget']['images'] = 7
    monkeypatch.setattr(comic_pilot, '_voice', lambda *args: (words, 25.6, []))
    with pytest.raises(ValueError):
        comic_opening.run(spec, tmp_path, generate=True)


def test_year_is_spoken_as_words_while_on_screen_it_is_digits():
    spec, _ = setup_opening()
    import longform

    spec['narration'] = spec['narration'].replace('word1 ', '1962 ', 1)
    spec['shots'][0].update(cue='word0 1962', year_card='1962')
    spec['spoken'] = {'1962': 'nineteen sixty-two'}
    script, _, _ = comic_opening.prepare(spec)
    chapter = script['chapters'][0]
    assert chapter['year_cards'] == {'s0': '1962'}
    assert 'nineteen sixty-two' in longform.spoken_text(chapter['text'], script['spoken'])


def test_requested_cut_limit_fails_before_pictures(tmp_path, monkeypatch):
    spec, words = setup_opening()
    spec['max_shot_seconds'] = 3.7
    monkeypatch.setattr(comic_pilot, '_voice', lambda *args: (words, 25.6, []))
    with pytest.raises(ValueError, match='hold the same setup'):
        comic_opening.run(spec, tmp_path, generate=True)
