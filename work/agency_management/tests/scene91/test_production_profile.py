"""HMA production activation (1 Dec 2026): profile selection, the verified operating prerequisite (refused, never
silently downgraded), the in-run ceiling guard, SAFE / RESTRICTED-COOL fallback, cancellation with preserved work and
scratch cleanup, and the dashboard API."""
import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio.scene91 import containment, hma, parallel, production, profiles, supervisor
from studio.scene91 import run as run_mod

FIXTURE = Path(__file__).with_name('fixtures') / 'linear.json'


def _pstate(tmp_path, pct='81', no_turbo='0', status='active'):
    d = tmp_path / 'intel_pstate'
    d.mkdir(exist_ok=True)
    (d / 'max_perf_pct').write_text(pct + '\n')
    (d / 'no_turbo').write_text(no_turbo + '\n')
    (d / 'status').write_text(status + '\n')
    return d


# ---------------------------------------------------------------- selection
def test_hma_is_the_default_and_the_owner_choice_is_stored_only_in_its_own_file(tmp_path):
    assert production.settings(tmp_path)['profile'] == 'hma'
    production.select(tmp_path, 'safe', 'cooling service today', vaapi_env={'LIBVA_DRIVER_NAME': 'iHD'})
    s = production.settings(tmp_path)
    assert (s['profile'], s['reason'], s['vaapi_env']) == ('safe', 'cooling service today', {'LIBVA_DRIVER_NAME': 'iHD'})
    assert sorted(p.name for p in tmp_path.iterdir()) == [production.SETTINGS]
    production.select(tmp_path, 'hma')
    assert production.settings(tmp_path)['vaapi_env'] == {'LIBVA_DRIVER_NAME': 'iHD'}     # kept across changes
    with pytest.raises(ValueError):
        production.select(tmp_path, 'turbo-max')


def test_the_fallback_profiles_are_the_unchanged_restricted_profiles():
    assert production.FALLBACK == {'safe': profiles.RESTRICTED, 'restricted-cool': profiles.RESTRICTED_COOL}
    assert profiles.RESTRICTED.budget.cpu_quota_percent == 100 and profiles.RESTRICTED_COOL.budget.cpu_quota_percent == 50


# ---------------------------------------------------------------- prerequisite and guard
def test_the_ceiling_guard_accepts_only_the_qualified_configuration(tmp_path):
    assert production.ceiling_guard(_pstate(tmp_path)) is None
    assert 'max_perf_pct is 100' in production.ceiling_guard(_pstate(tmp_path, pct='100'))
    assert 'Turbo Boost is disabled' in production.ceiling_guard(_pstate(tmp_path, no_turbo='1'))
    assert 'not active' in production.ceiling_guard(_pstate(tmp_path, status='passive'))


def test_the_prerequisite_report_names_each_failing_condition_with_the_owner_fix(tmp_path, monkeypatch):
    monkeypatch.setattr(production, '_vaapi_probe', lambda env: (True, 'ok'))
    report = production.prerequisites({'LIBVA_DRIVER_NAME': 'iHD'}, pstate=_pstate(tmp_path, pct='100'))
    failing = {c['name']: c for c in report['checks'] if not c['ok']}
    assert not report['ok'] and 'turbo_ceiling' in failing
    assert failing['turbo_ceiling']['fix'] == production.OWNER_INSTRUCTIONS['before_session']
    assert {c['name'] for c in report['checks']} >= {'turbo_ceiling', 'turbo_boost', 'package_sensor', 'critical_limit',
                                                       'component_sensors', 'hardware_protection', 'host_memory',
                                                       'containment', 'media_driver'}


def test_an_unconfigured_or_wrong_media_driver_fails_the_prerequisite():
    assert production._vaapi_probe({})[0] is False
    assert production._vaapi_probe({'LIBVA_DRIVERS_PATH': '/nonexistent/dri'}) == (False, 'LIBVA_DRIVERS_PATH does not exist')


def test_the_hma_controller_stops_when_the_prerequisite_changes():
    problem = {'now': None}
    t = {'now': 0.0}
    sampler = SimpleNamespace(v=70.0, failures=0, last=0, halt=SimpleNamespace(is_set=lambda: False, set=lambda: None),
                              is_alive=lambda: True, mean=lambda now, span=1.0: 70.0, peak=lambda now, span=1.0: 70.0)
    p = hma.HardwareManagedPolicy(400, 200, clock=lambda: t['now'], sampler=sampler, set_quota=lambda q: None,
                                  find=lambda unit: None, start_sampler=False, read_components=dict,
                                  read_alarm=lambda: False, read_throttle=lambda: 0, guard=lambda: problem['now'])
    sample = SimpleNamespace(temperature=60, rss=0, swap=0, disk=0, throttle=0)
    t['now'], sampler.last = 1, 1
    assert p.reason(sample) is None
    problem['now'] = 'max_perf_pct is 100, the qualified value is 81'
    t['now'], sampler.last = 2, 2
    assert p.reason(sample) == 'prerequisite-changed: max_perf_pct is 100, the qualified value is 81'


