"""Tests never write into real data (Phase 9.1 repair, 28 Nov 2026: a run under the local studio.json, whose explicit
``base`` takes precedence over FACTORY_DATA, wrote fake order ids into the qualification data). See tests/isolation.py."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from sections.ui import context, routes_orders
from studio import config
from tests import isolation

AGENCY = Path(__file__).resolve().parents[1]
REPO_CONFIG = AGENCY / 'studio' / 'studio.json'
TEMP = os.path.realpath(tempfile.gettempdir())


def _in_temp(path):
    p = os.path.realpath(str(path))
    return p.startswith(TEMP + os.sep)


def test_the_session_resolves_only_isolated_data():
    assert Path(os.environ['STUDIO_CONFIG']) != REPO_CONFIG and Path(config.DEFAULT) != REPO_CONFIG
    assert os.environ['FACTORY_TEST_ISOLATION'] == '1'
    cfg = config.load()
    for key in ('root', 'tiktok_root', 'reserve_root', 'legacy_log'):
        assert _in_temp(cfg[key]), key
    assert not any(cfg['switches'][s] for s in ('publish', 'tiktok', 'tiktok_post'))
    context.use(None)
    assert _in_temp(context.data())
    assert _in_temp(routes_orders.CUSTOM_DIR)


def test_real_data_roots_are_protected():
    """The on-disk studio.json's roots (whatever local override, including an explicit base) and the project's own
    outputs folder are on the guard's list."""
    assert isolation.blocked(config.PROJECT / 'outputs' / 'CustomRequests' / 'x.json')
    assert isolation.blocked(config.AGENCY / 'Factory_Log.jsonl')
    raw = json.loads(REPO_CONFIG.read_text(encoding='utf-8'))
    base = Path(raw.get('base') or config.PROJECT)
    root = Path(raw.get('root', 'outputs'))
    root = root if root.is_absolute() else base / root
    assert isolation.blocked(root / '_studio' / 'requests' / 'some-request-id')
    assert not isolation.blocked(Path(tempfile.gettempdir()) / 'anything')


def test_the_write_guard_refuses_every_kind_of_write(tmp_path):
    live = tmp_path / 'live'
    live.mkdir()
    (live / 'kept.json').write_text('{}')
    isolation.protect_dir(live)
    try:
        with isolation.expect_blocked():
            attempts = [lambda: (live / 'a.txt').write_text('x'),
                        lambda: os.close(os.open(live / 'b', os.O_CREAT | os.O_EXCL | os.O_WRONLY)),
                        lambda: (live / 'kept.json').open('a'),
                        lambda: (live / 'sub').mkdir(),
                        lambda: (live / 'c').touch(),
                        lambda: os.replace(tmp_path / 'outside', live / 'moved'),
                        lambda: os.remove(live / 'kept.json')]
            (tmp_path / 'outside').write_text('x')
            for attempt in attempts:
                with pytest.raises(PermissionError, match='test isolation'):
                    attempt()
            assert (live / 'kept.json').open().read() == '{}'          # reading stays allowed
        assert sorted(p.name for p in live.iterdir()) == ['kept.json']
    finally:
        for p in isolation._norm(live):
            isolation.PROTECTED_DIRS.remove(p)


def _write_config(path, raw):
    path.write_text(json.dumps(raw), encoding='utf-8')
    return path


def test_a_config_with_an_explicit_base_outside_temp_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_DATA', str(tmp_path / 'redirect'))
    cf = _write_config(tmp_path / 'studio.json', {'base': '/nonexistent-live-factory', 'root': 'outputs/Qual'})
    with pytest.raises(RuntimeError, match='test isolation: root /nonexistent-live-factory/outputs/Qual'):
        config.load(cf)


