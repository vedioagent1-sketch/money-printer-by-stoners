"""Synthetic frames, samples and captions cover the actual helpers without starting media jobs."""
import importlib
import numpy as np
from PIL import Image
import pytest

from sections.platform.paths import add_import_paths


def media(name):
    add_import_paths()
    return importlib.import_module(name)


def test_dead_space_is_counted_at_edges_and_black_export_fails(monkeypatch):
    qc = media('visual_qc')
    varied = np.random.default_rng(11).integers(0, 255, (72, 72), dtype=np.uint8)
    assert qc.dead_share(varied) == 0
    varied[:18] = 0
    assert qc.dead_share(varied) == pytest.approx(.25)
    samples = [np.zeros((72,72,3), dtype=np.uint8) for _ in range(12)]
    monkeypatch.setattr(qc, 'sample_frames', lambda *_: (samples, list(range(12))))
    monkeypatch.setattr(qc, 'stale_runs', lambda *_: (0.0, 0.0))
    result = qc.analyse('synthetic', samples=12)
    assert not result['visual_pass'] and result['black_bar_share_mean'] == 1
    assert any('Black bars' in issue for issue in result['fail_reasons'])


def test_stock_search_key_and_relevance():
    footage = media('footage')
    assert footage.real_key('use your free key here') == ''
    assert footage.real_key('abc123-abc123-abc123') == 'abc123-abc123-abc123'
    assert footage.relevance('red comic book', 'old red comic book pages') > footage.relevance('red comic book', 'city bus')


def test_tts_writes_float_wav(tmp_path):
    import soundfile
    tts = media('tts_chatterbox')
    out = tmp_path / 'voice.wav'
    samples = np.linspace(-.25, .25, 48000, dtype=np.float32)
    tts.write_wav(str(out), samples, 24000)
    info = soundfile.info(out)
    output, rate = soundfile.read(out, dtype='float32')
    assert (info.subtype, info.channels, rate) == ('FLOAT', 1, 24000)
    np.testing.assert_array_equal(samples, output)


def test_thumbnail_checks_text_and_face(monkeypatch):
    thumbnail = media('thumbnail')
    monkeypatch.setattr(thumbnail, 'faces', lambda _: [(750, 80, 220, 300)])
    image = Image.new('RGB', (thumbnail.W, thumbnail.H), (220, 135, 65))
    assert thumbnail.qc(image, [(20,25,500,250)], 170, True)['pass']
    bad = thumbnail.qc(image, [(1100,640,1220,715)], 80, True)
    assert not bad['pass']
    assert not bad['checks']['text_clear_of_timestamp'] and not bad['checks']['text_readable_on_phone']


def test_tiktok_caption_prefers_metadata_and_refuses_bare_title():
    import tiktok_schedule
    assert tiktok_schedule.post_text({'description':'A clue | KI-Stimme #Marvel'}) == 'A clue  #Marvel'
    with pytest.raises(RuntimeError, match='no hashtags'):
        tiktok_schedule.post_text({'title':'Bare title'})


def test_picture_section_reports_progress(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from sections.pictures.run import visuals
    from studio.pro import matchcheck, visuals as legacy_visuals

    def build(*args, progress, **kwargs):
        progress('Searching stills', 1, 'named scene')
        return {'on_topic': 'one shot', 'beats': []}

    monkeypatch.setattr(legacy_visuals, 'build', build)
    monkeypatch.setattr(matchcheck, 'verify', lambda *_: {'kept': 1, 'rejected': 0, 'cards': 0})
    ctx = SimpleNamespace(dir=tmp_path, job=lambda: {})
    assert 'one shot' in visuals(ctx)
    state = json.loads((tmp_path / 'visual_activity.json').read_text())
    assert state['shot'] == 1 and state['query'] == 'named scene'
