"""Capabilities, hardware and catalog (Phase 5): honest states, stored and ageing evidence, a deferred benchmark."""
import json
import time
from types import SimpleNamespace

import pytest

from sections.platform import capabilities as scanner
from sections.ui import capabilities_center as cc, context
from sections.ui.http import HttpError


def ev(cap, status, reason='r', age=0, ttl=3600):
    return {'capability': cap, 'status': status, 'reason': reason, 'checked_at': time.time() - age, 'ttl': ttl, 'metrics': []}


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    root.mkdir()
    monkeypatch.setattr(context, '_override', context.for_root(root))
    font = tmp_path / 'font.ttf'
    monkeypatch.setattr('sections.common.settings', lambda path=None: {'ffmpeg': 'ffmpeg', 'ffprobe': 'ffprobe', 'font': ''})
    monkeypatch.setattr(cc.shutil, 'which', lambda name: None)
    calls = []

    def fake_scan(workspace, benchmark=False, **kw):
        calls.append(benchmark)
        evidence = [ev('render.h264', 'installed', 'Run the optional benchmark to verify.')]
        if benchmark:
            evidence = [ev('render.h264', 'verified', '5 s encoded'), ev('render.h264_vaapi', 'degraded', 'vaapi failed'),
                        ev('render.h264_qsv', 'degraded', 'qsv failed')]
        return {'inventory': {'cpu': 'Test CPU', 'logical_cpus': 8}, 'evidence': evidence}
    monkeypatch.setattr(scanner, 'scan', fake_scan)
    return SimpleNamespace(root=root, calls=calls, font=font)


def test_nothing_scanned_is_shown_as_unknown_not_capable(ws):
    caps = cc.capabilities()
    assert caps['scanned_at'] is None and caps['stale'] is True and caps['evidence'] == []
    cat = cc.catalog()
    assert all(p['status'] == 'locked' for p in cat['profiles'])
    first = cat['profiles'][0]['missing'][0][0]
    assert first['status'] == 'unknown' and first['reason'] == 'not scanned yet' and first['unlock']
    assert all(p['publication_authorized'] is False for p in cat['profiles'])
    assert 'styles' in cat['options']                                   # the existing /api/caps choices, compatible


def test_scan_is_stored_and_ages(ws):
    out = cc.scan()
    assert ws.calls == [False] and out['inventory']['cpu'] == 'Test CPU'
    saved = json.loads((ws.root / '_studio' / cc.FILE).read_text())
    assert saved['scanned_at'] and {e['capability'] for e in saved['evidence']} >= {'render.h264', 'text.layout', 'tiktok.device'}
    render = next(e for e in cc.capabilities()['evidence'] if e['capability'] == 'render.h264')
    assert render['effective'] == 'installed'                           # FFmpeg found is not a verified render
    saved['evidence'] = [ev('render.h264', 'verified', age=7200)]       # an old benchmark
    (ws.root / '_studio' / cc.FILE).write_text(json.dumps(saved))
    render = cc.capabilities()['evidence'][0]
    assert render['stale'] and render['effective'] == 'stale'
    assert next(p for p in cc.catalog()['profiles'] if p['name'].startswith('Motion'))['status'] == 'locked'


def test_benchmark_failure_of_the_graphics_chip_keeps_the_software_encoder(ws):
    cc.scan(benchmark=True)
    cat = {p['name']: p for p in cc.catalog()['profiles']}
    accel = cat['Accelerated encoding (graphics chip)']
    assert accel['status'] == 'locked' and accel['missing'][0][0]['status'] == 'degraded'
    assert 'intel-media-va-driver' in accel['missing'][0][0]['unlock']
    render = next(e for e in cc.capabilities()['evidence'] if e['capability'] == 'render.h264')
    assert render['effective'] == 'verified'
    cc.scan()                                                            # a quick scan keeps the benchmark result
    assert next(e for e in cc.capabilities()['evidence'] if e['capability'] == 'render.h264')['effective'] == 'verified'


def test_benchmark_waits_while_the_engine_renders_and_runs_once(ws, monkeypatch):
    (ws.root / '_studio').mkdir(parents=True, exist_ok=True)
    (ws.root / '_studio' / 'cpu_busy.lock').write_text('123')
    for start in (lambda: cc.scan(benchmark=True), cc.start_benchmark):
        with pytest.raises(HttpError) as busy:
            start()
        assert busy.value.status == 409 and busy.value.code == 'engine_busy'
    assert ws.calls == []
    (ws.root / '_studio' / 'cpu_busy.lock').unlink()
    import threading
    gate = threading.Event()
    real = scanner.scan

    def slow(workspace, benchmark=False, **kw):
        gate.wait(3)
        return real(workspace, benchmark=benchmark)
    monkeypatch.setattr(scanner, 'scan', slow)
    op = cc.start_benchmark()
    assert op['status'] == 'running'
    with pytest.raises(HttpError) as twice:
        cc.start_benchmark()
    assert twice.value.code == 'scan_running'
    gate.set()
    for _ in range(50):
        if cc.operation(op['id'])['status'] != 'running':
            break
        time.sleep(0.05)
    assert cc.operation(op['id'])['status'] == 'succeeded'
    with pytest.raises(HttpError):
        cc.operation('000000000000')


