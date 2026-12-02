import json

from PIL import Image, ImageFont
import pytest

from onboarding import film_pilot, pilot
from studio import stages, stages_pro
from studio.pro import board, graphics, opening, plan
from tests.test_quality_22nov import CV, make_vis


def test_film_pilot_holds_unverified_opening_before_voice_and_render(tmp_path, monkeypatch):
    job = tmp_path / 'job.json'
    job.write_text(json.dumps({'pilot': True, 'post': False, 'recipe_id': 'film_commentary'}))
    for name in ('factcheck', 'plan', 'visuals'):
        monkeypatch.setattr(stages_pro, name, lambda ctx: 'done')

    def no_match(ctx):
        (ctx.dir / 'opening.json').write_text('{"ok": false, "note": "promo art lacks the named scene"}')

    def never_run(ctx):
        pytest.fail('Narration and render must wait for a verified opening.')

    monkeypatch.setattr(stages_pro, 'opening', no_match)
    monkeypatch.setattr(stages_pro, 'voice', never_run)
    monkeypatch.setattr(stages_pro, 'render', never_run)
    with pytest.raises(stages.Hold, match='promo art lacks the named scene'):
        film_pilot.build(job)


def test_pilot_reports_opening_hold_without_a_playable_video(tmp_path):
    from onboarding.store import Store

    job_path = tmp_path / 'P20991123_120000' / 'job.json'
    job_path.parent.mkdir()

    def renderer(path, log):
        log.write_text('studio.stages.Hold: Opening picture unavailable: no exact cover')
        return 1

    job = {'title': 'Old issue', 'script': 'This is the first issue.', 'images': [], 'clips': [],
           'pitch': {'format_id': 'film_commentary'}}
    result = pilot.finish(Store(tmp_path), job_path, job, renderer, 0)
    assert result['opening_hold'] is True
    assert result['ok'] is False and result['video'] is None


def test_downloaded_pitch_opener_still_needs_exact_visual_check(tmp_path, monkeypatch):
    from studio.pro import faces

    opener = tmp_path / 'shot01_1.jpg'
    Image.new('RGB', (60, 60), 'blue').save(opener)
    (tmp_path / 'visuals.json').write_text('{"beats": [{"nomatch": true}]}')
    monkeypatch.setattr(faces, 'face_quality', lambda path: {'soft': False})
    monkeypatch.setattr(opening.ai, 'ask', lambda *args, **kwargs: {'pick': 0, 'note': 'not the right scene'})
    assert opening.check(tmp_path, 'This is the exact opening scene.', extra=[str(opener)])['ok'] is False
    monkeypatch.setattr(opening.ai, 'ask', lambda *args, **kwargs: {'pick': 1, 'note': 'exact scene'})
    assert opening.check(tmp_path, 'This is the exact opening scene.', extra=[str(opener)])['file'] == str(opener)


def test_abstract_line_does_not_reintroduce_its_narration_as_a_stock_query(monkeypatch):
    monkeypatch.setattr(plan.ai, 'ask', lambda *args, **kw: {'hook_text': 'The Marvel Question', 'mood': 'mystery',
                        'beats': [{'still_query': 'Marvel prop', 'queries': ['Marvel prop']}, {'queries': []}]})
    beats = plan.make({'script': 'This is the Marvel prop. What is still unknown?'})['beats']
    assert beats[0]['queries'] == ['Marvel prop']
    assert beats[1]['queries'] == [] and beats[1]['still_query'] == ''


def test_missing_picture_uses_legible_graphic_from_narration(tmp_path, monkeypatch):
    make_vis(tmp_path)
    vis = json.loads((tmp_path / 'visuals.json').read_text())
    for i in (1, 2):
        vis['beats'][i].update(nomatch=True, still=None, still2=None)
    monkeypatch.setattr(board.faces, 'face_quality', lambda *args, **kwargs: {'soft': False})
    monkeypatch.setattr(board.variety, 'assign', lambda jid: {'pacing': 'steady', 'opening': 'face'})
    monkeypatch.setattr(board.variety, 'PACES', {'steady': 9.0})
    job = {'id': 'S20991231_1', 'format': 'short', 'look': 'noir', 'script': 'Example narration'}
    planned = {'hook_text': 'Example hook', 'beats': [
        {'text': 'Sentence one about the prop.'},
        {'text': 'We still *cannot verify* the story.', 'title_words': 'Unknown'},
        {'text': 'It happened in 1961.', 'graphic': {'type': 'year', 'value': 1961, 'label': 'Release'}}]}
    beats = board.build(job, planned, vis, 'n.wav', CV, None, None, 'mystery')['beats']
    statement, date = [beat['graphic'] for beat in beats if beat.get('graphic')]
    assert statement['text'] == 'We still cannot verify the story.'
    assert date['type'] == 'year' and date['value'] == 1961

    monkeypatch.setattr(graphics, '_font', lambda size: ImageFont.load_default(size=size))
    frames = list(graphics.frames(statement, 2, 240, 426))
    assert frames[0].size == (240, 426)
    assert frames[0].tobytes() != frames[1].tobytes()