def test_base_precedence_over_factory_data_is_unchanged(tmp_path, monkeypatch):
    """Production behaviour is preserved: an explicit base still wins over FACTORY_DATA."""
    monkeypatch.setenv('FACTORY_DATA', str(tmp_path / 'redirect'))
    cf = _write_config(tmp_path / 'studio.json', {'base': str(tmp_path / 'install'), 'root': 'outputs/Qual'})
    cfg = config.load(cf)
    assert cfg.root == tmp_path / 'install' / 'outputs' / 'Qual'
    monkeypatch.delenv('FACTORY_TEST_ISOLATION')
    live = _write_config(tmp_path / 'live.json', {'base': '/nonexistent-live-factory', 'root': 'outputs/Qual'})
    assert config.load(live).root == Path('/nonexistent-live-factory/outputs/Qual')   # resolved, nothing written


@pytest.mark.parametrize('shape', ['on_disk', 'committed', 'local_with_base'])
def test_representative_configs_cannot_reach_real_data(tmp_path, shape):
    """Isolated copies of the shapes this checkout uses: the studio.json on disk, the committed production shape
    (relative roots under the project) and the local qualification shape (explicit base)."""
    if shape == 'on_disk':
        raw = json.loads(REPO_CONFIG.read_text(encoding='utf-8'))
    elif shape == 'committed':
        raw = {'root': 'outputs', 'tiktok_root': 'outputs/TikTok', 'reserve_root': 'outputs/Reserve',
               'legacy_log': 'work/agency_management/Factory_Log.jsonl'}
    else:
        raw = {'root': 'outputs/Qual_v8', 'base': '/home/someone/faceless-video-factory'}
    cf = _write_config(tmp_path / 'copy.json', raw)
    with pytest.raises(RuntimeError, match='test isolation'):
        config.load(cf)


def test_worker_subprocesses_inherit_the_fail_closed_guard(tmp_path):
    cf = _write_config(tmp_path / 'studio.json', {'base': '/nonexistent-live-factory', 'root': 'outputs'})
    run = subprocess.run([sys.executable, '-c', f'from studio import config; config.load({str(cf)!r})'],
                         cwd=AGENCY, capture_output=True, text=True, env={**os.environ, 'PYTHONPATH': str(AGENCY)})
    assert run.returncode != 0 and 'test isolation' in run.stderr


def test_order_request_ids_land_in_isolated_data():
    rid = 'isolation-check-' + os.urandom(4).hex()
    assert routes_orders.first_request(rid) is True
    held = context.data() / '_studio' / 'requests' / rid
    assert held.is_file() and _in_temp(held)
    assert routes_orders.first_request(rid) is False                       # duplicate-order safeguard unchanged


# --- closure fix (28 Nov): explicit authorised roots, protected checkouts anywhere, symlinks, boundaries -------------

@pytest.fixture
def no_redirect(monkeypatch):
    """The session's FACTORY_DATA moves every base-less config into the isolated folder; these tests judge the
    config's own paths."""
    monkeypatch.delenv('FACTORY_DATA', raising=False)

def test_explicit_authorised_roots_are_required(tmp_path, monkeypatch, no_redirect):
    cf = _write_config(tmp_path / 'studio.json', {'root': str(tmp_path / 'data')})
    assert config.load(cf).root == tmp_path / 'data'                      # pytest's tmp_path is authorised
    monkeypatch.delenv('FACTORY_TEST_ROOTS')
    with pytest.raises(RuntimeError, match='no authorised test data roots'):
        config.load(cf)


def test_the_system_temp_directory_alone_is_not_authorised(tmp_path, no_redirect):
    elsewhere = Path(tempfile.mkdtemp(prefix='not-authorised-'))          # in /tmp, but no authorised root
    try:
        cf = _write_config(tmp_path / 'studio.json', {'root': str(elsewhere / 'data')})
        with pytest.raises(RuntimeError, match='outside the authorised test roots'):
            config.load(cf)
    finally:
        elsewhere.rmdir()