def test_keys_fonts_and_phone_are_never_overstated(ws, monkeypatch, tmp_path):
    secret = 'abcdefghijklmnop1234'
    monkeypatch.setattr('sections.common.settings', lambda path=None: {'pexels_key': secret, 'pixabay_key': 'bad key',
                                                                      'font': str(tmp_path / 'missing.ttf')})
    out = cc.scan()
    by = {e['capability']: e for e in out['evidence']}
    assert by['assets.stock']['status'] == 'installed' and 'not verified' in by['assets.stock']['reason']
    assert by['text.layout']['status'] == 'locked' and by['tiktok.device']['status'] == 'locked'
    assert by['footage.generator']['status'] == 'locked' and 'Paid' not in by['footage.generator']['reason']
    assert secret not in json.dumps(out) and secret not in (ws.root / '_studio' / cc.FILE).read_text()
    monkeypatch.setattr(cc.shutil, 'which', lambda name: '/usr/bin/adb' if name == 'adb' else None)
    monkeypatch.setattr(cc.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='List of devices attached\nR58N\tunauthorized\n'))
    assert {e['capability']: e for e in cc.scan()['evidence']}['tiktok.device']['status'] == 'locked'
    monkeypatch.setattr(cc.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='List of devices attached\nR58N\tdevice\n'))
    assert {e['capability']: e for e in cc.scan()['evidence']}['tiktok.device']['status'] == 'verified'


def test_a_font_that_loads_is_verified(ws, monkeypatch):
    import shutil as real_shutil
    from tests.conftest import _test_font
    font = _test_font()
    if not font:
        pytest.skip('no TrueType font on this machine')
    monkeypatch.setattr('sections.common.settings', lambda path=None: {'font': font})
    assert real_shutil is not None
    assert {e['capability']: e for e in cc.scan()['evidence']}['text.layout']['status'] == 'verified'


def test_paid_footage_is_never_offered(ws):
    cc.scan(benchmark=True)
    footage = next(p for p in cc.catalog()['profiles'] if p['name'] == 'AI-generated footage')
    assert footage['status'] == 'locked' and 'Paid services are not used' in footage['missing'][0][0]['unlock']


def test_hardware_readings_are_cheap_and_real(ws):
    hw = cc.hardware()
    assert hw['cpus'] and isinstance(hw['load'], list) and hw['engine_busy'] is False
    assert hw['disk'].get('total_bytes', 0) > 0


def test_a_passed_benchmark_also_proves_the_qc_tools(ws):
    assert {e['capability']: e for e in cc.scan()['evidence']}['qc.tools']['status'] in ('installed', 'locked')
    by = {e['capability']: e for e in cc.scan(benchmark=True)['evidence']}
    assert by['qc.tools']['status'] == 'verified' and 'decoded' in by['qc.tools']['reason']
    assert by['graphics.local']['status'] == 'verified'


def test_local_models_are_installed_until_a_finished_video_proves_them(ws, monkeypatch):
    """Pilot 26 Nov: the scan never looked at the installed voices / Whisper / SigLIP. Files present = installed;
    a finished video whose technical QC passed = verified. Missing files = locked."""
    monkeypatch.setattr(cc, '_assets', lambda: {'voice_multi': True, 'whisper_en': True, 'whisper_multi': True, 'siglip2': False})
    monkeypatch.setattr(cc, '_voice_package', lambda: True)
    monkeypatch.setattr(cc, '_english_voice_model', lambda: True)
    by = {e['capability']: e for e in cc.scan()['evidence']}
    assert by['voice.tts']['status'] == 'installed' and by['voice.multilingual']['status'] == 'installed'
    assert by['captions.aligned']['status'] == 'installed' and by['pictures.match']['status'] == 'locked'
    assert all(p['status'] == 'locked' for p in cc.catalog()['profiles'] if p['name'] == 'German TikTok copy')

    def finished(folder, kind, lang, qc_pass=True):
        folder.mkdir(parents=True)
        (folder / 'state.json').write_text(json.dumps({'kind': kind, 'stages': {'voice': {'status': 'done'},
                                                                                'visuals': {'status': 'done'}}}))
        (folder / 'qc.json').write_text(json.dumps({'pass': qc_pass}))
        (folder / 'pro_job.json').write_text(json.dumps({'lang': lang}))
        for name in ('narration.wav', 'subtitles.srt', 'visuals.json'):
            (folder / name).write_text('x')
    finished(ws.root / 'TikTok' / 'S20991231_1_DE', 'tiktok', 'de', qc_pass=False)       # a failed export proves nothing
    assert {e['capability']: e for e in cc.scan()['evidence']}['voice.multilingual']['status'] == 'installed'
    finished(ws.root / 'Daily' / '2099-12-31' / 'S20991231_1', 'youtube', 'en')
    finished(ws.root / 'TikTok' / 'S20991231_2_DE', 'tiktok', 'de')
    by = {e['capability']: e for e in cc.scan()['evidence']}
    assert by['voice.tts']['status'] == 'verified' and 'S20991231_1' in by['voice.tts']['reason']
    assert by['voice.multilingual']['status'] == 'verified' and 'S20991231_2_DE' in by['voice.multilingual']['reason']
    assert by['captions.aligned']['status'] == 'verified'
    assert by['pictures.match']['status'] == 'locked', 'no proof without the model files'
