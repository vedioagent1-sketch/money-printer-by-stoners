"""Quality evidence, gate history and controlled repairs (Phase 4). No report, hash or gate result is ever edited by
the dashboard; repairs only call studio.runner / sections.edit.run / studio.editorial."""
import hashlib
import json
import shutil
import subprocess
import threading

import pytest

from sections.ui import audit, context, quality_center as qc
from sections.ui.http import HttpError
from studio import preflight, release

PIPE = [{'id': 'voice', 'needs': ['cpu'], 'outputs': ['narration.wav']},
        {'id': 'render', 'needs': ['cpu'], 'outputs': ['video.mp4', 'qc.json']},
        {'id': 'review', 'needs': ['cpu', 'ai'], 'outputs': ['review.json']},
        {'id': 'upload', 'needs': ['browser'], 'outputs': ['published.json']}]


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    monkeypatch.setattr(context, '_override', context.for_root(root))
    return root


def video(ws, vid='S20991231_1', stages=None, bytes_=b'export', checks=None):
    folder = ws / 'Daily' / '2099-12-31' / vid
    st = {'title': 'Fixture', 'kind': 'youtube', 'status': 'pending', 'pipeline': PIPE,
          'stages': {s['id']: {'status': 'done', 'attempts': 1} for s in PIPE}}
    st['stages']['upload'] = {'status': 'pending', 'attempts': 0}
    for k, v in (stages or {}).items():
        st['stages'][k] = v
    if checks:
        st['section_checks'] = checks
    save(folder / 'state.json', st)
    save(folder / 'upload.json', {'title': 'Fixture #Shorts', 'description': 'Text'})
    (folder / 'video.mp4').write_bytes(bytes_)
    return folder, 'daily/2099-12-31/' + vid


def sha(b):
    return hashlib.sha256(b).hexdigest()


def test_evidence_states_follow_the_current_export(ws):
    folder, ref = video(ws)
    d = qc.job_detail({'job': ref})['evidence']
    assert d['video_sha256'] == sha(b'export')
    assert d['probe']['state'] == 'missing' and d['qc']['state'] == 'missing' and d['review']['state'] == 'missing'
    save(folder / 'media_probe.json', {'video_sha256': sha(b'export'), 'duration_s': 7.0, 'width': 1080, 'height': 1920})
    save(folder / 'qc.json', {'pass': True, 'integrated_lufs': -14.1})                        # made before fingerprints
    save(folder / 'review.json', [{'opening_ok': True, 'defects': [], 'video_sha256': sha(b'older render')},
                                  {'opening_ok': True, 'defects': [{'severity': 'high', 'note': 'wrong scene'}],
                                   'video_sha256': sha(b'export')}])
    d = qc.job_detail({'job': ref})['evidence']
    assert d['probe']['state'] == 'matching' and d['probe']['width'] == 1080
    assert d['qc']['state'] == 'legacy' and d['qc']['pass'] is True                  # passed, but not proven for this file
    assert d['review']['state'] == 'matching' and d['review']['defects']['high'] == 1 and d['review']['notes'] == ['wrong scene']
    assert [r['round'] for r in d['review']['history']] == [1, 2]
    (folder / 'video.mp4').write_bytes(b'rendered again')
    d = qc.job_detail({'job': ref})['evidence']
    assert d['probe']['state'] == 'stale' and d['review']['state'] == 'stale'      # a passed report on an old render
    (folder / 'qc.json').write_text('{broken')
    assert qc.job_detail({'job': ref})['evidence']['qc']['state'] == 'unreadable'


def test_fact_check_evidence(ws):
    folder, ref = video(ws)
    save(folder / 'factcheck.json', {'claims': [{'label': 'FACT', 'verified': True, 'claim': 'a'},
                                                {'label': 'FACT', 'verified': False, 'claim': 'b'},
                                                {'label': 'OPINION', 'claim': 'c'}], 'changed': ['x -> y']})
    facts = qc.job_detail({'job': ref})['evidence']['facts']
    assert facts == {'state': 'present', 'claims': 3, 'verified': 1, 'unverified': ['b'], 'changed': 1}