def test_a_checkout_inside_a_temp_directory_keeps_its_outputs_protected(tmp_path, monkeypatch, no_redirect):
    """The defect found in the clean-checkout verification: a checkout under /tmp passed its own outputs/ as test
    data. Simulated here with a checkout inside the authorised pytest folder itself."""
    checkout = tmp_path / 'checkout'
    (checkout / 'outputs').mkdir(parents=True)
    monkeypatch.setattr(config, 'PROJECT', checkout)
    for raw in ({'root': 'outputs'}, {'base': str(checkout), 'root': 'outputs/Qual_v8'}, {'root': str(checkout)}):
        cf = _write_config(tmp_path / 'studio.json', raw)
        with pytest.raises(RuntimeError, match='reaches protected data'):
            config.load(cf)


def test_symlinks_are_resolved_before_any_decision(tmp_path, monkeypatch, no_redirect):
    checkout = tmp_path / 'checkout'
    (checkout / 'outputs').mkdir(parents=True)
    monkeypatch.setattr(config, 'PROJECT', checkout)
    (tmp_path / 'alias').symlink_to(checkout / 'outputs', target_is_directory=True)
    with pytest.raises(RuntimeError, match='reaches protected data'):
        config.load(_write_config(tmp_path / 'a.json', {'root': str(tmp_path / 'alias' / 'x')}))
    outside = Path(tempfile.mkdtemp(prefix='not-authorised-'))
    try:
        (tmp_path / 'door').symlink_to(outside, target_is_directory=True)
        with pytest.raises(RuntimeError, match='outside the authorised test roots'):
            config.load(_write_config(tmp_path / 'b.json', {'root': str(tmp_path / 'door' / 'data')}))
    finally:
        outside.rmdir()


def test_containment_is_component_wise_not_a_string_prefix(tmp_path, monkeypatch, no_redirect):
    monkeypatch.setenv('FACTORY_TEST_ROOTS', str(tmp_path / 'auth'))
    monkeypatch.setenv('FACTORY_TEST_PROTECTED', str(tmp_path / 'auth' / 'live'))
    load = lambda root: config.load(_write_config(tmp_path / 'c.json', {'root': str(root)}))   # noqa: E731
    assert load(tmp_path / 'auth' / 'data').root == tmp_path / 'auth' / 'data'
    assert load(tmp_path / 'auth' / 'live-copy').root == tmp_path / 'auth' / 'live-copy'
    with pytest.raises(RuntimeError, match='outside the authorised test roots'):
        load(tmp_path / 'auth-evil')
    with pytest.raises(RuntimeError, match='reaches protected data'):
        load(tmp_path / 'auth' / 'live' / 'x')
    with pytest.raises(RuntimeError, match='reaches protected data'):
        load(tmp_path / 'auth')                                            # a root that contains protected data


def test_the_write_guard_uses_the_same_boundaries(tmp_path):
    live = tmp_path / 'live'
    live.mkdir()
    (tmp_path / 'door').symlink_to(live, target_is_directory=True)
    isolation.protect_dir(live)
    try:
        (tmp_path / 'live-other').mkdir()
        (tmp_path / 'live-other' / 'ok.txt').write_text('fine')            # a sibling with the same prefix
        with isolation.expect_blocked():
            with pytest.raises(PermissionError, match='test isolation'):
                (tmp_path / 'door' / 'through-symlink.txt').write_text('x')
        assert list(live.iterdir()) == []
    finally:
        for p in isolation._norm(live):
            isolation.PROTECTED_DIRS.remove(p)


def test_production_loading_needs_no_test_roots(tmp_path, monkeypatch):
    for name in ('FACTORY_TEST_ISOLATION', 'FACTORY_TEST_ROOTS', 'FACTORY_TEST_PROTECTED'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv('FACTORY_DATA', raising=False)
    cf = _write_config(tmp_path / 'studio.json', {'base': '/srv/factory', 'root': 'outputs'})
    cfg = config.load(cf)
    assert cfg.root == Path('/srv/factory/outputs') and cfg.reserve_root == Path('/srv/factory/outputs/Reserve')
