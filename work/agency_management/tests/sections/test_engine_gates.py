import hashlib
import json
import shutil
import subprocess

import pytest

from studio.state import create

RENDER = {'id': 'render', 'section': 'edit', 'outputs': ['video.mp4', 'qc.json', 'upload.json']}


def fake_probe(video, _ffprobe):
    """Stands in for sections.edit.probe.write_media_probe: saves a valid probe of the actual file."""
    data = video.read_bytes()
    result = {'video_sha256': hashlib.sha256(data).hexdigest(), 'duration_s': 7.0, 'size_bytes': len(data),
              'width': 1080, 'height': 1920,
              'streams': [{'codec_type': 'video', 'codec_name': 'h264'}, {'codec_type': 'audio', 'codec_name': 'aac'}]}
    (video.parent / 'media_probe.json').write_text(json.dumps(result))
    return result


def test_engine_records_section_results_and_retains_technical_review(studio, tmp_path, monkeypatch):
    from sections.edit import probe
    monkeypatch.setattr(probe, 'write_media_probe', fake_probe)
    _, runner = studio()
    stage = dict(RENDER)
    video = create(tmp_path / 'video', 'youtube', [stage])
    for name, data in {'narration.wav': 'voice', 'video.mp4': 'video', 'qc.json': '{"pass": false, "fail_reasons": ["silence"]}',
                       'upload.json': '{"ready": true}'}.items():
        (video.dir / name).write_text(data)
    ok, error = runner._check(video, stage)
    assert not ok and 'review:' in error and 'silence' in error
    checks = video.load()['section_checks']
    assert checks['edit']['render']['ok'] is True
    assert checks['review']['render']['status'] == 'failed'

    (video.dir / 'qc.json').write_text(json.dumps({'pass': True}))
    assert runner._check(video, stage) == (True, '')
    assert video.load()['section_checks']['review']['render']['status'] == 'passed'


def test_render_check_waits_when_ffprobe_is_missing_and_drops_old_probe(studio, tmp_path, monkeypatch):
    from sections.edit import probe
    def missing(_video, _ffprobe):
        raise FileNotFoundError('ffprobe')
    monkeypatch.setattr(probe, 'write_media_probe', missing)
    _, runner = studio()
    video = create(tmp_path / 'video', 'youtube', [dict(RENDER)])
    for name, data in {'narration.wav': 'voice', 'video.mp4': 'new render', 'qc.json': '{"pass": true}',
                       'upload.json': '{"ready": true}', 'media_probe.json': '{"video_sha256": "old"}'}.items():
        (video.dir / name).write_text(data)
    ok, error = runner._check(video, dict(RENDER))
    assert not ok and 'FFprobe could not be started' in error
    assert not (video.dir / 'media_probe.json').exists()            # the older render's probe cannot pass this one
    assert video.load()['section_checks']['edit']['render']['problems'][0]['severity'] == 'wait'


def test_render_check_fails_a_corrupt_mp4(studio, tmp_path, monkeypatch):
    from sections.edit import probe
    def corrupt(_video, _ffprobe):
        raise subprocess.CalledProcessError(1, 'ffprobe')
    monkeypatch.setattr(probe, 'write_media_probe', corrupt)
    _, runner = studio()
    video = create(tmp_path / 'video', 'youtube', [dict(RENDER)])
    for name in ('narration.wav', 'video.mp4', 'qc.json', 'upload.json'):
        (video.dir / name).write_text('{"pass": true, "ready": true}')
    ok, error = runner._check(video, dict(RENDER))
    assert not ok and 'FFprobe cannot read video.mp4' in error
    assert video.load()['section_checks']['edit']['render']['problems'][0]['severity'] == 'error'


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='needs FFmpeg')
def test_render_check_probes_a_real_mp4(studio, tmp_path, monkeypatch):
    monkeypatch.setattr('sections.common.settings', lambda path=None: {'ffprobe': shutil.which('ffprobe')})
    _, runner = studio()
    video = create(tmp_path / 'video', 'youtube', [dict(RENDER)])
    subprocess.run([shutil.which('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=320x240:d=1',
                    '-f', 'lavfi', '-i', 'sine=d=1', '-shortest', '-c:v', 'libx264', '-c:a', 'aac',
                    str(video.dir / 'video.mp4')], check=True, timeout=60)
    for name, data in {'narration.wav': 'voice', 'qc.json': '{"pass": true}', 'upload.json': '{"ready": true}'}.items():
        (video.dir / name).write_text(data)
    assert runner._check(video, dict(RENDER)) == (True, '')
    saved = json.loads((video.dir / 'media_probe.json').read_text())
    assert saved['width'] == 320 and saved['video_sha256'] == hashlib.sha256((video.dir / 'video.mp4').read_bytes()).hexdigest()
    with (video.dir / 'video.mp4').open('ab') as f:                  # a changed export with the old probe fails the gate
        f.write(b'x')
    from sections.base import CheckContext, evaluate
    assert not evaluate('edit', CheckContext(video.dir, 'render', ('video.mp4',))).ok


def test_missing_output_names_the_section_and_suggests_a_fix(studio, tmp_path):
    _, runner = studio()
    stage = {'id': 'visuals', 'section': 'pictures', 'outputs': ['visuals.json']}
    video = create(tmp_path / 'video', 'youtube', [stage])
    ok, error = runner._check(video, stage)
    assert not ok and 'pictures: visuals.json is missing' in error
    result = video.load()['section_checks']['pictures']['visuals']
    assert result['problems'][0]['fix_hint']
