"""Live work screen (Phase 7 leftovers found in the 26 Nov pilot): readable step names, the worker's log line in plain
words, and a CPU reading on the first view instead of "…"."""
from sections.ui import process_scan, reports


def test_every_pipeline_stage_has_a_readable_name():
    import json
    from pathlib import Path
    pipes = json.loads((Path(__file__).resolve().parents[2] / 'studio' / 'pipeline.json').read_text(encoding='utf-8'))
    ids = {s['id'] for v in pipes.values() if isinstance(v, list) for s in v}
    assert {i for i in ids if reports.stage_name(i) == i} == set()
    assert reports.stage_name('adopt') == 'Reusing the English pictures' and reports.stage_name('opening') == 'Opening check'


def test_log_lines_are_shown_in_plain_words():
    tqdm = 'Sampling:   6%|▌         | 59/1000 [00:16<03:53,  4.02it/s]\rSampling:   7%|▌         | 70/1000 [00:17<03:50]'
    assert process_scan.friendly_detail(tqdm) == 'Voice synthesis 7 %'
    assert process_scan.friendly_detail('[download]  40.8% of 4.90MiB at 994KiB/s\n[ WARN:0@104.1] global net_impl x') == 'Downloading 41 %'
    assert process_scan.friendly_detail("loading\n{'ok': True, 'note': '127 words'}") == '127 words'
    assert process_scan.friendly_detail("{'ok': True}") == 'done'
    assert process_scan.friendly_detail('shot f_1.mp4 nasa_x 6.0 s\n  warnings.warn(\nFutureWarning: x') == 'shot f_1.mp4 nasa_x 6.0 s'
    assert process_scan.friendly_detail("{'broken': }") == "{'broken': }"
    assert process_scan.friendly_detail('') == ''


def test_cpu_needs_two_readings_and_never_blocks_the_request(monkeypatch):
    """The CPU column is filled from the second scan on (no sleeping inside a dashboard request: a 0.3 s pause made a
    keyboard-navigation browser test flaky, 26 Nov); until then the page says "measuring…"."""
    import time
    from pathlib import Path
    rows = [{'pid': 41, 'name': 'python', 'cmd': '/venv/bin/python -m studio.step /data/S20991231_1 voice', 'start': None, 'cpu': 5}]
    monkeypatch.setattr(process_scan, 'WINDOWS', False)
    monkeypatch.setattr(process_scan, 'ps_unix', lambda: rows)
    monkeypatch.setattr(process_scan.os, 'cpu_count', lambda: 8)
    monkeypatch.setattr(time, 'sleep', lambda s: (_ for _ in ()).throw(AssertionError('no sleeping in a request')))
    monkeypatch.setitem(process_scan._PROC, 'at', 0)
    monkeypatch.setitem(process_scan._PROC, 'cpu_prev', {})
    clock = [1000.0]
    monkeypatch.setattr(time, 'time', lambda: clock[0])
    first = process_scan.processes()
    assert first[0]['what'] == 'Recording voice' and first[0].get('pct') is None
    clock[0] += 10
    rows[0]['cpu'] = 5 + 40                      # 40 CPU-s in 10 s on 8 cores = 50 %
    assert process_scan.processes()[0]['pct'] == 50.0
    js = (Path(__file__).resolve().parents[2] / 'dashboard_web' / 'js' / 'pages' / 'work.js').read_text(encoding='utf-8')
    assert "'measuring…'" in js
