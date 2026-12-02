"""Phase 8.10b: the channel's pinned voice + style choice really reaches every production stage - the writer, the
director, the picture research, the voice, the render, the sound and the independent creative review - and a video
without a choice keeps the original behaviour. No AI, no network, no model is used."""
import json

import pytest

from sections.setup import presets, profile

HYBRID = {'voice': 'kokoro_michael', 'styles': {'cinematic': .5, 'investigative': .5}, 'version': 1}
JOB = {'profile': 'documentary_v2', 'topic_kind': 'factual', 'title': 'Apollo 13', 'creative_prefs': HYBRID}
BEATS = [{'id': 'b01', 'text': 'An oxygen tank burst.', 'purpose': 'hook', 'claims': ['c01']},
         {'id': 'b02', 'text': 'The filters did not fit.', 'purpose': 'complication', 'claims': ['c02']}]
SHOTS = [{'shot_id': 'b01-s01', 'beat_id': 'b01', 'purpose': 'establish', 'kind': 'clip', 'start_frame': 0, 'end_frame': 60},
         {'shot_id': 'b02-s01', 'beat_id': 'b02', 'purpose': 'evidence', 'kind': 'still', 'start_frame': 60,
          'end_frame': 120}]


@pytest.fixture
def pinned(tmp_path):
    folder = tmp_path / 'S1'
    profile.write_snapshot(folder, JOB, 'en')
    return folder, profile.load(folder)


def test_the_choice_is_frozen_in_the_video(pinned):
    _, snap = pinned
    c = snap['payload']['creative']
    assert c['voice']['id'] == 'kokoro_michael' and c['weights'] == {'cinematic': .5, 'investigative': .5}
    plain = profile.snapshot({k: v for k, v in JOB.items() if k != 'creative_prefs'}, 'S2', 'en')
    assert 'creative' not in plain['payload'], 'no choice anywhere: the original look, unchanged'


def test_writer_gets_the_channel_style(tmp_path, monkeypatch):
    from onboarding import service
    from onboarding.store import Store
    from sections.writing import documentary, run
    store = Store(tmp_path)
    presets.choose(store.channel_dir('ch'), HYBRID)
    monkeypatch.setattr(service, 'active', lambda s: 'ch')
    brief = run._channel_style(type('Cfg', (), {'root': tmp_path})())
    assert brief.startswith('50% Cinematic: vivid and urgent') and '50% Investigative: curious and precise' in brief
    p = documentary.prompt('Apollo 13', 'S1', 50, style=brief)
    assert json.dumps({'channel_style': brief})[1:-1] in p
    monkeypatch.setattr(service, 'active', lambda s: None)
    assert run._channel_style(type('Cfg', (), {'root': tmp_path})()) == ''


def test_director_gets_the_visual_style(pinned):
    from sections.planning import director
    _, snap = pinned
    p = director.prompt({'title': 'Apollo 13', 'claims': []}, BEATS, snap)
    assert '"visual_style": {"weights": {"cinematic": 0.5, "investigative": 0.5}' in p
    assert 'moving footage' in p and 'evidence photos' in p
    plain = profile.snapshot({k: v for k, v in JOB.items() if k != 'creative_prefs'}, 'S2', 'en')
    assert '"visual_style":' not in director.prompt({'title': 'Apollo 13', 'claims': []}, BEATS, plain)


