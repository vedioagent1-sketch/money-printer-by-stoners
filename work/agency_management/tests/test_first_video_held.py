"""My channel step 6: a held video says why (the reviewer's points, worst first) and what the fix button redoes."""
import json

from onboarding.setup_flow import _held


def test_held_review_lists_reasons_worst_first_and_renders_again(tmp_path):
    (tmp_path / 'review.json').write_text(json.dumps([{'total': 70, 'defects': []}, {'total': 79.0, 'defects': [
        {'severity': 'low', 'note': 'poses repeat'}, {'severity': 'medium', 'note': 'words burned in'},
        {'severity': 'high', 'note': 'face cropped'}, {'severity': 'medium', 'note': ''}]}]))
    h = _held(tmp_path, 'review')
    assert h == {'redo': 'render', 'score': 79.0, 'reasons': ['face cropped', 'words burned in', 'poses repeat'], 'redraw': []}


def test_other_stopped_step_is_tried_again(tmp_path):
    assert _held(tmp_path, 'art') == {'redo': 'art', 'score': None, 'reasons': [], 'redraw': []}


def test_review_without_report_still_offers_the_fix(tmp_path):
    assert _held(tmp_path, 'review')['redo'] == 'render'


def test_pictures_set_aside_for_redrawing_start_again_from_the_art(tmp_path):
    (tmp_path / 'art' / 'inbox').mkdir(parents=True)
    (tmp_path / 'art' / 'inbox' / 'A1.png').write_bytes(b'x')          # already redrawn
    (tmp_path / 'art' / 'redraw.json').write_text(json.dumps({'keys': ['A1', 'K3']}))
    h = _held(tmp_path, 'review')
    assert (h['redo'], h['redraw']) == ('art', ['K3'])


def _first(tmp_path, stages):
    from types import SimpleNamespace
    from onboarding.store import Store
    store = Store(tmp_path)
    store.write_json('active.json', {'key': 'ch'})
    folder = tmp_path / 'video'
    (folder / 'reports').mkdir(parents=True)
    store.write_json('channels/ch/first_video.json', {'id': 'L1', 'topic': 'Doom', 'folder': str(folder)})
    (folder / 'state.json').write_text(json.dumps({'pipeline': [{'id': k} for k in stages], 'stages': stages}))
    return store, folder, SimpleNamespace(root=tmp_path)


def test_a_stop_the_engine_has_not_picked_up_shows_as_stopping(tmp_path):
    from onboarding.setup_flow import first_video_status
    store, folder, cfg = _first(tmp_path, {'research': {'status': 'done'}, 'script': {'status': 'running'}})
    assert first_video_status(store, cfg)['running'] is True
    (folder / 'reports' / 'script.result.json').write_text(json.dumps({'error': 'stopped by the owner', 'stopped': True}))
    st = first_video_status(store, cfg)
    assert st['stopping'] is True and st['running'] is False


def test_remake_saves_the_typed_picture_count_first(tmp_path, monkeypatch):
    import pytest
    from onboarding import setup_flow as f
    from studio import platforms, runner
    store, folder, cfg = _first(tmp_path, {'research': {'status': 'done'}, 'script': {'status': 'done'}})
    ran = []
    monkeypatch.setattr(runner, 'rerun_from', lambda v, sid, **kw: ran.append((sid, kw)))
    f.first_video_remake(store, cfg, 150)
    assert platforms.load(cfg)['youtube']['comic_images'] == 150 and ran == [('script', {'owner_remake': True})]
    with pytest.raises(ValueError):
        f.first_video_remake(store, cfg, 500)
    assert platforms.load(cfg)['youtube']['comic_images'] == 150