# ---------------------------------------------------------------- workflow entry points
def test_hma_is_refused_without_its_prerequisite_and_never_silently_downgraded(tmp_path, monkeypatch):
    from studio.scene91 import episode
    called = []
    monkeypatch.setattr(production, 'prerequisites', lambda env: {'ok': False, 'checks': [
        {'name': 'turbo_ceiling', 'ok': False, 'problem': 'max_perf_pct is 100', 'fix': 'x'}]})
    monkeypatch.setattr(episode, 'render_hma', lambda *a, **k: called.append('hma'))
    monkeypatch.setattr(episode, 'render_segments', lambda *a, **k: called.append('segments'))
    with pytest.raises(production.PrerequisiteError, match='max_perf_pct is 100'):
        production.render_episode(tmp_path, {}, tmp_path, tmp_path, 'preview', {}, [], {})
    assert called == []
    runs = json.loads((tmp_path / production.STATUS).read_text())['runs']
    assert runs[-1]['refused'] and runs[-1]['problems'] == ['max_perf_pct is 100']
    with pytest.raises(production.PrerequisiteError):
        production.finish(tmp_path, 'assemble', {}, tmp_path / 's')


def test_safe_renders_through_the_unchanged_restricted_path(tmp_path, monkeypatch):
    from studio.scene91 import episode
    seen = {}

    def segments(*a, profile=None, **k):
        seen['profile'] = profile
        return {'complete': True, 'stopped': None, 'segments': [{'cache_hit': False}], 'clips': ['c']}
    monkeypatch.setattr(episode, 'render_segments', segments)
    production.select(tmp_path, 'safe')
    out = production.render_episode(tmp_path, {}, tmp_path, tmp_path, 'preview', {}, [], {})
    assert seen['profile'] is profiles.RESTRICTED and out['profile'] == 'safe' and out['complete']
    production.select(tmp_path, 'restricted-cool')
    production.render_episode(tmp_path, {}, tmp_path, tmp_path, 'preview', {}, [], {})
    assert seen['profile'] is profiles.RESTRICTED_COOL


# ---------------------------------------------------------------- real contained renders
needs_cgroup = pytest.mark.skipif(bool(containment.available()), reason='no delegated cgroup')


@pytest.fixture
def ws(tmp_path, monkeypatch, render_host):
    w = tmp_path / 'ws'
    w.mkdir()
    (w / '.scene91-isolated').touch()
    monkeypatch.setattr(run_mod, 'LOCK_DIR', tmp_path)
    monkeypatch.setattr(supervisor, 'fresh_package_temp', lambda: 55.0)
    monkeypatch.setattr(hma, 'fresh_package_temp', lambda: 55.0)
    return w


def _scenes(tmp_path, n):
    base = json.loads(FIXTURE.read_text())
    out = []
    for k in range(n):
        p = tmp_path / f'p{k}.json'
        p.write_text(json.dumps(dict(base, seed=base.get('seed', 0) + 50 + k, sceneId=f'p{k}')))
        out.append(p)
    return out


def _small(guard):
    import dataclasses
    return dataclasses.replace(parallel.HARDWARE_MANAGED_ADAPTIVE, workers=2, timeout_s=120, stagger_s=0.1, guard=guard,
                               budget=containment.Budget(memory_max=1024**3, cpu_quota_percent=200, tasks_max=80),
                               max_quota=200, window_memory=64 * 1024**2)


@needs_cgroup
def test_a_ceiling_change_during_rendering_stops_safely_keeps_completed_work_and_leaves_no_scratch(ws, tmp_path):
    t0 = time.monotonic()
    before = set(Path('/dev/shm').glob('scene91-*'))
    changed = _small(lambda: 'max_perf_pct is 100, the qualified value is 81' if time.monotonic() - t0 > 2.5 else None)
    out = parallel.render_batch(_scenes(tmp_path, 10), 'preview', ws, changed)
    assert not out['complete'] and out['stopped'].startswith('prerequisite-changed')
    left = subprocess.run(['pgrep', '-f', r'^\S*python\S* -m studio\.scene91\.parallel worker '], capture_output=True,
                          text=True, check=False).stdout
    assert left.strip() == '' and set(Path('/dev/shm').glob('scene91-*')) <= before
    kept = ['clip' in w for w in out['windows']]
    rerun = parallel.render_batch(_scenes(tmp_path, 10), 'preview', ws, _small(lambda: None))
    assert rerun['complete'] and [w['cache_hit'] for w in rerun['windows']] == kept      # cache recovery


# ---------------------------------------------------------------- dashboard
@pytest.fixture
def dash(studio, monkeypatch):
    from sections.ui import context
    cfg, _ = studio()
    monkeypatch.setattr(context, '_override', context.Workspace(Path(cfg.path), 'test', Path(cfg.root),
                                                                Path(cfg.tiktok_root), False, cfg))
    cfg.studio_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(production, '_vaapi_probe', lambda env: (False, 'no Intel media-driver environment is configured'))
    return cfg


