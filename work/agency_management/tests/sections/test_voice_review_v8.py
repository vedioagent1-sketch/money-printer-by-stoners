"""Phase 8.9 listening workflow: verdicts bound to the exact take, stale on a new take, refused for a changed take,
regenerate bounded and routed through the engine, a held video continues when nothing is open, every action
counted as a manual intervention. Speech recognition output is shown as a hint only."""
import json

import pytest

from sections.ui import voice_review
from sections.ui.http import HttpError
from studio import interventions


def save(path, data):
    path.write_text(json.dumps(data), encoding='utf-8')


@pytest.fixture
def video(tmp_path):
    save(tmp_path / 'narration_manifest.json', {'narration_sha256': 'N1', 'segments': [
        {'id': 'd01-01', 'audio_sha256': 'A1', 'start': 0.0, 'end': 4.7, 'display': 'Die Mondfähre hielt.',
         'spoken': 'Die Mondfähre hielt.', 'attempts': 1}]})
    save(tmp_path / 'alignment.json', {'flags': [
        {'kind': 'substituted', 'segment': 'd01-01', 'expected': 'mondfähre', 'heard': 'mondferde', 'severity': 'critical'},
        {'kind': 'needs_listening', 'segment': 'd01-01', 'term': 'Mondfähre', 'severity': 'unverified'}], 'segments': []})
    save(tmp_path / 'state.json', {'pipeline': [{'id': s} for s in ('voice', 'align', 'render', 'review', 'upload')],
                                   'stages': {'voice': {'status': 'done'}, 'align': {'status': 'failed', 'error': 'HELD: voice'},
                                              'render': {'status': 'pending'}, 'review': {'status': 'pending'},
                                              'upload': {'status': 'pending'}}, 'status': 'failed'})
    return tmp_path


def test_review_shows_flagged_words_with_their_segment_and_asr_only_as_a_hint(video):
    r = voice_review.review(video, 'tiktok/S1_DE')
    f = r['segments'][0]['flags'][0]
    assert r['open_items'] == 2 and f['term'].lower() == 'mondfähre' and f['asr_heard'] == 'mondferde' and f['verdict'] is None
    assert 'not proof' in r['note'] and r['audio_url'].startswith('/api/v2/voice/audio?job=tiktok/S1_DE')


def test_accept_is_bound_to_the_take_and_continues_the_held_video(video):
    with pytest.raises(HttpError) as e:
        voice_review.decide(video, {'segment': 'd01-01', 'term': 'Mondfähre', 'verdict': 'ok', 'audio_sha256': 'OLD'})
    assert e.value.status == 409, 'a verdict for a take the owner did not hear is refused'
    out = voice_review.decide(video, {'segment': 'd01-01', 'term': 'mondfähre', 'verdict': 'ok', 'audio_sha256': 'A1'})
    assert out['recorded']['audio_sha256'] == 'A1' and out['recorded']['by'] == 'owner (dashboard)'
    assert out['continued'][:1] == ['align'], 'nothing blocking any more: the held align stage runs again'
    assert voice_review.review(video, 'x')['open_items'] == 0
    assert [i['kind'] for i in interventions.load(video)] == ['listening_verdict']
    m = json.loads((video / 'narration_manifest.json').read_text())
    m['segments'][0]['audio_sha256'] = 'A2'                          # a new take
    save(video / 'narration_manifest.json', m)
    f = voice_review.review(video, 'x')['segments'][0]['flags'][0]
    assert f['verdict'] is None and f['stale_verdict'], 'a new take needs a new verdict'


def test_regenerate_is_bounded_and_uses_the_engine(video, monkeypatch):
    from studio import runner
    calls = []
    monkeypatch.setattr(runner, 'rerun_from', lambda v, stage: calls.append(stage) or [stage, 'align', 'render'])
    out = voice_review.regenerate(video, {'segment': 'd01-01', 'audio_sha256': 'A1'})
    assert calls == ['voice'] and out['runs_again'][0] == 'voice'
    rec = json.loads((video / 'voice_listening.json').read_text())
    assert rec['regenerate'][0] == {**rec['regenerate'][0], 'segment': 'd01-01', 'audio_sha256': 'A1'}
    m = json.loads((video / 'narration_manifest.json').read_text())
    m['segments'][0]['attempts'] = 3                    # automatic repairs spent theirs: the owner still has takes
    save(video / 'narration_manifest.json', m)
    (video / 'voice_listening.json').unlink()
    assert voice_review.regenerate(video, {'segment': 'd01-01', 'audio_sha256': 'A1'})['runs_again'][0] == 'voice'
    m['segments'][0]['attempts'] = 6
    save(video / 'narration_manifest.json', m)
    with pytest.raises(HttpError, match='6 takes'):
        voice_review.regenerate(video, {'segment': 'd01-01', 'audio_sha256': 'A1'})


def test_whole_narration_verdict_binds_to_the_narration_hash(video):
    voice_review.decide(video, {'segment': 'all', 'term': 'x', 'verdict': 'ok', 'audio_sha256': 'N1'})
    assert voice_review.review(video, 'x')['whole']['verdict'] == 'ok'
    m = json.loads((video / 'narration_manifest.json').read_text())
    m['narration_sha256'] = 'N2'
    save(video / 'narration_manifest.json', m)
    w = voice_review.review(video, 'x')['whole']
    assert w['verdict'] is None and w['stale']