def test_gate_history_keeps_original_severities(ws):
    checks = {'pictures': {'opening': {'status': 'failed', 'problems': [{'severity': 'hold', 'what': 'Opening mismatch',
                                                                        'fix_hint': 'Replace the opening shot.'}]}},
              'voice': {'voice': {'status': 'warning', 'problems': [{'severity': 'warning', 'what': 'Narration pace',
                                                                     'fix_hint': 'Check the pace.'}]}},
              'edit': {'render': {'status': 'passed', 'problems': []}}}
    folder, ref = video(ws, checks=checks)
    gates = {(g['section'], g['stage']): g for g in qc.job_detail({'job': ref})['evidence']['gates']}
    assert gates[('voice', 'voice')]['status'] == 'warning'                              # a warning is not a failure
    assert gates[('pictures', 'opening')]['problems'][0]['severity'] == 'hold'
    q = qc.quality()
    assert q['counts'] == {'error': 0, 'hold': 1, 'wait': 0, 'warning': 1}
    assert q['problems'][0]['what'] == 'Opening mismatch' and q['problems'][0]['fix_hint'] == 'Replace the opening shot.'
    assert qc.quality(severity='warning')['total'] == 1 and qc.quality(section='edit')['total'] == 0
    assert qc.quality(platform='tiktok')['total'] == 0
    for bad in ({'section': 'nope'}, {'severity': 'fatal'}, {'platform': 'vimeo'}):
        with pytest.raises(HttpError) as e:
            qc.quality(**bad)
        assert e.value.status == 422


def repair(ref, op, **kw):
    detail = qc.job_detail({'job': ref})
    return qc.repair({'job': ref, 'operation': op, 'expected_revision': detail['revision'], **kw})


def test_retry_resets_only_stuck_stages(ws):
    folder, ref = video(ws, stages={'review': {'status': 'failed', 'attempts': 3, 'error': 'timeout'}})
    out = repair(ref, 'retry')
    st = json.loads((folder / 'state.json').read_text())
    assert out['done'] == ['review'] and st['stages']['review']['status'] == 'pending' and st['stages']['review']['attempts'] == 0
    assert st['stages']['render']['status'] == 'done'
    retry = next(o for o in qc.job_detail({'job': ref})['repairs'] if o['operation'] == 'retry')
    assert retry['available'] is False and retry['why_not'] == 'no failed or waiting stage'


def test_rerun_from_a_stage_resets_it_and_everything_after(ws):
    folder, ref = video(ws)
    offered = {(o['operation'], o.get('stage')): o for o in qc.job_detail({'job': ref})['repairs']}
    assert ('rerun', 'upload') not in offered                                           # posting is never "rerun"
    render = offered[('rerun', 'render')]
    assert render['runs'] == ['render', 'review', 'upload'] and render['invalidates_approval'] and render['heavy']
    assert 'qc.json' in render['affects'] and offered[('rerun', 'review')]['invalidates_approval'] is False
    preflight.approve(folder, 'youtube')
    out = repair(ref, 'rerun', stage='render')
    st = json.loads((folder / 'state.json').read_text())
    assert out['done'] == ['render', 'review', 'upload']
    assert [st['stages'][s]['status'] for s in ('voice', 'render', 'review', 'upload')] == ['done', 'pending', 'pending', 'pending']
    (folder / 'video.mp4').write_bytes(b'the new render')                               # what the engine then produces
    assert not preflight.approved(folder, 'youtube')                                    # the old approval stops counting
    assert json.loads((folder / 'upload.json').read_text())['title'] == 'Fixture #Shorts'   # nothing else edited


@pytest.mark.parametrize('setup, why', [
    (lambda f: save(f / 'state.json', {**json.loads((f / 'state.json').read_text()),
                                       'stages': {**json.loads((f / 'state.json').read_text())['stages'],
                                                  'review': {'status': 'running'}}}), 'running'),
    (lambda f: save(f / 'published.json', {'video_id': 'x'}), 'already posted'),
    (lambda f: (release.intend(f, f / 'video.mp4', 'now', 't'), release.unknown(f, 'timeout')), 'unknown'),
])
def test_rerun_is_refused_when_unsafe(ws, setup, why):
    folder, ref = video(ws)
    setup(folder)
    with pytest.raises(HttpError) as e:
        repair(ref, 'rerun', stage='render')
    assert e.value.status == 409 and why in e.value.message
    st = json.loads((folder / 'state.json').read_text())
    assert st['stages']['render']['status'] == 'done'


