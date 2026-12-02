"""Phase 8.0 (B02, B03): the opt-in documentary_v2 profile - explicit selection only, an immutable snapshot, locked
pipelines, legacy jobs untouched, and fail-closed stages."""
import json

import pytest

from tests.conftest import add_job, fake_pipes, state
from sections.setup import profile

V2_YT = [{'id': 'factcheck', 'step': 'studio.stages_v2:factcheck', 'needs': ['ai'], 'retries': 0, 'timeout_min': 1}]
V2_TT = [{'id': 'translate', 'step': 'studio.stages_v2:translate', 'needs': ['ai'], 'retries': 0, 'timeout_min': 1}]
FACT = 'In April 1970 an oxygen tank exploded on Apollo 13. Engineers in Houston designed a fix for NASA.'


def pipes():
    return fake_pipes(youtube_doc_v2=V2_YT, tiktok_doc_v2=V2_TT)


def test_legacy_jobs_keep_their_pipeline_and_get_no_profile(studio):
    cfg, r = studio(pipes=pipes())
    folder = add_job(cfg, 'S20991231_1', script=FACT, subject='Apollo 13')       # factual words alone choose nothing
    r.discover()
    st = state(folder)
    assert [s['id'] for s in st['pipeline']] == ['voice', 'render', 'upload']
    assert not (folder / profile.FILE).exists()


def test_v2_job_gets_its_pipeline_and_an_immutable_snapshot(studio):
    cfg, r = studio(pipes=pipes())
    folder = add_job(cfg, 'S20991231_2', script=FACT, subject='Apollo 13', profile='documentary_v2', topic_kind='factual')
    r.discover()
    assert [s['id'] for s in state(folder)['pipeline']] == ['factcheck']
    snap = profile.load(folder)
    assert snap['profile_id'] == 'documentary_v2' and snap['profile_revision'] == 2 and snap['locale'] == 'en'
    assert snap['payload']['recipe_id'] == 'archive_short' and snap['payload']['topic_kind'] == 'factual'
    first = (folder / profile.FILE).read_text()
    r.discover()                                                                     # never rewritten
    assert (folder / profile.FILE).read_text() == first
    data = json.loads(first)
    data['payload']['grade'] = 'something else'
    (folder / profile.FILE).write_text(json.dumps(data))
    with pytest.raises(ValueError, match='changed after'):
        profile.load(folder)


def test_a_locked_legacy_video_is_not_migrated_by_a_later_profile_field(studio):
    cfg, r = studio(pipes=pipes())
    folder = add_job(cfg, 'S20991231_3', script=FACT)
    r.discover()
    job = cfg.daily / folder.parent.name / 'jobs' / 'S20991231_3.json'
    job.write_text(json.dumps({**json.loads(job.read_text()), 'profile': 'documentary_v2'}))
    r.discover()
    assert [s['id'] for s in state(folder)['pipeline']] == ['voice', 'render', 'upload'] and not (folder / profile.FILE).exists()


def test_unknown_profiles_are_refused_and_never_inferred():
    assert profile.requested({'subject': 'Apollo 13', 'script': FACT}) is None
    assert profile.requested({'profile': 'legacy'}) is None
    with pytest.raises(ValueError, match='unknown creative profile'):
        profile.requested({'profile': 'documentary_v9'})


def test_v2_factual_job_without_recipe_resolves_to_archive_sources_never_film():
    snap = profile.snapshot({'profile': 'documentary_v2', 'script': FACT, 'subject': 'Apollo 13'}, 'S1', 'en')
    assert snap['payload']['topic_kind'] == 'factual' and snap['payload']['recipe_id'] == 'archive_short'
    assert 'film' in snap['payload']['source_policy_detail']['excluded']
    long = profile.snapshot({'profile': 'documentary_v2', 'format': 'long', 'topic_kind': 'factual'}, 'L1', 'en')
    assert long['payload']['recipe_id'] == 'documentary_long'


def test_v2_stages_hold_until_implemented_and_hold_fiction_topics(tmp_path):
    from sections.engine.context import Hold
    from studio import stages_v2
    folder = tmp_path / 'S1'
    profile.write_snapshot(folder, {'profile': 'documentary_v2', 'recipe_id': 'film_commentary', 'script': 'The movie villain'}, 'en')
    ctx = type('C', (), {'dir': folder})()
    with pytest.raises(Hold, match='needs a factual topic'):
        stages_v2.render(ctx)
    folder2 = tmp_path / 'S2'
    profile.write_snapshot(folder2, {'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'en')
    with pytest.raises(Hold, match='needs the rendered video'):
        stages_v2.review(type('C', (), {'dir': folder2})())
    with pytest.raises(Hold, match='editorial lock'):
        stages_v2.render(type('C', (), {'dir': folder2})())      # render (8.3) refuses a script without an editorial lock


def test_canonical_hash_ignores_key_order_and_refuses_nan():
    assert profile.content_hash({'a': 1, 'b': [1, 2]}) == profile.content_hash({'b': [1, 2], 'a': 1})
    with pytest.raises(ValueError):
        profile.content_hash({'x': float('nan')})


def test_real_pipeline_file_declares_both_v2_pipelines_with_locks():
    from pathlib import Path
    pipes_real = json.loads((Path(__file__).resolve().parents[1] / 'studio' / 'pipeline.json').read_text(encoding='utf-8'))
    for name in ('youtube_doc_v2', 'tiktok_doc_v2'):
        ids = [s['id'] for s in pipes_real[name]]
        assert ids[-2] in ('package',) and ids[-1] in ('upload', 'schedule')
        assert all(s.get('needs') or s.get('inline') for s in pipes_real[name])
    assert pipes_real['youtube_doc_v2'][-1]['switch'] == 'publish' and pipes_real['tiktok_doc_v2'][-1]['switch'] == 'tiktok_post'


def test_heavy_work_waits_for_memory_and_disk_never_fails(monkeypatch):
    from studio import resources
    cfg = type('C', (), {'root': '.', 'foreign_locks': []})()
    gib = resources.GIB
    assert resources.check_admission(cfg, memory=12 * gib, disk=200e9) is None
    assert 'free memory' in resources.check_admission(cfg, memory=4 * gib, disk=200e9)
    assert 'disk space' in resources.check_admission(cfg, memory=12 * gib, disk=10e9)
    monkeypatch.setattr(resources, 'available_memory', lambda: None)
    assert resources.check_admission(cfg, disk=200e9) is None, 'an unknown memory reading never blocks by itself'


def test_engine_started_with_a_config_is_recognised_as_running():
    from sections.ui.process_scan import is_engine
    assert is_engine('python -m studio run') and is_engine('../.venv/bin/python -W ignore -m studio --config studio/pilot_v8.json run')
    assert not is_engine('python -m studio --config studio/pilot_v8.json retry S1') and not is_engine('python -m studio.step x run')
