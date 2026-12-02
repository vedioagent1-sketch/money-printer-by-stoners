"""The dashboard reads and acts on the engine's effective configuration and data folders (sections/ui/context.py)."""
import json
import os
import time

import pytest

from sections.ui import context


@pytest.fixture
def configs(tmp_path, monkeypatch):
    """A production-like config and a shadow config with their own roots; the cache starts empty."""
    monkeypatch.setattr(context, '_override', None)
    monkeypatch.setattr(context, '_cached', None)
    monkeypatch.delenv('FACTORY_DATA', raising=False)
    prod, shadow = tmp_path / 'studio.json', tmp_path / 'shadow.json'
    prod.write_text(json.dumps({'root': str(tmp_path / 'prod'), 'tiktok_root': str(tmp_path / 'prod' / 'TikTok')}))
    shadow.write_text(json.dumps({'root': str(tmp_path / 'shadow'), 'tiktok_root': str(tmp_path / 'shadow-tt')}))
    monkeypatch.setattr('studio.config.DEFAULT', prod)
    return tmp_path, prod, shadow


def test_default_custom_and_shadow_roots(configs, monkeypatch):
    tmp, prod, shadow = configs
    monkeypatch.delenv('STUDIO_CONFIG', raising=False)
    ws = context.current()
    assert ws.root == tmp / 'prod' and ws.tiktok == tmp / 'prod' / 'TikTok' and ws.daily == tmp / 'prod' / 'Daily'
    assert not ws.shadow
    monkeypatch.setenv('STUDIO_CONFIG', str(shadow))
    ws = context.current()
    assert ws.root == tmp / 'shadow' and ws.tiktok == tmp / 'shadow-tt' and ws.shadow
    assert ws.extra == tmp / 'shadow' / 'Extra' and ws.studio_dir == tmp / 'shadow' / '_studio'


def test_factory_data_moves_all_data(configs, monkeypatch):
    tmp, prod, _ = configs
    monkeypatch.delenv('STUDIO_CONFIG', raising=False)
    assert context.data() == tmp / 'prod'
    monkeypatch.setenv('FACTORY_DATA', str(tmp / 'second'))
    assert context.data() == tmp / 'second' and context.tiktok() == tmp / 'second' / 'TikTok'


def test_configuration_change_is_picked_up(configs, monkeypatch):
    tmp, prod, _ = configs
    monkeypatch.delenv('STUDIO_CONFIG', raising=False)
    first = context.current()
    time.sleep(0.01)
    prod.write_text(json.dumps({'root': str(tmp / 'moved'), 'tiktok_root': str(tmp / 'moved' / 'TikTok')}))
    os.utime(prod, ns=(time.time_ns(), time.time_ns() + 1_000_000))
    second = context.current()
    assert second.revision != first.revision and second.root == tmp / 'moved'


def test_invalid_configuration_is_an_error_not_production(configs, monkeypatch):
    tmp, prod, _ = configs
    bad = tmp / 'broken.json'
    bad.write_text('{not json')
    monkeypatch.setenv('STUDIO_CONFIG', str(bad))
    with pytest.raises(context.WorkspaceError, match='broken.json is invalid'):
        context.current()
    monkeypatch.setenv('STUDIO_CONFIG', str(tmp / 'missing.json'))
    with pytest.raises(context.WorkspaceError, match='cannot be read'):
        context.current()


def test_dashboard_finds_videos_only_in_its_own_root(configs, monkeypatch):
    from sections.ui import routes_media
    tmp, prod, shadow = configs
    for root in ('prod', 'shadow'):
        (tmp / root / 'Daily' / '2099-12-31' / 'S20991231_1').mkdir(parents=True)
    monkeypatch.setenv('STUDIO_CONFIG', str(shadow))
    assert routes_media.find_folder('S20991231_1') == tmp / 'shadow' / 'Daily' / '2099-12-31' / 'S20991231_1'
    monkeypatch.delenv('STUDIO_CONFIG')
    assert routes_media.find_folder('S20991231_1') == tmp / 'prod' / 'Daily' / '2099-12-31' / 'S20991231_1'


def test_no_hard_coded_output_folders_in_the_dashboard():
    from pathlib import Path
    ui = Path(context.__file__).parent
    offenders = [f'{p.name}:{n}' for p in ui.glob('*.py') for n, line in enumerate(p.read_text().splitlines(), 1)
                 if "/ 'outputs'" in line]
    assert offenders == []


def test_engine_starts_the_dashboard_with_its_own_configuration(monkeypatch, tmp_path):
    from sections.engine import chores
    started = {}
    monkeypatch.setattr(chores.socket, 'create_connection', lambda *a, **k: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(chores.subprocess, 'Popen', lambda args, **kw: started.update(kw['env']))
    cfg = type('Cfg', (dict,), {'__getattr__': dict.get})(root=tmp_path / 'shadow', path=str(tmp_path / 'shadow.json'))
    chores.dashboard_tick(cfg)
    assert started['FACTORY_DATA'] == str(tmp_path / 'shadow') and started['STUDIO_CONFIG'] == str(tmp_path / 'shadow.json')