def test_the_dashboard_shows_the_blocked_hma_state_and_the_owner_can_switch_to_safe(dash):
    from sections.ui import audit
    from sections.ui import engine_center as ec
    from sections.ui.http import HttpError
    r = ec.render_profile()
    assert r['profile'] == 'hma' and not r['ready'] and r['state'].startswith('blocked')
    assert any(c['name'] == 'media_driver' and not c['ok'] for c in r['prerequisites']['checks'])
    assert r['instructions']['before_session'].startswith('echo 81') and 'scratch' in r
    r = ec.select_render_profile({'profile': 'safe', 'reason': 'no ceiling today'})
    assert r['profile'] == 'safe' and r['ready'] and r['prerequisites'] is None
    assert audit.read(5, 'render.profile')[0]['after'] == 'safe'
    with pytest.raises(HttpError):
        ec.select_render_profile({'profile': 'max'})


@needs_cgroup
def test_cancellation_kills_the_batch_publishes_finished_windows_and_removes_scratch(ws, tmp_path):
    """SIGTERM during an HMA render (as the owner's cancel would send) is handled cleanly by production.cancellable."""
    import os
    import signal
    before = set(Path('/dev/shm').glob('scene91-*'))
    scenes = _scenes(tmp_path, 12)
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    results = evidence / parallel.RESULTS

    def completed():
        if not results.exists():
            return set()
        # The writer may be in the middle of appending the next row.
        rows = results.read_text().splitlines(keepends=True)
        return {row['key'] for line in rows if line.endswith('\n')
                and 'render_s' in (row := json.loads(line))}

    def cancel_after_verified_window():
        if completed():
            os.kill(os.getpid(), signal.SIGTERM)
        return {}

    with pytest.raises(KeyboardInterrupt, match='signal 15'), production.cancellable():
        parallel.render_batch(scenes, 'preview', ws, _small(lambda: None),
                              evidence=evidence, extra=cancel_after_verified_window)
    left = subprocess.run(['pgrep', '-f', r'^\S*python\S* -m studio\.scene91\.parallel worker '], capture_output=True,
                          text=True, check=False).stdout
    assert left.strip() == '' and set(Path('/dev/shm').glob('scene91-*')) <= before
    finished = completed()
    assert 0 < len(finished) < len(scenes)
    rerun = parallel.render_batch(scenes, 'preview', ws, _small(lambda: None))
    assert rerun['complete']
    hits = {w['key'] for w in rerun['windows'] if w['cache_hit']}
    # A window can be staged atomically just before the signal and before its log row.
    assert finished <= hits
    assert len(hits) < len(scenes)


def test_a_cancelled_fallback_run_is_recorded_for_the_dashboard(tmp_path, monkeypatch):
    from studio.scene91 import episode

    def interrupted(*a, **k):
        raise KeyboardInterrupt('cancelled by signal 15')
    monkeypatch.setattr(episode, 'render_segments', interrupted)
    production.select(tmp_path, 'safe')
    with pytest.raises(KeyboardInterrupt):
        production.render_episode(tmp_path, {}, tmp_path, tmp_path, 'preview', {}, [], {})
    last = json.loads((tmp_path / production.STATUS).read_text())['runs'][-1]
    assert last['profile'] == 'safe' and last['stopped'].startswith('cancelled')


def test_render_result_and_thermal_summary_persist_before_any_later_stage(tmp_path, monkeypatch):
    from studio.scene91 import episode
    prod = tmp_path / 'production'

    def segments(*a, **k):
        return {'complete': True, 'stopped': None, 'segments': [{'cache_hit': False}], 'clips': ['c'],
                'telemetry': {'emergency': {'emergency_peak_c': 79.0, 'seconds_at_or_above_c': {'90': 0.0}}}}
    monkeypatch.setattr(episode, 'render_segments', segments)
    production.select(tmp_path, 'safe')
    production.render_episode(tmp_path, {}, tmp_path, prod, 'preview', {}, [], {})
    saved = json.loads((prod / 'render-preview.json').read_text())
    assert saved['clips'] == ['c'] and saved['telemetry']['emergency']['emergency_peak_c'] == 79.0
    last = json.loads((tmp_path / production.STATUS).read_text())['runs'][-1]
    assert last['emergency_peak_c'] == 79.0 and last['report'].endswith('render-preview.json')


def test_assets_outside_the_workspace_store_are_refused_before_rendering(tmp_path, monkeypatch):
    from studio.scene91 import episode
    called = []
    monkeypatch.setattr(episode, 'render_segments', lambda *a, **k: called.append(1))
    production.select(tmp_path, 'safe')
    (tmp_path / 'assets' / 'plate').mkdir(parents=True)
    (tmp_path / 'assets' / 'plate' / 'asset.json').write_text('{}')
    cast = {'records': {'arm': {}}}
    with pytest.raises(ValueError, match=r"workspace store .*\['arm'\]"):
        production.render_episode(tmp_path, {}, tmp_path, tmp_path, 'preview', {}, [], {'plate': {}},
                                  casts={'theo': cast})
    assert called == []
