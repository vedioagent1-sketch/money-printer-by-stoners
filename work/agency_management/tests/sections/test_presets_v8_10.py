"""Phase 8.10 creative presets: every voice and style is kept, channels choose independently, videos freeze the choice."""
import json

import pytest

from sections.setup import presets, profile
from sections.voice import segments


def test_all_five_voices_and_three_styles_are_registered_with_previews():
    cat = presets.catalog()
    assert [v['number'] for v in cat['voices']] == [1, 2, 3, 4, 5]
    assert [s['id'] for s in cat['styles']] == ['cinematic', 'explainer', 'investigative']
    assert all(v['preview'].startswith('voices/') and v['engine'] in ('chatterbox', 'kokoro', 'piper') for v in cat['voices'])
    assert all(s['preview'].startswith('styles/') for s in cat['styles'])
    assert presets.voice('kokoro_michael')['params'] == {'voice': 'am_michael', 'speed': 0.92, 'lang': 'en-us'}


def test_choice_is_validated_normalised_and_versioned_per_channel(tmp_path):
    a, b = tmp_path / 'channel-a', tmp_path / 'channel-b'
    with pytest.raises(ValueError, match='unknown voice'):
        presets.choose(a, {'voice': 'nope', 'styles': {'cinematic': 1}})
    with pytest.raises(ValueError, match='at least one'):
        presets.choose(a, {'voice': 'kokoro_michael', 'styles': {}})
    with pytest.raises(ValueError, match='between 0 and 1'):
        presets.choose(a, {'voice': 'kokoro_michael', 'styles': {'cinematic': 2}})
    first = presets.choose(a, {'voice': 'kokoro_michael', 'styles': {'cinematic': .3, 'investigative': .3}})
    assert first['styles'] == {'cinematic': .5, 'investigative': .5} and first['version'] == 1
    second = presets.choose(a, {'voice': 'piper_cori', 'styles': {'explainer': 1}})
    assert second['version'] == 2 and presets.current(a)['voice'] == 'piper_cori'
    assert json.loads((a / presets.PREFS_FILE).read_text())['history'][0]['voice'] == 'kokoro_michael'
    assert presets.current(b)['version'] == 0                       # another channel is untouched (default)


def test_hybrid_uses_each_style_where_it_serves_the_story():
    w = {'cinematic': .5, 'investigative': .5}
    assert presets.pick_style(w, 'hook', 'establish') == 'cinematic'
    assert presets.pick_style(w, 'complication', 'evidence') == 'investigative'
    assert presets.pick_style({'cinematic': .9, 'investigative': .1}, 'complication', 'evidence') == 'cinematic'
    r = presets.resolve({'voice': 'kokoro_michael', 'styles': w, 'version': 3})
    assert r['voice']['engine'] == 'kokoro' and r['prefs_version'] == 3 and r['blend']['grain'] == pytest.approx(.06)
    assert r['blend']['caption'] == presets.style(r['lead_style'])['render']['caption']


def test_videos_freeze_the_choice_and_old_videos_are_unchanged(tmp_path):
    job = {'profile': 'documentary_v2', 'topic_kind': 'factual'}
    assert 'creative' not in profile.snapshot(job, 'S1', 'en')['payload']                  # no choice saved: as before
    prefs = {'voice': 'kokoro_michael', 'styles': {'cinematic': .5, 'investigative': .5}, 'version': 1}
    snap = profile.write_snapshot(tmp_path, job, 'en', prefs)
    assert snap['payload']['creative']['voice']['id'] == 'kokoro_michael'
    later = {'voice': 'piper_cori', 'styles': {'explainer': 1}, 'version': 2}
    again = profile.write_snapshot(tmp_path, job, 'en', later)                              # immutable per video
    assert again['payload']['creative']['voice']['id'] == 'kokoro_michael' and profile.load(tmp_path)
    pinned = profile.snapshot({**job, 'creative_prefs': later}, 'S2', 'en', prefs)['payload']['creative']
    assert pinned['voice']['id'] == 'piper_cori'                                            # a sample pins its own


def test_paragraph_voices_get_one_take_per_beat_and_keep_the_script():
    beats = [{'id': 'b01', 'text': 'Two days out, an oxygen tank exploded. The crew lived.'},
             {'id': 'b02', 'text': 'But the air itself became the danger.'}]
    by_sentence = segments.plan(beats, 'en', unit='sentence')
    by_beat = segments.plan(beats, 'en', unit='beat')
    assert len(by_beat) == 2 and [s['id'] for s in by_beat] == ['b01-01', 'b02-01'] and len(by_sentence) >= 2
    assert ' '.join(s['display'] for s in by_beat).split() == ' '.join(b['text'] for b in beats).split()
    with pytest.raises(ValueError):
        segments.plan(beats, 'en', unit='word')


