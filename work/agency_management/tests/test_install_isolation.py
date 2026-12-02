"""Two installations on one computer never see each other's engine or data."""
import json
import os

from sections.ui import process_scan as dashboard
from studio import config


def test_factory_data_moves_all_engine_data(tmp_path, monkeypatch):
    cf = tmp_path / 'studio.json'
    cf.write_text(json.dumps({'root': 'outputs'}))
    monkeypatch.setenv('FACTORY_DATA', str(tmp_path / 'demo'))
    cfg = config.load(cf)
    assert cfg.root == tmp_path / 'demo' and cfg.tiktok_root == tmp_path / 'demo' / 'TikTok'
    assert cfg.studio_dir == tmp_path / 'demo' / '_studio'


def test_dashboard_only_counts_its_own_engine(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_DATA', str(tmp_path))
    other_engine = {'pid': 111, 'cmd': 'python -m studio run'}            # another installation's engine
    monkeypatch.setattr(dashboard, 'processes', lambda: [other_engine])
    assert dashboard.engine_alive() is False                               # no lock of ours: not ours
    (tmp_path / '_studio').mkdir()
    (tmp_path / '_studio' / 'runner.lock').write_text('222')
    assert dashboard.engine_alive() is False                               # our lock names a different pid
    monkeypatch.setattr(dashboard, 'processes', lambda: [other_engine, {'pid': 222, 'cmd': 'python -m studio run'}])
    assert dashboard.engine_alive() is True
    assert os.environ['FACTORY_DATA'] == str(tmp_path)
