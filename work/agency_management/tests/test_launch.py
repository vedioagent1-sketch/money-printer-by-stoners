"""Pilots and publishing stay apart: nothing posts until channel, plan, a watched pilot and the owner's launch exist."""
import json

import pytest

import config as personal
from onboarding import service
from onboarding.channel import PlanError
from onboarding.store import Store
from studio import config
from tests.test_onboarding import draft


def cfg_for(tmp_path):
    cf = tmp_path / 'studio.json'
    cf.write_text(json.dumps({'base': str(tmp_path), 'root': 'out'}))
    return config.load(cf)


def test_original_installation_publishes_as_before(tmp_path):
    assert cfg_for(tmp_path).on('publish') is True


def test_chosen_plan_blocks_publishing_until_launch(tmp_path, monkeypatch):
    cfg = cfg_for(tmp_path)
    store = Store(cfg.root)
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    service.activate(store, key)
    assert cfg.on('publish') is False and cfg.on('tiktok_post') is False

    monkeypatch.setattr(personal, 'CONFIGURED', False)                  # independent of this PC's real config.local.json
    with pytest.raises(PlanError, match='channel connected'):          # nothing connected, no pilot yet
        service.launch(store, True)
    monkeypatch.setattr(personal, 'CONFIGURED', True)
    monkeypatch.setattr(personal, 'CHANNEL', 'UC' + 'x' * 22)
    with pytest.raises(PlanError, match='pilot watched'):
        service.launch(store, True)

    pilot = store.channel_dir(key) / 'pilots' / 'P20991231_120000'
    pilot.mkdir(parents=True)
    (pilot / 'pilot.json').write_text(json.dumps({'id': 'P20991231_120000', 'ok': True}))
    status = service.launch(store, True)
    assert status['publishing'] is True and cfg.on('publish') is True

    service.launch(store, False)                                          # the owner can always stop it again
    assert cfg.on('publish') is False


def test_the_tiktok_on_file_never_overrides_launch_approval_or_platform_settings(tmp_path):
    from studio import platforms
    flag = tmp_path / 'TikTok_ON'
    flag.write_text('')
    cf = tmp_path / 'studio.json'
    cf.write_text(json.dumps({'base': str(tmp_path), 'root': 'out', 'tiktok_flag': 'TikTok_ON'}))
    cfg = config.load(cf)
    assert cfg.on('tiktok_post') is True                                  # original installation, flag present
    store = Store(cfg.root)
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    service.activate(store, key)
    assert cfg.on('tiktok_post') is False and cfg.on('tiktok') is True    # not launched: makes copies, posts nothing
    store.write_json('launch.json', {'approved': True, 'key': key})
    platforms.save(cfg, {'tiktok': {'post': False}})
    assert cfg.on('tiktok_post') is False                                 # the dashboard's "Keep, don't post" wins
    platforms.save(cfg, {})
    assert cfg.on('tiktok_post') is True
    flag.unlink()
    assert cfg.on('tiktok_post') is False and cfg.on('tiktok') is False   # the pause file still pauses


def test_launch_is_tied_to_the_plan_it_approved(tmp_path, monkeypatch):
    cfg = cfg_for(tmp_path)
    store = Store(cfg.root)
    a, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    b, _ = service.plan_channel(store, 'woodworking', ask=lambda _: draft())
    service.activate(store, a)
    store.write_json('launch.json', {'approved': True, 'key': a})
    assert cfg.on('publish') is True
    service.activate(store, b)                                            # a different plan was never approved
    assert cfg.on('publish') is False
