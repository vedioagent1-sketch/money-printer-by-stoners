"""Platform capability scanner: read-only inventory, opt-in benchmark, no recipe unlocks without verified evidence."""
from pathlib import Path

from sections.platform import capabilities as cap
from sections.platform.capabilities import Evidence, Recipe, evaluate


def test_unknown_or_installed_evidence_never_unlocks_a_recipe():
    r = Recipe('t', (('a',),))
    assert evaluate(r, {}, 100)['status'] == 'locked'
    assert evaluate(r, {'a': Evidence('a', 'installed', 'present', 99)}, 100)['status'] == 'locked'


def test_and_of_or_groups_expiry_and_future_evidence():
    r = Recipe('t', (('a', 'b'), ('c',)))
    e = {k: Evidence(k, 'verified', 'passed', 99) for k in ('b', 'c')}
    res = evaluate(r, e, 100)
    assert res['status'] == 'eligible_for_pilot' and res['publication_authorized'] is False
    assert evaluate(r, e, 99 + 3600 + 1)['status'] == 'locked'          # expired
    assert not Evidence('a', 'verified', 'passed', 101).usable(100)     # from the future


def fake_machine(tmp_path: Path) -> tuple[Path, Path]:
    proc, sysr = tmp_path / 'proc', tmp_path / 'sys'
    proc.mkdir()
    (proc / 'meminfo').write_text('MemTotal: 16000000 kB\nMemAvailable: 1000 kB\nSwapTotal: 0 kB\n')
    (proc / 'cpuinfo').write_text('model name\t: Test CPU\n')
    card = sysr / 'class' / 'drm' / 'card0' / 'device'
    card.mkdir(parents=True)
    (card / 'vendor').write_text('0x8086\n')
    bat = sysr / 'class' / 'power_supply' / 'BAT0'
    bat.mkdir(parents=True)
    (bat / 'status').write_text('Discharging\n')
    (bat / 'capacity').write_text('42\n')
    zone = sysr / 'class' / 'thermal' / 'thermal_zone0'
    zone.mkdir(parents=True)
    (zone / 'temp').write_text('61000\n')
    return proc, sysr


def test_inventory_reads_only_local_facts(tmp_path):
    proc, sysr = fake_machine(tmp_path)
    info = cap.inventory(tmp_path, proc, sysr)
    assert info['cpu'] == 'Test CPU' and info['gpus'] == ['Intel']
    assert info['battery'] == {'status': 'Discharging', 'percent': 42} and info['max_temp_c'] == 61.0
    assert info['memory_bytes'] == {'MemTotal': 16000000 * 1024, 'MemAvailable': 1000 * 1024, 'SwapTotal': 0}


def test_unknown_sensors_stay_unknown(tmp_path):
    info = cap.inventory(tmp_path, tmp_path / 'noproc', tmp_path / 'nosys')
    assert info['max_temp_c'] is None and info['battery'] == {'status': 'none', 'percent': None} and info['cpu'] == 'unknown'


def test_benchmark_is_deferred_when_ram_is_low_and_runs_no_encoder(tmp_path, monkeypatch):
    proc, sysr = fake_machine(tmp_path)
    monkeypatch.setattr(cap, 'probe_encoders', lambda *_: (_ for _ in ()).throw(AssertionError('must not encode')))
    result = cap.scan(tmp_path, benchmark=True, proc=proc, sys_root=sysr)
    ev = result['evidence'][0]
    assert ev['status'] == 'degraded' and 'deferred' in ev['reason']
    assert all(r['status'] == 'locked' and r['publication_authorized'] is False for r in result['recipes'])
    text = cap.report(result)
    assert 'Test CPU' in text and 'Intel' in text and 'render.h264' in text


def test_failed_hardware_encoder_is_degraded_with_a_plain_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(cap.shutil, 'which', lambda name: '/usr/bin/' + name)

    def fake_encode(ffmpeg, ffprobe, folder, encoder, seconds):
        if encoder != 'libx264':
            raise OSError('no driver')
        return 2.5
    monkeypatch.setattr(cap, '_encode', fake_encode)
    out = {e.capability: e for e in cap.probe_encoders(tmp_path, seconds=5)}
    assert out['render.h264'].status == 'verified' and dict(out['render.h264'].metrics)['realtime_factor'] == 2.0
    assert out['render.h264_vaapi'].status == 'degraded' and 'Intel media driver' in out['render.h264_vaapi'].reason
    assert not list(tmp_path.glob('factory-probe-*'))                   # temporary folder removed


def test_missing_ffmpeg_locks_rendering(tmp_path, monkeypatch):
    monkeypatch.setattr(cap.shutil, 'which', lambda name: None)
    assert cap.probe_encoders(tmp_path)[0].status == 'locked'