def test_research_asks_nasa_film_for_authentic_footage(pinned, monkeypatch):
    import sys
    import types
    from sections.pictures import assets_v2
    from studio import stages_v2
    from studio.pro import recipe_sources
    folder, _ = pinned
    (folder / 'pro_job.json').write_text(json.dumps({'title': 'Apollo 13'}))
    (folder / 'directed_plan.json').write_text(json.dumps({'inputs': {'script_hash': 'h'}, 'shots': []}))
    (folder / 'editorial.json').write_text(json.dumps({'inputs': {'script_hash': 'h'}}))
    (folder / 'beats.json').write_text(json.dumps({'beats': BEATS}))
    asked = []
    monkeypatch.setitem(sys.modules, 'comic_video', types.SimpleNamespace(FF='ffmpeg'))
    def require_visual_repair_lock(ctx, *, repairing_stage):
        assert repairing_stage == 'visuals'

    monkeypatch.setattr(stages_v2, 'require_lock', require_visual_repair_lock)
    monkeypatch.setattr(stages_v2, '_archives_reachable', lambda *a, **k: {})
    monkeypatch.setattr(recipe_sources, 'nasa_film', lambda spec, n, out, job=None: asked.append(('film', spec)) or ([], ['film.mp4']))
    monkeypatch.setattr(recipe_sources, 'archives', lambda spec, n, out, job=None: asked.append(('stills', spec)) or (['still.jpg'], []))

    def decide(plan, beats, d, find, rank, ff=None, bans=None):
        got = find({'source': 'archive', 'role': 'authentic_footage', 'query': 'Apollo 13 launch', 'shot_id': 'b01-s01'},
                   d / 'b01-s01')
        assert got == ['film.mp4', 'still.jpg'], 'archive film first, stills of the same subject as candidates'
        raise RuntimeError('stop here')
    monkeypatch.setattr(assets_v2, 'decide', decide)
    ctx = type('C', (), {'dir': folder})()
    with pytest.raises(RuntimeError, match='stop here'):
        stages_v2.visuals(ctx)
    assert asked[0] == ('film', {'queries': ['Apollo 13 launch']})


def test_voice_uses_the_chosen_engine(pinned, tmp_path):
    from studio.pro import narration_v2
    folder, _ = pinned
    v = narration_v2.voice_config(folder, 'en')
    assert v['engine'] == 'kokoro' and v['params']['voice'] == 'am_michael' and narration_v2.unit_for(v) == 'beat'
    with pytest.raises(SystemExit, match='no de voice'):
        narration_v2.voice_config(folder, 'de')
    plain = tmp_path / 'S2'
    profile.write_snapshot(plain, {k: v for k, v in JOB.items() if k != 'creative_prefs'}, 'en')
    assert narration_v2.voice_config(plain, 'en')['id'] == 'chatterbox_sentences'


def test_render_and_sound_follow_the_style_per_shot(pinned):
    from studio.pro import sound_v2, style_v2
    _, snap = pinned
    look = style_v2.Look(snap['payload']['creative'], BEATS, 108, 192)
    assert [look.style_of(s) for s in SHOTS] == ['cinematic', 'investigative']
    assert look.render_cfg(SHOTS[0])['film'] == 'band' and look.render_cfg(SHOTS[1])['still'] == 'evidence'
    ev = sound_v2.events(look, SHOTS, 30)
    assert ('whoosh_soft', pytest.approx(60 / 30 - .35)) in ev, 'the investigative shot gets its own cut sound'
    assert ('boom_soft', 2.0) in ev and ('heartbeat', pytest.approx(2.1)) in ev, 'investigative complication'
    assert snap['payload']['creative']['blend']['bed'] == ['drone_pulse', 'pad_ticks']
    single = style_v2.Look(presets.resolve({'voice': 'kokoro_michael', 'styles': {'cinematic': 1}}), BEATS, 108, 192)
    assert {single.style_of(s) for s in SHOTS} == {'cinematic'}


def test_creative_review_knows_the_ordered_look(pinned):
    from sections.review import creative_v2 as cq
    from studio.pro import creative_review_v2
    _, snap = pinned
    tl = {'style': {'per_shot': {'b01-s01': 'cinematic', 'b02-s01': 'investigative'}}}
    choice = creative_review_v2.creative_choice(snap['payload'], tl)
    assert choice['voice']['id'] == 'kokoro_michael' and choice['lead_style'] == 'cinematic'
    assert choice['styles']['investigative']['render']['still'] == 'evidence' and choice['style_per_shot'] == tl['style']['per_shot']
    p = cq.prompt({'language': 'en', 'creative_choice': choice})
    assert '"creative_choice"' in p and 'style_per_shot' in p and 'ignores the order is a defect' in p
    assert cq.REVIEWER_REVISION == 'p8-creative-4'
    assert creative_review_v2.creative_choice({}, tl) is None
    assert '"creative_choice"' not in cq.prompt({'language': 'en', 'creative_choice': None})
