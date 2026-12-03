"""The release check runs the section gates before the first upload or post side effect."""
import hashlib
import json
import shutil
import subprocess

import pytest

from sections.engine.context import Hold
from studio import preflight, release, stages
from studio.resources import Wait
from tests.test_stages import _real, _video

needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='needs FFmpeg')


def save(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')


def real_mp4(folder):
    subprocess.run([shutil.which('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=blue:s=320x240:d=1',
                    '-f', 'lavfi', '-i', 'sine=d=1', '-shortest', '-c:v', 'libx264', '-c:a', 'aac',
                    str(folder / 'video.mp4')], check=True, timeout=60)
    return hashlib.sha256((folder / 'video.mp4').read_bytes()).hexdigest()


def finished_short(folder, **upload):
    """A rendered Short as make_video.py leaves it (QC fingerprint included)."""
    digest = real_mp4(folder)
    save(folder / 'storyboard.json', {'beats': []})
    save(folder / 'qc.json', {'pass': True, 'video_sha256': digest})
    save(folder / 'upload.json', {'file': str(folder / 'video.mp4'), 'title': 'A clear title #Shorts', 'format': 'short',
                                  'description': 'What happened next #history', 'ai_disclosure': True, 'ready': True,
                                  **upload})
    return digest


@pytest.fixture
def ffprobe(monkeypatch):
    monkeypatch.setattr('sections.common.settings', lambda path=None: {'ffprobe': shutil.which('ffprobe')})


@needs_ffmpeg
def test_a_finished_video_passes_and_an_old_one_is_measured_once(tmp_path, ffprobe):
    digest = finished_short(tmp_path)
    assert preflight.problems(tmp_path, 'youtube') == []
    assert json.loads((tmp_path / 'media_probe.json').read_text())['video_sha256'] == digest


@needs_ffmpeg
def test_ai_label_off_or_a_changed_export_blocks_release(tmp_path, ffprobe):
    finished_short(tmp_path, ai_disclosure=False)
    with pytest.raises(Hold, match='AI disclosure'):
        preflight.require(tmp_path, 'youtube')
    finished_short(tmp_path)
    preflight.require(tmp_path, 'youtube')
    with (tmp_path / 'video.mp4').open('ab') as f:          # the export changed after it was measured and checked
        f.write(b'x')
    with pytest.raises(Hold, match='older render'):
        preflight.require(tmp_path, 'youtube')


@needs_ffmpeg
def test_qc_of_another_export_blocks_release(tmp_path, ffprobe):
    finished_short(tmp_path)
    save(tmp_path / 'qc.json', {'pass': True, 'video_sha256': 'b' * 64})
    with pytest.raises(Hold, match='older render'):
        preflight.require(tmp_path, 'youtube')


def test_missing_ffprobe_waits_and_an_unreadable_video_is_held(tmp_path, monkeypatch):
    (tmp_path / 'video.mp4').write_bytes(b'not a video')
    def missing(_folder):
        raise FileNotFoundError('ffprobe')
    monkeypatch.setattr('sections.edit.run.refresh_media_probe', missing)
    with pytest.raises(Wait, match='FFprobe'):
        preflight.require(tmp_path, 'youtube')
    def unreadable(_folder):
        raise subprocess.CalledProcessError(1, 'ffprobe')
    monkeypatch.setattr('sections.edit.run.refresh_media_probe', unreadable)
    with pytest.raises(Hold, match='cannot be measured'):
        preflight.require(tmp_path, 'youtube')


@needs_ffmpeg
def test_tiktok_caption_without_hashtags_is_held(tmp_path, ffprobe):
    real_mp4(tmp_path)
    save(tmp_path / 'upload.json', {'file': str(tmp_path / 'video.mp4'), 'title': 'Titel', 'description': 'Kein Hashtag'})
    with pytest.raises(Hold, match='hashtags'):
        preflight.require(tmp_path, 'tiktok')


def test_upload_stage_checks_before_anything_is_sent(studio, monkeypatch):
    cfg, r = _real(studio)
    v = _video(cfg, r, 'S20991231_4')
    (v.dir / 'video.mp4').write_bytes(b'frame' * 200_000)
    save(v.dir / 'upload.json', {'file': str(v.dir / 'video.mp4'), 'title': 'Same title #Shorts'})
    def blocked(folder, platform, cfg, stages):
        assert platform == 'youtube' and cfg is not None and 'upload' in stages
        raise Hold('release check failed - nothing was sent: publish: The required AI disclosure is not on')
    monkeypatch.setattr(preflight, 'require', blocked)
    sent = []
    monkeypatch.setattr(stages.subprocess, 'run', lambda *a, **k: sent.append(a))
    with pytest.raises(Hold, match='AI disclosure'):
        stages.upload(stages.Ctx(cfg, v, {'id': 'upload'}))
    assert sent == [] and not (v.dir / release.FILE).exists()       # no upload, not even an intent record


def test_tiktok_stage_checks_before_the_phone_is_used(studio, monkeypatch):
    from sections.tiktok import run as tiktok
    from studio import legacy
    cfg, r = _real(studio)
    v = _video(cfg, r, 'S20991231_5')
    monkeypatch.setattr(legacy, 'tiktok_de', lambda: type('T', (), {'posted': staticmethod(lambda: [])}))
    monkeypatch.setattr(preflight, 'require', lambda folder, platform, cfg, stages: (_ for _ in ()).throw(Hold(f'{platform} held')))
    monkeypatch.setattr(legacy, 'adb', lambda: pytest.fail('the phone must not be touched'))
    with pytest.raises(Hold, match='tiktok held'):
        tiktok.tiktok_schedule(stages.Ctx(cfg, v, {'id': 'schedule'}))


@pytest.mark.parametrize('changed_meanwhile', [False, True])
def test_render_qc_records_the_fingerprint_of_the_export_it_measured(tmp_path, monkeypatch, changed_meanwhile):
    import importlib
    from types import SimpleNamespace
    from sections.platform.paths import add_import_paths
    add_import_paths()
    mv, cv, vq = (importlib.import_module(name) for name in ('make_video', 'comic_video', 'visual_qc'))
    monkeypatch.setattr(mv, 'narrate', lambda job, folder: {})
    monkeypatch.setattr(mv, 'storyboard_v3', lambda job, narration: {'beats': []})
    monkeypatch.setattr(cv, 'render', lambda board, video, renderer=None: open(video, 'wb').write(b'export'))
    def analyse(video):
        if changed_meanwhile:
            open(video, 'ab').write(b'!')
        return {'visual_pass': True, 'fail_reasons': []}
    monkeypatch.setattr(vq, 'analyse', analyse)
    monkeypatch.setattr(mv.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        stderr='Summary:\n  I: -14.0 LUFS\n  Peak: -2.0 dBFS'))
    job = tmp_path / 'job.json'
    save(job, {'id': 'S20991231_1', 'out_dir': str(tmp_path), 'subject': 'x', 'format': 'short',
               'title': 'T #Shorts', 'description': 'd', 'script': 's'})
    mv.run(str(job))
    qc = json.loads((tmp_path / 'S20991231_1' / 'qc.json').read_text())
    assert qc['video_sha256'] == hashlib.sha256(b'export').hexdigest()
    assert qc['pass'] is (not changed_meanwhile)
    assert ('video.mp4 changed during QC' in qc['fail_reasons']) is changed_meanwhile
    assert json.loads((tmp_path / 'S20991231_1' / 'upload.json').read_text())['ready'] is (not changed_meanwhile)


@pytest.fixture
def tiktok_ctx(studio, monkeypatch):
    from types import SimpleNamespace
    from sections.tiktok import run as tiktok
    from studio import legacy, platforms
    cfg, r = _real(studio)
    v = _video(cfg, r, 'S20991231_6')
    (v.dir / 'video.mp4').write_bytes(b'tiktok cut' * 1000)
    save(v.dir / 'upload.json', {'file': str(v.dir / 'video.mp4'), 'title': 'Titel', 'description': 'Text #wissen'})
    monkeypatch.setattr(legacy, 'tiktok_de', lambda: SimpleNamespace(posted=lambda: []))
    monkeypatch.setattr(legacy, 'adb', lambda: SimpleNamespace(device=lambda: 'phone'))
    monkeypatch.setattr(preflight, 'require', lambda *_: None)
    monkeypatch.setattr(platforms, 'load', lambda cfg: {'tiktok': {'times': ['18:00'], 'per_day': 1}})
    calls = []
    def use(behaviour):
        def schedule_one(vid, up, **kw):
            calls.append(vid)
            return behaviour()
        monkeypatch.setattr(legacy, 'tiktok_schedule', lambda: SimpleNamespace(schedule_one=schedule_one))
    return tiktok, stages.Ctx(cfg, v, {'id': 'schedule'}), use, calls


def test_tiktok_post_that_ends_unclearly_is_never_retried_blindly(tiktok_ctx):
    tiktok, ctx, use, calls = tiktok_ctx
    def dropped():
        raise RuntimeError('caption came out wrong')
    use(dropped)
    with pytest.raises(Wait, match='ended unclearly'):
        tiktok.tiktok_schedule(ctx)
    assert release.load(ctx.dir)['state'] == 'unknown' and release.load(ctx.dir)['platform'] == 'tiktok'
    use(lambda: {'slot': '2099-12-31 18:00'})
    for _ in range(2):
        with pytest.raises(Wait, match='reconcile'):
            tiktok.tiktok_schedule(ctx)
    assert calls == ['S20991231_6']                           # the phone was used once only


def test_tiktok_full_queue_sends_nothing_and_a_post_is_recorded(tiktok_ctx):
    tiktok, ctx, use, calls = tiktok_ctx
    def full():
        raise RuntimeError('no free slot in the next 10 days')
    use(full)
    with pytest.raises(Wait, match='booked'):
        tiktok.tiktok_schedule(ctx)
    use(lambda: {'slot': '2099-12-31 18:00'})
    assert tiktok.tiktok_schedule(ctx) == 'scheduled 2099-12-31 18:00'
    assert release.load(ctx.dir)['state'] == 'scheduled'
    with pytest.raises(Wait, match='not sent again'):         # even if tiktok.json were lost
        tiktok.tiktok_schedule(ctx)


def test_tiktok_stop_before_the_final_tap_allows_a_normal_retry(tiktok_ctx):
    tiktok, ctx, use, calls = tiktok_ctx
    def caption_failed():
        raise RuntimeError("not sent: caption came out wrong: 'x'")
    use(caption_failed)
    with pytest.raises(RuntimeError, match='not sent'):
        tiktok.tiktok_schedule(ctx)
    assert release.load(ctx.dir)['state'] == 'intended'
    use(lambda: {'slot': '2099-12-31 18:00'})
    assert tiktok.tiktok_schedule(ctx) == 'scheduled 2099-12-31 18:00'


def test_typed_caption_cannot_run_phone_commands(monkeypatch):
    import adb_ui
    sent = []
    monkeypatch.setattr(adb_ui, 'sh', lambda *args, **kw: sent.append(args) or '')
    monkeypatch.setattr(adb_ui.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(adb_ui.random, 'randint', lambda a, b: 50)      # one burst
    adb_ui.type_text('Größe\nreboot; rm -rf /sdcard $(id) `id` [x] {y} ^z #tag')
    (args,) = sent
    assert args[:3] == ('shell', 'input', 'text')
    typed = args[3]
    assert '\n' not in typed and '\r' not in typed
    for ch in ';$`()[]{}^#':
        assert all(typed[i - 1] == '\\' for i, c in enumerate(typed) if c == ch), ch
    assert adb_ui.ascii_de('a\nb\tc') == 'a b c'


def test_tiktok_schedule_marks_failures_before_the_final_tap(monkeypatch, tmp_path):
    import tiktok_schedule as ts
    up = tmp_path / 'upload.json'
    save(up, {'file': str(tmp_path / 'video.mp4'), 'title': 'T', 'description': 'Text #tag'})
    monkeypatch.setattr('studio.preflight.guard', lambda folder, platform: None)
    monkeypatch.setattr('studio.preflight.guard_prepared', lambda *a, **kw: None)
    monkeypatch.setattr(ts.a, 'device', lambda: 'phone')
    monkeypatch.setattr(ts.a, 'screenshot', lambda *_: None)
    monkeypatch.setattr(ts, 'phone_now', lambda: __import__('datetime').datetime(2099, 12, 30, 12))
    monkeypatch.setattr(ts, 'taken', lambda: [])
    monkeypatch.setattr(ts.tp, 'mmss', lambda f: ('00:10', 10))
    for name in ('push', 'open_upload', 'pick', 'options', 'schedule_time'):
        monkeypatch.setattr(ts, name, lambda *a, **k: None)
    def wrong(_text):
        raise RuntimeError('caption came out wrong')
    monkeypatch.setattr(ts, 'caption', wrong)
    with pytest.raises(ts.NotSent, match='^not sent: caption came out wrong'):
        ts.schedule_one('S1', up, times=['18:00'], per_day=1)
    monkeypatch.setattr(ts, 'caption', lambda _text: None)
    def tap_failed(_before_tap):
        raise RuntimeError('Veröffentlichen button missing')
    monkeypatch.setattr(ts, 'publish', tap_failed)
    with pytest.raises(RuntimeError) as info:                          # at the final tap: outcome unclear
        ts.schedule_one('S1', up, times=['18:00'], per_day=1)
    assert not isinstance(info.value, ts.NotSent)


def test_approve_setting_waits_for_approval_by_default_and_is_validated(studio):
    from studio import platforms
    cfg, _ = studio()
    assert platforms.load(cfg)['youtube']['approve'] == 'each' and platforms.load(cfg)['tiktok']['approve'] == 'each'
    saved = platforms.save(cfg, {'youtube': {'approve': 'auto'}}, confirm_auto=True)
    assert saved['youtube']['approve'] == 'auto' and platforms.load(cfg)['youtube']['approve'] == 'auto'
    with pytest.raises(ValueError, match='auto or each'):
        platforms.save(cfg, {'tiktok': {'approve': 'sometimes'}})


def test_each_mode_waits_for_the_owner_and_a_new_render_needs_a_new_approval(studio, tmp_path, monkeypatch):
    from studio import platforms
    cfg, _ = studio()
    monkeypatch.setattr(preflight, 'problems', lambda folder, platform, stages=(): [])          # every gate passed
    (tmp_path / 'video.mp4').write_bytes(b'first export')
    platforms.save(cfg, {'youtube': {'approve': 'auto'}}, confirm_auto=True)
    preflight.require(tmp_path, 'youtube', cfg)                                   # auto: goes out after the checks
    platforms.save(cfg, {'youtube': {'approve': 'each'}})
    with pytest.raises(Wait, match='waiting for your approval'):
        preflight.require(tmp_path, 'youtube', cfg)
    preflight.approve(tmp_path, 'youtube')
    preflight.require(tmp_path, 'youtube', cfg)
    platforms.save(cfg, {'youtube': {'approve': 'each'}, 'tiktok': {'approve': 'each'}})
    with pytest.raises(Wait, match='waiting for your approval'):                  # approval is per platform
        preflight.require(tmp_path, 'tiktok', cfg)
    (tmp_path / 'video.mp4').write_bytes(b'second export')
    with pytest.raises(Wait, match='waiting for your approval'):
        preflight.require(tmp_path, 'youtube', cfg)


def test_a_failed_check_is_held_even_when_approved(studio, tmp_path, monkeypatch):
    from studio import platforms
    cfg, _ = studio()
    platforms.save(cfg, {'youtube': {'approve': 'each'}})
    (tmp_path / 'video.mp4').write_bytes(b'export')
    preflight.approve(tmp_path, 'youtube')
    monkeypatch.setattr(preflight, 'problems', lambda folder, platform, stages=(): ['publish: The required AI disclosure is not on'])
    with pytest.raises(Hold, match='AI disclosure'):
        preflight.require(tmp_path, 'youtube', cfg)


def test_approve_needs_a_rendered_video(tmp_path):
    with pytest.raises(ValueError, match='not been rendered'):
        preflight.approve(tmp_path, 'youtube')
    with pytest.raises(ValueError, match='unknown platform'):
        preflight.approve(tmp_path, 'instagram')
