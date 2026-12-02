"""Publishing is safe to retry: intent first, unknown outcomes held, public only on evidence, masters protected."""
import json
import subprocess

import pytest

from studio import release, stages
from studio.resources import Wait
from tests.test_stages import _real, _video


def make_video(folder, data=b'frame' * 200_000):
    (folder / 'video.mp4').write_bytes(data)
    (folder / 'upload.json').write_text(json.dumps({'file': str(folder / 'video.mp4'), 'title': 'Same title #Shorts'}))
    return folder / 'video.mp4'


@pytest.fixture
def ctx(studio, monkeypatch):
    cfg, r = _real(studio)
    v = _video(cfg, r, 'S20991231_3')
    make_video(v.dir)
    monkeypatch.setattr(stages, 'publish_time', lambda c, now=None: '2099-12-31 15:00')
    monkeypatch.setattr('studio.preflight.require', lambda *_: None)   # gates: tests/test_preflight.py; here: retries
    return stages.Ctx(cfg, v, {'id': 'upload'})


def test_timeout_right_after_the_platform_accepts_never_sends_a_second_copy(ctx, monkeypatch):
    calls = []

    def accepted_then_silent(*a, **k):
        calls.append(a)
        raise subprocess.TimeoutExpired(a[0], 1)       # the file went up; the answer never came back
    monkeypatch.setattr(stages.subprocess, 'run', accepted_then_silent)
    with pytest.raises(Wait, match='unknown'):
        stages.upload(ctx)
    for _ in range(3):                                  # the worker restarts and retries, again and again
        with pytest.raises(Wait, match='reconcile'):
            stages.upload(ctx)
    assert len(calls) == 1 and release.load(ctx.dir)['state'] == 'unknown'


def test_interrupted_upload_intent_blocks_repeating_the_platform_action(ctx, monkeypatch):
    calls = []

    def accepted_before_worker_stopped(*args, **kwargs):
        calls.append(args)
        raise KeyboardInterrupt

    monkeypatch.setattr(stages.subprocess, 'run', accepted_before_worker_stopped)
    with pytest.raises(KeyboardInterrupt):
        stages.upload(ctx)
    assert release.load(ctx.dir)['state'] == 'intended'
    with pytest.raises(Wait, match='reconcile'):
        stages.upload(ctx)
    assert release.load(ctx.dir)['state'] == 'unknown'
    assert len(calls) == 1


def test_reconcile_found_upload_keeps_it_and_blocks_retries(ctx, monkeypatch):
    monkeypatch.setattr(stages.subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired('x', 1)))
    with pytest.raises(Wait):
        stages.upload(ctx)
    with pytest.raises(release.Blocked):
        release.reconcile(ctx.dir, None)                # neither found nor confirmed absent: still held
    release.reconcile(ctx.dir, 'abc123XYZ')
    with pytest.raises(Wait, match='already submitted'):
        stages.upload(ctx)


def test_owner_confirmed_absent_allows_exactly_one_retry(ctx, monkeypatch):
    monkeypatch.setattr(stages.subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired('x', 1)))
    with pytest.raises(Wait):
        stages.upload(ctx)
    release.reconcile(ctx.dir, None, owner_confirmed_absent=True)

    def ok(*a, **k):
        (ctx.dir / 'published.json').write_text(json.dumps({'video_id': 'NEWID', 'scheduled': True}))
        return subprocess.CompletedProcess(a, 0, 'ok', '')
    monkeypatch.setattr(stages.subprocess, 'run', ok)
    assert 'scheduled' in stages.upload(ctx)
    rec = release.load(ctx.dir)
    assert rec['state'] == 'scheduled' and rec['remote_id'] == 'NEWID'
    assert [h['to'] for h in rec['history']] == ['intended', 'unknown', 'intended', 'intended', 'scheduled']


def test_scheduled_is_not_public_until_youtube_confirms(tmp_path):
    video = make_video(tmp_path)
    release.intend(tmp_path, video, '2099-12-31 15:00', 't')
    release.submitted(tmp_path, 'VID', '2099-12-31 15:00')
    assert release.verify_public(tmp_path, http=lambda u: 404)['state'] == 'scheduled'     # slot passing is no proof
    assert release.verify_public(tmp_path, http=lambda u: 200)['state'] == 'public'


def test_a_released_video_is_not_sent_again_as_a_new_export(tmp_path):
    video = make_video(tmp_path)
    release.intend(tmp_path, video, 'now', 't')
    release.submitted(tmp_path, 'OLD')
    make_video(tmp_path, b'different' * 200_000)          # re-rendered after it went out
    with pytest.raises(release.Blocked, match='second copy'):
        release.intend(tmp_path, tmp_path / 'video.mp4', 'now', 't')
    with pytest.raises(ValueError):
        release.allow_replacement(tmp_path, tmp_path / 'video.mp4', ' ')
    release.allow_replacement(tmp_path, tmp_path / 'video.mp4', 'old upload deleted in Studio')
    make_video(tmp_path, b'third cut' * 200_000)          # the approval is for one exact export only
    with pytest.raises(release.Blocked, match='second copy'):
        release.intend(tmp_path, tmp_path / 'video.mp4', 'now', 't')
    release.allow_replacement(tmp_path, tmp_path / 'video.mp4', 'old upload deleted in Studio')
    rec = release.intend(tmp_path, tmp_path / 'video.mp4', 'now', 't')
    assert rec['state'] == 'intended' and rec['superseded']['remote_id'] == 'OLD'


def test_replacement_needs_a_released_video_and_a_new_export(tmp_path):
    video = make_video(tmp_path)
    with pytest.raises(release.Blocked, match='nothing has been released'):
        release.allow_replacement(tmp_path, video, 'why')
    release.intend(tmp_path, video, 'now', 't')
    release.submitted(tmp_path, 'OLD')
    with pytest.raises(release.Blocked, match='already released'):
        release.allow_replacement(tmp_path, video, 'why')


def test_an_unknown_outcome_blocks_every_export(tmp_path):
    video = make_video(tmp_path)
    release.intend(tmp_path, video, 'now', 't')
    release.unknown(tmp_path, 'no answer')
    make_video(tmp_path, b'different' * 200_000)          # re-rendering does not clear the doubt
    with pytest.raises(release.Blocked, match='reconcile'):
        release.intend(tmp_path, tmp_path / 'video.mp4', 'now', 't')


def test_identical_titles_stay_distinct(tmp_path):
    a, b = tmp_path / 'a', tmp_path / 'b'
    a.mkdir(), b.mkdir()
    release.intend(a, make_video(a, b'one' * 300_000), 'now', 'Same title')
    release.intend(b, make_video(b, b'two' * 300_000), 'now', 'Same title')
    assert release.load(a)['fingerprint'] != release.load(b)['fingerprint']
    release.submitted(a, 'A1')
    assert release.load(b)['state'] == 'intended'          # one video's release never blocks another
