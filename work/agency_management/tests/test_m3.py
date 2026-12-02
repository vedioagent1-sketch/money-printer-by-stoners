"""Milestone 3: targeted tool discovery, isolated benchmarks, and fair learning from results."""
import pytest

from onboarding import benchmark, learn, tools
from onboarding.models import Label
from tests.test_onboarding import laptop


# ------------------------------------------------------------------------------------------- tool discovery
def test_concrete_gap_finds_candidates_and_installs_nothing():
    got = tools.discover('offline German caption timing', laptop())
    assert got[0]['id'] == 'whisper_cpp' and all(c['installed'] is False for c in got)
    assert all(c['upstream'].startswith('https://') and c['licence'] for c in got)


def test_labels_follow_this_machine():
    no_gpu = {c['id']: c['label'] for c in tools.discover('generate image illustration ai image', laptop())}
    assert no_gpu['comfyui'] == Label.MISSING.value and no_gpu['hf_zerogpu'] == Label.ONLINE_WITH_LIMITS.value
    gpu = {c['id']: c['label'] for c in tools.discover('generate image illustration', laptop(cuda=True))}
    assert gpu['comfyui'] == Label.WORTH_TESTING.value


def test_vague_gap_is_refused():
    with pytest.raises(ValueError):
        tools.discover('video', laptop())


# ----------------------------------------------------------------------------------------------- benchmarks
def test_benchmark_records_time_memory_disk_and_validity(tmp_path):
    results = tmp_path / 'bench.json'
    r = benchmark.run('encode_h264_software', results)
    if not r['ok'] and 'not found' in r.get('error', ''):
        assert 'install it first' in r['error']                     # a clear result on a machine without FFmpeg
        pytest.skip('FFmpeg not installed here')
    assert r['ok'] and r['seconds'] > 0 and r['temp_disk_mb'] > 0
    assert r['peak_ram_mb'] is None or r['peak_ram_mb'] > 1
    assert 'encode_h264_software' in results.read_text(encoding='utf-8')


def test_benchmark_waits_while_production_renders(tmp_path):
    with pytest.raises(benchmark.Busy):
        benchmark.run('encode_h264_software', tmp_path / 'b.json', production_busy=lambda: True)


def test_missing_hardware_encoder_fails_cleanly(tmp_path):
    r = benchmark.run('encode_h264_nvenc', tmp_path / 'b.json')         # no NVIDIA GPU on the reference laptop
    assert r['ok'] is False or r['seconds'] >= 0                        # never an exception, always a record


# ---------------------------------------------------------------------------------------------------- learning
def row(i, views, age=2, fmt='short', **variables):
    return {'id': f'v{i}', 'format': fmt, 'age_days': age, 'views': views, 'variables': variables}


def test_compares_only_same_age_and_same_format():
    rows = [row(1, 900, look='noir'), row(2, 99999, age=14, look='noir'), row(3, 50000, fmt='long', look='noir')]
    r = learn.compare(rows, 'look')
    assert r['videos'] == 1 and r['groups'][0]['median'] == 900


def test_small_samples_never_produce_a_verdict():
    rows = [row(i, 1000 + i, look='noir') for i in range(2)] + [row(9, 50, look='cold')]
    r = learn.compare(rows, 'look')
    assert r['verdict'] is None and any('too few' in n for n in r['notes'])


def test_clear_winner_with_enough_videos():
    rows = [row(i, 2000 + i, look='noir', hook='q') for i in range(5)] + [row(10 + i, 300 + i, look='cold', hook='q') for i in range(5)]
    r = learn.compare(rows, 'look')
    assert r['verdict'].startswith('look=noir beat cold') and learn.lessons([r]) == [r['verdict']]


def test_rows_join_snapshot_and_jobs_by_title_with_age_at_snapshot():
    snap = {'at': '2026-11-21T06:40', 'rows': [
        {'id': 'A', 'title': "The Eagles Weren't a Taxi #Shorts", 'v': 1382, 'd': '2026-11-20'},
        {'id': 'B', 'title': 'Unknown video', 'v': 5, 'd': '2026-11-20'}]}
    jobs = [{'title': "The Eagles Weren't a Taxi #Shorts", 'format': 'short', 'hook_type': 'question', 'ending_type': 'debate'}]
    rows = learn.rows_from_factory(snap, jobs)
    assert rows == [{'id': 'A', 'format': 'short', 'age_days': 1.28, 'views': 1382,
                     'variables': {'hook_type': 'question', 'ending_type': 'debate'}}]


def test_two_variables_changed_at_once_is_reported_not_credited():
    rows = [row(i, 2000, look='noir', hook='question') for i in range(5)] + [row(10 + i, 300, look='cold', hook='statistic') for i in range(5)]
    r = learn.compare(rows, 'look')
    assert r['verdict'] is None and any('also differ in hook' in n for n in r['notes'])