def test_voice_config_follows_the_video_snapshot(tmp_path):
    from studio.pro import narration_v2
    job = {'profile': 'documentary_v2', 'topic_kind': 'factual'}
    profile.write_snapshot(tmp_path, job, 'en', {'voice': 'kokoro_michael', 'styles': {'cinematic': 1}, 'version': 1})
    cfg = narration_v2.voice_config(tmp_path, 'en')
    assert cfg['engine'] == 'kokoro' and narration_v2.unit_for(cfg) == 'beat'
    with pytest.raises(SystemExit, match='no de voice'):
        narration_v2.voice_config(tmp_path, 'de')
    old = tmp_path / 'old'
    profile.write_snapshot(old, job, 'en')
    assert narration_v2.voice_config(old, 'en')['engine'] == 'chatterbox'
    assert narration_v2.unit_for(narration_v2.voice_config(old, 'en')) == 'sentence'


def test_qualification_sample_is_short_marked_and_never_published(tmp_path):
    job = {'profile': 'documentary_v2', 'topic_kind': 'factual', 'sample_seconds': [18, 24]}
    pay = profile.snapshot(job, 'Q1', 'en')['payload']
    assert pay['target_seconds'] == [18, 24] and pay['qualification_sample'] is True
    with pytest.raises(ValueError, match='between 10 and 30'):
        profile.snapshot({**job, 'sample_seconds': [5, 60]}, 'Q1', 'en')
    assert 'qualification_sample' not in profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S', 'en')['payload']


# ---------------------------------------------------------------- Phase 8.10b preset qualification
def test_voice_for_another_language_is_refused_plainly(tmp_path):
    with pytest.raises(ValueError, match='speaks only English.*German'):
        presets.choose(tmp_path, {'voice': 'kokoro_michael', 'styles': {'cinematic': 1}}, languages=['en', 'de'])
    assert presets.choose(tmp_path, {'voice': 'chatterbox_paragraph', 'styles': {'cinematic': 1}},
                          languages=['en', 'de'])['version'] == 1


def test_missing_model_and_preview_are_reported_plainly(tmp_path):
    empty_models, data = tmp_path / 'models', tmp_path / 'data'
    probs = presets.voice_problems('piper_cori', ['en'], data, empty_models)
    assert probs['errors'] == ['Piper · British female (en_GB-cori-high): the voice model is not installed on this '
                               'computer (missing en_GB-cori-high.onnx) - run "python install_assets.py --only voice_piper"']
    assert 'listening sample is missing' in probs['warnings'][0]
    with pytest.raises(ValueError, match='not installed'):
        presets.choose(tmp_path / 'ch', {'voice': 'kokoro_heart', 'styles': {'cinematic': 1}}, check_install=True,
                       models=empty_models)
    cat = presets.catalog(data, ['en'], empty_models)
    assert [v['available'] for v in cat['voices']] == [True, True, False, False, False]
    assert all('preview video is missing' in s['problems']['warnings'][0] for s in cat['styles'])
    (data / 'presets' / 'styles').mkdir(parents=True)
    (data / 'presets' / 'styles' / 'cinematic.mp4').write_bytes(b'x')
    assert presets.style_problems('cinematic', data)['warnings'] == []


def test_installer_downloads_every_local_voice_model_with_a_checksum():
    import install_assets
    files = {d.name: (u, h) for item in ('voice_kokoro', 'voice_piper') for u, d, h in install_assets.ASSETS[item][2]}
    for engine, parts in presets.MODEL_FILES.items():
        for p in parts:
            url, sha = files[p[-1]]
            assert url.startswith('https://') and len(sha) == 64, p
            assert presets.INSTALL_ITEM[engine] in install_assets.ASSETS


def test_engine_load_failure_is_a_plain_message(monkeypatch, tmp_path):
    from studio.pro import narration_v2
    monkeypatch.setattr(narration_v2, 'models_dir', lambda: tmp_path)
    monkeypatch.setattr(narration_v2, '_MODEL', {})
    with pytest.raises(narration_v2.VoiceUnavailable, match='kokoro voice model is not installed.*voice_kokoro'):
        narration_v2.model('en', 'kokoro')