def test_technical_qc_alone_is_shown_as_unsupported(ws):
    folder, ref = video(ws)
    op = next(o for o in qc.job_detail({'job': ref})['repairs'] if o['operation'] == 'technical_qc')
    assert op['available'] is False and 'run "render" again' in op['why_not']
    with pytest.raises(HttpError) as e:
        repair(ref, 'technical_qc')
    assert e.value.status == 409 and not (folder / 'qc.json').exists()


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='needs FFmpeg')
def test_reprobe_measures_the_file_and_approves_nothing(ws, monkeypatch):
    monkeypatch.setattr('sections.common.settings', lambda path=None: {'ffprobe': shutil.which('ffprobe')})
    folder, ref = video(ws)
    subprocess.run([shutil.which('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=red:s=320x240:d=1',
                    '-f', 'lavfi', '-i', 'sine=d=1', '-shortest', '-c:v', 'libx264', '-c:a', 'aac',
                    str(folder / 'video.mp4')], check=True, timeout=60)
    out = repair(ref, 'reprobe')
    assert out['done'] == ['media_probe.json'] and out['evidence']['probe']['state'] == 'matching'
    assert out['evidence']['probe']['width'] == 320
    assert not preflight.decision(folder, 'youtube') and out['evidence']['qc']['state'] == 'missing'


def test_editorial_override_only_for_setup_holds(ws):
    folder, ref = video(ws)
    op = next(o for o in qc.job_detail({'job': ref})['repairs'] if o['operation'] == 'override')
    assert op['available'] is False and 'Setup channels' in op['why_not']


def test_repairs_need_the_current_revision_and_run_one_at_a_time(ws, monkeypatch):
    folder, ref = video(ws, stages={'review': {'status': 'failed', 'attempts': 1}})
    old = qc.job_detail({'job': ref})['revision']
    (folder / 'video.mp4').write_bytes(b'changed meanwhile')
    with pytest.raises(HttpError) as e:
        qc.repair({'job': ref, 'operation': 'retry', 'expected_revision': old})
    assert e.value.status == 409 and e.value.code == 'stale_revision'
    from studio import runner
    gate, results = threading.Event(), []
    real = runner.reset_for_retry

    def slow(v):
        gate.wait(2)
        return real(v)
    monkeypatch.setattr(runner, 'reset_for_retry', slow)
    rev = qc.job_detail({'job': ref})['revision']

    def attempt():
        try:
            results.append(qc.repair({'job': ref, 'operation': 'retry', 'expected_revision': rev})['done'])
        except HttpError as exc:
            results.append(exc.code)
    first = threading.Thread(target=attempt)
    first.start()
    import time
    time.sleep(0.2)
    attempt()                                                     # a second tab while the first still runs
    gate.set()
    first.join()
    assert sorted(map(str, results)) == sorted(["['review']", 'repair_in_progress'])


def test_repairs_and_decisions_are_journaled_without_secrets(ws):
    folder, ref = video(ws, stages={'review': {'status': 'failed', 'attempts': 1}})
    repair(ref, 'retry', reason='token=abc123secret and ' + 'x' * 40)
    entry = audit.read()[0]
    assert entry['action'] == 'repair.retry' and entry['job'] == ref and entry['fingerprint'] == sha(b'export')[:16]
    assert 'abc123secret' not in json.dumps(entry) and 'x' * 40 not in json.dumps(entry)
    from sections.ui import releases
    row = releases.describe(folder, 'youtube')
    releases.decide({'job': ref, 'action': 'reject', 'expected_revision': row['revision'], 'reason': 'off-brand'})
    assert audit.read(action='release.reject')[0]['after'] == 'rejected'
