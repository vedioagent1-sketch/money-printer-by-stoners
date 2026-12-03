
import json

import pytest

from studio import platforms
from studio.config import Config


def test_legacy_explicitly_distinct_from_missing_configured_plan(tmp_path):
    cfg = Config(root=tmp_path)
    assert cfg.launched()
    onb = tmp_path / 'onboarding'
    ch = onb / 'channels' / 'series'
    ch.mkdir(parents=True)
    (ch / 'channel.json').write_text('{}')
    assert not cfg.launched()
    active = onb / 'active.json'
    active.write_text('{unfinished')
    assert not cfg.launched()
    active.write_text('{"key":null}')
    assert not cfg.launched()
    active.write_text('{"key":null,"legacy":true}')
    assert cfg.launched()
    active.write_text('{"key":"series"}')
    go = onb / 'launch.json'
    go.write_text('{"approved":"false","key":"series"}')
    assert not cfg.launched()
    go.write_text('{"approved":true,"key":"other series"}')
    assert not cfg.launched()
    go.write_text('{"approved":true,"key":"series"}')
    assert cfg.launched()


@pytest.mark.parametrize("bad", ['{unfinished','[]','false','{"youtube":{"post":"false"}}','{"youtube":[]}', '{"youtube":{"post":0}}'])
def test_damaged_platform_settings_never_raise_or_enable_youtube(tmp_path, bad):
    cfg = Config(root=tmp_path)
    f = platforms.path(cfg)
    f.write_text(bad)
    assert not platforms.allows(cfg, 'publish')


def test_valid_partial_config_and_approved_explicit_setting_still_load(tmp_path):
    cfg = Config(root=tmp_path)
    platforms.path(cfg).write_text(json.dumps({'youtube': {'post': True, 'make': True, 'comic_clips': 3}}))
    assert platforms.allows(cfg, 'publish')
    assert platforms.load(cfg)['youtube']['comic_clips'] == 3


def test_comic_watched_is_bound_to_reviewed_export_and_account(tmp_path, monkeypatch):
    import hashlib
    from onboarding import setup_flow
    from onboarding.store import Store
    from studio import preflight

    cfg = Config(root=tmp_path)
    store = Store(tmp_path)
    store.write_json('active.json', {'key':'sample'})
    folder = cfg.daily/'2099-01-01'/'L20990101_1'
    folder.mkdir(parents=True)
    store.write_json('channels/sample/first_video.json', {'id':folder.name,'folder':str(folder)})
    video = folder/'video.mp4'
    video.write_bytes(b'first')
    account=['UC-example-test-one']
    monkeypatch.setattr(preflight,'destination',lambda _:account[0])
    sha = hashlib.sha256(b'first').hexdigest()
    def st(status):
        (folder/'state.json').write_text(json.dumps({'pipeline':[{'id':'review'}], 'stages':{'review':{'status':status}}}))
    def review(digest, decision='PASS'):
        (folder/'creative_qc.json').write_text(json.dumps({'video_sha256':digest,'score':{'decision':decision}}))
    st('skipped');review(sha)
    assert setup_flow.first_video_status(store,cfg)['state'] == 'failed'
    st('done');review(sha,'HOLD')
    assert setup_flow.first_video_status(store,cfg)['state'] == 'failed'
    review(sha)
    assert setup_flow.first_video_status(store,cfg)['video_sha256'] == sha
    with pytest.raises(ValueError,match='changed'):
        setup_flow.first_video_good(store,cfg,'stale-page')
    assert setup_flow.first_video_good(store,cfg,sha)['state'] == 'good'
    now = setup_flow.watched_first_binding(store,'sample')
    store.write_json('launch.json',{'approved':True,'key':'sample','comic_binding':now})
    assert cfg.launched()
    account[0]='UC-example-test-two'
    assert not cfg.launched()
    assert setup_flow.first_video_status(store,cfg)['state'] == 'ready'
    account[0]='UC-example-test-one'
    video.write_bytes(b'new export')
    assert setup_flow.first_video_status(store,cfg)['state'] == 'failed'
    assert not cfg.launched()
