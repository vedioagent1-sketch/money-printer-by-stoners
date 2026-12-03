"""Publishing safety: approval defaults and binding, reject/revoke, emergency stop, strict release evidence in both
modes, and the release guard on every posting path. Nothing here talks to YouTube, TikTok or a phone."""
import datetime as dt
import json
import subprocess
from types import SimpleNamespace

import pytest

from sections.engine.context import Hold
from studio import platforms, preflight, release, stages
from studio.resources import Wait
from tests.test_preflight import ffprobe, finished_short, needs_ffmpeg, save  # noqa: F401  (fixture)
from tests.test_stages import _real, _video


def auto(cfg, *names):
    platforms.save(cfg, {n: {'approve': 'auto'} for n in names}, confirm_auto=True)


def edit_upload(folder, **changes):
    up = json.loads((folder / 'upload.json').read_text())
    up.update(changes)
    save(folder / 'upload.json', up)


# ---------------------------------------------------------------- 1, 2: defaults and confirming automatic posting
def test_new_platforms_wait_for_approval_and_saved_choices_are_kept(studio):
    cfg, _ = studio()
    assert {p['approve'] for p in platforms.load(cfg).values()} == {'each'}
    platforms.path(cfg).write_text(json.dumps({'youtube': {'make': True, 'post': True, 'approve': 'auto'},
                                               'tiktok': {'make': True, 'post': True}}))   # TikTok: never chosen
    loaded = platforms.load(cfg)
    assert loaded['youtube']['approve'] == 'auto' and loaded['tiktok']['approve'] == 'each'


def test_automatic_posting_needs_explicit_confirmation(studio):
    cfg, _ = studio()
    with pytest.raises(platforms.NeedsConfirmation, match='confirm automatic posting for YouTube'):
        platforms.save(cfg, {'youtube': {'approve': 'auto'}})
    with pytest.raises(platforms.NeedsConfirmation):
        platforms.save(cfg, {'youtube': {'approve': 'auto'}}, confirm_auto='yes')            # only a real true counts
    assert platforms.load(cfg)['youtube']['approve'] == 'each'
    auto(cfg, 'youtube')
    platforms.save(cfg, {'youtube': {'approve': 'auto'}})                                 # already on: no prompt
    assert platforms.load(cfg)['youtube']['approve'] == 'auto'
    platforms.save(cfg, {'youtube': {'approve': 'each'}})                                   # back to asking: no prompt
    assert platforms.load(cfg)['youtube']['approve'] == 'each'


# ---------------------------------------------------------------- 3, 4: approval bound to the exact release
@needs_ffmpeg
@pytest.mark.parametrize('change, field', [
    (lambda f: edit_upload(f, title='Another title #Shorts'), 'the title'),
    (lambda f: edit_upload(f, description='Changed text #history'), 'the posted text'),
    (lambda f: (f / 'video.mp4').open('ab').write(b'x'), 'the video'),
    (lambda f: save(__import__('pathlib').Path(__import__('os').environ['FACTORY_LOCAL_CONFIG']),
                    {'youtube_channel_id': 'UC' + 'X' * 22, 'tiktok_handle': '@test_account'}), 'the destination account'),
])
def test_any_change_after_approval_needs_a_new_approval(studio, tmp_path, ffprobe, change, field):  # noqa: F811
    import os
    from pathlib import Path
    local = Path(os.environ['FACTORY_LOCAL_CONFIG'])
    original = local.read_text()
    try:
        cfg, _ = studio()
        folder = tmp_path / 'v'
        folder.mkdir()
        finished_short(folder)
        preflight.approve(folder, 'youtube')
        preflight.require(folder, 'youtube', cfg)                                # approved: may go out
        change(folder)
        if field == 'the video':                                                 # re-measured like a new render
            (folder / 'media_probe.json').unlink()
        reason = preflight.approval_problem(folder, 'youtube')
        assert reason and field in reason
        with pytest.raises((Wait, Hold)):
            preflight.require(folder, 'youtube', cfg)
    finally:
        local.write_text(original)


def test_approval_is_per_platform(tmp_path):
    (tmp_path / 'video.mp4').write_bytes(b'export')
    save(tmp_path / 'upload.json', {'title': 'T', 'description': 'D #a', 'caption': 'C #a'})
    preflight.approve(tmp_path, 'tiktok')
    assert preflight.approved(tmp_path, 'tiktok') and not preflight.approved(tmp_path, 'youtube')
    rec = preflight.decision(tmp_path, 'tiktok')
    assert rec['platform'] == 'tiktok' and rec['account'] == '@test_account' and rec['text'] == 'C #a'


def test_an_approval_from_before_full_binding_does_not_count(tmp_path):
    (tmp_path / 'video.mp4').write_bytes(b'export')
    import hashlib
    save(tmp_path / preflight.APPROVAL, {'youtube': {'video_sha256': hashlib.sha256(b'export').hexdigest(), 'at': 'x'}})
    assert not preflight.approved(tmp_path, 'youtube')


# ---------------------------------------------------------------- 5: reject and revoke
def test_reject_blocks_both_modes_until_revoked(studio, tmp_path, monkeypatch):
    cfg, _ = studio()
    monkeypatch.setattr(preflight, 'problems', lambda folder, platform, stages=(): [])
    (tmp_path / 'video.mp4').write_bytes(b'export')
    save(tmp_path / 'upload.json', {'title': 'T', 'description': 'D'})
    preflight.approve(tmp_path, 'youtube')
    preflight.reject(tmp_path, 'youtube', 'wrong tone')
    for mode in ('each', 'auto'):
        platforms.save(cfg, {'youtube': {'approve': mode}}, confirm_auto=True)
        with pytest.raises(Wait, match='you rejected this video for YouTube: wrong tone'):
            preflight.require(tmp_path, 'youtube', cfg)
    assert preflight.revoke(tmp_path, 'youtube') and not preflight.revoke(tmp_path, 'youtube')
    preflight.require(tmp_path, 'youtube', cfg)                                  # auto again, nothing rejected
    platforms.save(cfg, {'youtube': {'approve': 'each'}})
    preflight.approve(tmp_path, 'youtube')
    preflight.require(tmp_path, 'youtube', cfg)
    preflight.revoke(tmp_path, 'youtube')                                        # revoking an approval: asks again
    with pytest.raises(Wait, match='waiting for your approval'):
        preflight.require(tmp_path, 'youtube', cfg)


# ---------------------------------------------------------------- 6: emergency stop
def test_emergency_stop_overrides_both_modes_and_approvals(studio, tmp_path, monkeypatch):
    cfg, _ = studio()
    monkeypatch.setattr(preflight, 'problems', lambda folder, platform, stages=(): [])
    (tmp_path / 'video.mp4').write_bytes(b'export')
    save(tmp_path / 'upload.json', {'title': 'T', 'description': 'D'})
    preflight.approve(tmp_path, 'youtube')
    preflight.stop(cfg, 'checking the channel')
    for mode in ('each', 'auto'):
        platforms.save(cfg, {'youtube': {'approve': mode}, 'tiktok': {'approve': mode}}, confirm_auto=True)
        for platform in ('youtube', 'tiktok'):
            with pytest.raises(Wait, match='emergency stop \\(checking the channel\\)'):
                preflight.require(tmp_path, platform, cfg)
    preflight.resume(cfg)
    assert preflight.stopped(cfg) is None
    preflight.require(tmp_path, 'youtube', cfg)


def test_stop_set_after_the_check_still_stops_the_posting_code(studio, tmp_path, monkeypatch):
    cfg, _ = studio()
    auto(cfg, 'youtube')
    monkeypatch.setattr(preflight, 'problems', lambda folder, platform, stages=(): [])
    (tmp_path / 'video.mp4').write_bytes(b'export')
    save(tmp_path / 'upload.json', {'title': 'T', 'description': 'D'})
    preflight.require(tmp_path, 'youtube', cfg)
    preflight.guard(tmp_path, 'youtube')
    preflight.stop(cfg)
    with pytest.raises(preflight.Refused, match='emergency stop'):
        preflight.guard(tmp_path, 'youtube')


# ---------------------------------------------------------------- 8, 9: automatic mode cannot bypass any check
@needs_ffmpeg
@pytest.mark.parametrize('platform', ['youtube', 'tiktok'])
@pytest.mark.parametrize('break_it, reason', [
    (lambda f: save(f / 'qc.json', {**json.loads((f / 'qc.json').read_text()), 'pass': False}), 'did not pass'),
    (lambda f: save(f / 'qc.json', {'pass': True}), 'technical QC: the report has no video fingerprint'),
    (lambda f: save(f / 'qc.json', {'pass': True, 'video_sha256': 'c' * 64}), 'technical QC: the report belongs to another'),
    (lambda f: (f / 'qc.json').unlink(), 'qc.json'),
    (lambda f: save(f / 'review.json', [{'opening_ok': True, 'defects': [], 'video_sha256': 'd' * 64}]), 'another render'),
    (lambda f: save(f / 'review.json', [{'opening_ok': True, 'defects': []}]), 'visual review: the last round has no'),
    (lambda f: save(f / 'review.json', [{'opening_ok': False, 'defects': [],
                                         'video_sha256': json.loads((f / 'qc.json').read_text())['video_sha256']}]),
     'opening'),
    (lambda f: edit_upload(f, ai_disclosure=False), 'AI disclosure'),
    (lambda f: save(f / 'factcheck.json', {'claims': [{'label': 'FACT', 'verified': False, 'claim': 'x'}]}), 'not verified'),
])
def test_automatic_mode_cannot_bypass_a_check(studio, tmp_path, ffprobe, platform, break_it, reason):  # noqa: F811
    cfg, _ = studio()
    auto(cfg, 'youtube', 'tiktok')
    finished_short(tmp_path, caption='Ein Text #wissen')
    digest = json.loads((tmp_path / 'qc.json').read_text())['video_sha256']
    save(tmp_path / 'review.json', [{'opening_ok': True, 'defects': [], 'video_sha256': digest}])
    preflight.require(tmp_path, platform, cfg, {'review'})                     # the clean video goes out
    preflight.approve(tmp_path, platform)                                      # an approval never releases a failure
    break_it(tmp_path)
    with pytest.raises(Hold) as held:
        preflight.require(tmp_path, platform, cfg, {'review'})
    assert reason.casefold() in str(held.value).casefold()


@needs_ffmpeg
def test_a_pipeline_with_review_or_fact_check_needs_their_reports(studio, tmp_path, ffprobe):  # noqa: F811
    cfg, _ = studio()
    auto(cfg, 'youtube')
    finished_short(tmp_path)
    with pytest.raises(Hold, match='visual review: no review of this video'):
        preflight.require(tmp_path, 'youtube', cfg, {'review'})
    with pytest.raises(Hold, match='fact check: no fact report'):
        preflight.require(tmp_path, 'youtube', cfg, {'factcheck'})


@needs_ffmpeg
def test_the_upload_file_must_be_the_checked_video(studio, tmp_path, ffprobe):  # noqa: F811
    cfg, _ = studio()
    auto(cfg, 'youtube')
    finished_short(tmp_path)
    (tmp_path / 'other.mp4').write_bytes((tmp_path / 'video.mp4').read_bytes())
    edit_upload(tmp_path, file=str(tmp_path / 'other.mp4'))
    with pytest.raises(Hold, match='not the checked video.mp4'):
        preflight.require(tmp_path, 'youtube', cfg)


def test_duplicate_protection_applies_in_automatic_mode(studio, monkeypatch):
    cfg, r = _real(studio)
    auto(cfg, 'youtube')
    v = _video(cfg, r, 'S20991231_7')
    (v.dir / 'video.mp4').write_bytes(b'frame' * 200_000)
    save(v.dir / 'upload.json', {'file': str(v.dir / 'video.mp4'), 'title': 'T #Shorts'})
    monkeypatch.setattr(preflight, 'require', lambda *a: None)
    monkeypatch.setattr(stages, 'publish_time', lambda c, now=None: '')
    release.intend(v.dir, v.dir / 'video.mp4', 'now', 'T')
    release.submitted(v.dir, 'ALREADY')
    sent = []
    monkeypatch.setattr(stages.subprocess, 'run', lambda *a, **k: sent.append(a))
    with pytest.raises(Wait, match='not sent again'):
        stages.upload(stages.Ctx(cfg, v, {'id': 'upload'}))
    assert sent == []


# ---------------------------------------------------------------- 9: the release guard on every posting path
def ticketed(studio, tmp_path, monkeypatch, platform='youtube'):
    cfg, _ = studio()
    auto(cfg, 'youtube', 'tiktok')
    monkeypatch.setattr(preflight, 'problems', lambda folder, platform, stages=(): [])
    (tmp_path / 'video.mp4').write_bytes(b'export')
    save(tmp_path / 'upload.json', {'file': str(tmp_path / 'video.mp4'), 'title': 'T', 'description': 'D #a', 'ready': True})
    preflight.require(tmp_path, platform, cfg)
    return cfg


def test_guard_refuses_without_a_matching_fresh_release_check(studio, tmp_path, monkeypatch):
    with pytest.raises(preflight.Refused, match='no release check passed'):
        preflight.guard(tmp_path, 'youtube')
    ticketed(studio, tmp_path, monkeypatch)
    preflight.guard(tmp_path, 'youtube')
    with pytest.raises(preflight.Refused, match='no release check passed'):     # a ticket is per platform
        preflight.guard(tmp_path, 'tiktok')
    edit_upload(tmp_path, title='Changed')
    with pytest.raises(preflight.Refused, match='title changed after the release check'):
        preflight.guard(tmp_path, 'youtube')
    edit_upload(tmp_path, title='T')
    preflight.reject(tmp_path, 'youtube')
    with pytest.raises(preflight.Refused, match='rejected'):
        preflight.guard(tmp_path, 'youtube')
    preflight.revoke(tmp_path, 'youtube')
    tickets = json.loads((tmp_path / preflight.TICKET).read_text())
    tickets['youtube']['at'] = (dt.datetime.now() - dt.timedelta(minutes=61)).isoformat(timespec='seconds')
    save(tmp_path / preflight.TICKET, tickets)
    with pytest.raises(preflight.Refused, match='older than an hour'):
        preflight.guard(tmp_path, 'youtube')


def test_tiktok_posting_scripts_refuse_without_the_release_check(tmp_path, monkeypatch):
    import tiktok_post
    import tiktok_schedule
    save(tmp_path / 'upload.json', {'file': str(tmp_path / 'video.mp4'), 'title': 'T', 'description': 'D #a', 'ready': True})
    (tmp_path / 'video.mp4').write_bytes(b'export')
    touched = []
    monkeypatch.setattr(tiktok_schedule.a, 'device', lambda: touched.append('phone') or 'phone')
    monkeypatch.setattr(tiktok_post.a, 'device', lambda: touched.append('phone') or 'phone')
    with pytest.raises(tiktok_schedule.NotSent, match='not sent: release guard refused'):
        tiktok_schedule.schedule_one('S1', tmp_path / 'upload.json')
    with pytest.raises(preflight.Refused):
        tiktok_post.post(tmp_path / 'upload.json')
    assert touched == []


def test_youtube_uploader_refuses_without_the_release_check():
    """youtube_upload.py reads the owner's channel at import, so its guard is checked in the source: the guard is the
    first statement of upload() and a refusal exits with GUARD_EXIT, which the stage reads as 'nothing was sent'."""
    from pathlib import Path
    src = (Path(preflight.AGENCY) / 'youtube_upload.py').read_text(encoding='utf-8')
    body = src.split('def upload(spec_path, publish_at=\'\'):', 1)[1]
    first = [line.strip() for line in body.splitlines() if line.strip()][:2]
    assert first == ['from studio import preflight',
                     "preflight.guard(Path(spec_path).parent, 'youtube')     # no release check, stopped, rejected or changed: refuse"]
    assert 'sys.exit(GUARD_EXIT)' in src and 'GUARD_EXIT = 3' in src


def test_upload_stage_reads_a_guard_refusal_as_nothing_sent(studio, monkeypatch):
    cfg, r = _real(studio)
    v = _video(cfg, r, 'S20991231_8')
    (v.dir / 'video.mp4').write_bytes(b'frame' * 200_000)
    save(v.dir / 'upload.json', {'file': str(v.dir / 'video.mp4'), 'title': 'T #Shorts'})
    monkeypatch.setattr(preflight, 'require', lambda *a: None)
    monkeypatch.setattr(stages, 'publish_time', lambda c, now=None: '')
    monkeypatch.setattr(stages.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        returncode=3, stdout='', stderr='release guard refused: publishing is stopped'))
    with pytest.raises(Hold, match='refused before anything was sent'):
        stages.upload(stages.Ctx(cfg, v, {'id': 'upload'}))
    assert release.load(v.dir)['state'] == 'intended'                          # not 'unknown': nothing went out


def test_every_posting_path_calls_the_release_check():
    """The stages that post call preflight.require before their first side effect, and the three posting scripts
    call preflight.guard: a new posting path without them fails here."""
    from pathlib import Path
    agency = Path(preflight.AGENCY)
    for stage_file, call in (('sections/publish/run.py', "preflight.require(ctx.dir, 'youtube', ctx.cfg"),
                             ('sections/tiktok/run.py', "preflight.require(ctx.dir, 'tiktok', ctx.cfg")):
        assert call in (agency / stage_file).read_text(encoding='utf-8'), stage_file
    for script, platform in (('youtube_upload.py', 'youtube'), ('tiktok_schedule.py', 'tiktok'), ('tiktok_post.py', 'tiktok')):
        assert f"'{platform}')" in (agency / script).read_text(encoding='utf-8').split('preflight.guard(Path(', 1)[1][:60], script
    posting = [p for p in agency.rglob('*.py') if 'tests' not in p.parts and
               any(k in p.read_text(encoding='utf-8', errors='ignore') for k in ("'Veröffentlichen'", 'Veröffentlichen$', 'videos/upload?'))]
    assert {p.name for p in posting} <= {'youtube_upload.py', 'tiktok_schedule.py', 'tiktok_post.py'}, posting


# ---------------------------------------------------------------- the TikTok "same video" copy carries its evidence
def test_same_video_copy_carries_the_main_shorts_reports(studio, tmp_path, monkeypatch):
    from sections.tiktok import run as tiktok
    en = tmp_path / 'en'
    en.mkdir()
    (en / 'video.mp4').write_bytes(b'main short')
    for name in ('qc.json', 'review.json', 'media_probe.json', 'storyboard.json'):
        save(en / name, {'from': 'main'})
    save(en / 'pro_job.json', {'title': 'Main title', 'tags': ['history'], 'lang': 'en'})
    monkeypatch.setattr(tiktok, 'english_ready', lambda ctx: en)
    out = tmp_path / 'copy'
    out.mkdir()
    ctx = SimpleNamespace(dir=out, st={'src': str(tmp_path / 'job.json')})
    tiktok.adopt_same(ctx)
    assert (out / 'video.mp4').read_bytes() == b'main short'
    for name in ('qc.json', 'review.json', 'media_probe.json', 'storyboard.json'):
        assert json.loads((out / name).read_text()) == {'from': 'main'}
    assert json.loads((out / 'upload.json').read_text())['ai_disclosure'] is True


# ---------------------------------------------------------------- 7: reasons on the dashboard
def test_dashboard_shows_why_a_video_is_not_posted(tmp_path, monkeypatch):
    from sections.ui import context, routes_state
    cfg = context.for_root(tmp_path / 'data')
    monkeypatch.setattr(context, '_override', cfg)
    folder = tmp_path / 'S20991231_9'
    folder.mkdir()
    (folder / 'video.mp4').write_bytes(b'export')
    save(folder / 'upload.json', {'title': 'T', 'description': 'D'})
    st = {'stages': {'upload': {'status': 'waiting', 'wait_reason': 'release check failed - nothing was sent: '
                                'technical QC: the video did not pass'}}}
    preflight.stop(cfg, 'holiday')
    info = routes_state.release_status(folder, st)
    assert info['reasons'][0].startswith('publishing is stopped (emergency stop (holiday))')
    assert 'technical QC: the video did not pass' in info['reasons'][1]
    preflight.approve(folder, 'youtube')
    edit_upload(folder, title='New')
    info = routes_state.release_status(folder, st)
    assert info['decision'] == 'approved' and 'the title changed' in info['approval_outdated']


def test_dashboard_reject_revoke_and_emergency_stop_routes(tmp_path, monkeypatch):
    from tests.sections.test_dashboard_routes import LocalRequest
    from sections.ui import context, routes_media
    cfg = context.for_root(tmp_path / 'data')
    monkeypatch.setattr(context, '_override', cfg)
    folder = tmp_path / 'S20991231_1'
    folder.mkdir()
    (folder / 'video.mp4').write_bytes(b'export')
    save(folder / 'upload.json', {'title': 'T', 'description': 'D'})
    monkeypatch.setattr(routes_media, 'find_folder', lambda vid: folder if vid == 'S20991231_1' else None)

    def post(path, payload):
        req = LocalRequest(path, payload=payload, headers={'X-Dashboard': '1'})
        req.do_POST()
        return req.code, req.body()
    code, body = post('/api/approve', {'id': 'S20991231_1', 'action': 'reject', 'reason': 'not this one'})
    assert code == 200 and preflight.rejected(folder, 'youtube')
    code, body = post('/api/approve', {'id': 'S20991231_1', 'action': 'revoke'})
    assert code == 200 and not preflight.decision(folder, 'youtube')
    assert post('/api/approve', {'id': 'S20991231_1', 'action': 'publish-now'})[0] == 400
    code, body = post('/api/publishing', {'stop': True, 'reason': 'audit'})
    assert code == 200 and preflight.stopped(cfg)['reason'] == 'audit'
    assert post('/api/publishing', {'stop': 'yes'})[0] == 400
    code, body = post('/api/publishing', {'stop': False})
    assert code == 200 and preflight.stopped(cfg) is None
    refused = LocalRequest('/api/publishing', payload={'stop': False})                  # no X-Dashboard header
    refused.do_POST()
    assert refused.code == 403


def test_dashboard_turning_on_automatic_posting_needs_confirmation(studio, monkeypatch):
    from tests.sections.test_dashboard_routes import LocalRequest
    from pathlib import Path
    from sections.ui import context
    cfg, _ = studio()
    monkeypatch.setattr(context, '_override', context.Workspace(Path(cfg.path), 'test', Path(cfg.root),
                                                                Path(cfg.tiktok_root), False, cfg))
    req = LocalRequest('/api/platforms', payload={'youtube': {'approve': 'auto'}}, headers={'X-Dashboard': '1'})
    req.do_POST()
    assert req.code == 400 and req.body()['needs_confirmation'] is True
    assert platforms.load(cfg)['youtube']['approve'] == 'each'
    req = LocalRequest('/api/platforms', payload={'youtube': {'approve': 'auto'}, 'confirm_auto': True},
                       headers={'X-Dashboard': '1'})
    req.do_POST()
    assert req.code == 200 and platforms.load(cfg)['youtube']['approve'] == 'auto'


def test_command_line_decisions_and_stop(studio, monkeypatch, capsys):
    from studio import __main__ as cli
    cfg, _ = studio()
    folder = cfg.daily / '2099-12-31' / 'S20991231_2'
    folder.mkdir(parents=True)
    (folder / 'video.mp4').write_bytes(b'export')
    save(folder / 'upload.json', {'title': 'T', 'description': 'D'})
    monkeypatch.setattr(cli.config, 'load', lambda *a, **k: cfg)
    cli.main(['release', 'S20991231_2', '--approve'])
    assert preflight.approved(folder, 'youtube')
    cli.main(['release', 'S20991231_2', '--reject', 'off-brand'])
    assert 'off-brand' in preflight.rejected(folder, 'youtube')
    cli.main(['release', 'S20991231_2', '--revoke'])
    assert not preflight.decision(folder, 'youtube')
    cli.main(['publishing', 'stop', 'audit'])
    assert preflight.stopped(cfg)['reason'] == 'audit'
    cli.main(['publishing', 'resume'])
    assert preflight.stopped(cfg) is None
    assert 'publishing allowed' in capsys.readouterr().out


def test_no_real_posting_happens_in_tests():
    """A guard for this suite itself: the release guard refuses in a folder without a release check, so even a
    mistaken call to a posting script from a test cannot reach a platform."""
    with pytest.raises(preflight.Refused):
        preflight.guard(__import__('pathlib').Path('/nonexistent-folder'), 'youtube')


def test_ffprobe_failure_does_not_become_an_unknown_release(tmp_path, monkeypatch):
    (tmp_path / 'video.mp4').write_bytes(b'x')
    monkeypatch.setattr('sections.edit.run.refresh_media_probe',
                        lambda folder: (_ for _ in ()).throw(subprocess.CalledProcessError(1, 'ffprobe')))
    with pytest.raises(Hold, match='cannot be measured'):
        preflight.require(tmp_path, 'youtube')
    assert not (tmp_path / release.FILE).exists()


def test_concurrent_platform_saves_do_not_collide(studio):
    import threading
    cfg, _ = studio()
    errors = []

    def save_once(mode):
        try:
            platforms.save(cfg, {'youtube': {'approve': mode}}, confirm_auto=True)
        except Exception as exc:                                    # the old fixed temp file failed here
            errors.append(exc)
    threads = [threading.Thread(target=save_once, args=('auto' if i % 2 else 'each',)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and platforms.load(cfg)['youtube']['approve'] in ('auto', 'each')
    assert not list(platforms.path(cfg).parent.glob('*.tmp'))


@pytest.mark.parametrize('change, message', [
    ('stop', 'emergency stop'), ('revoke', 'waiting for your approval'),
    ('mode', 'waiting for your approval'), ('post', 'posting is paused'),
    ('package', 'package_sha256 changed'), ('launch', 'not launched'),
])
def test_final_guard_reads_live_policy_and_prepared_package(studio, tmp_path, monkeypatch, change, message):
    cfg, _ = studio()
    folder = tmp_path / 'video'
    folder.mkdir()
    (folder / 'video.mp4').write_bytes(b'export')
    save(folder / 'upload.json', {'title': 'T #Shorts', 'description': 'Description', 'tags': ['first']})
    prepared = json.loads((folder / 'upload.json').read_text())
    monkeypatch.setattr(preflight, 'problems', lambda *_: [])
    if change in ('revoke', 'post', 'package'):
        preflight.approve(folder, 'youtube')
    else:
        platforms.save(cfg, {'youtube': {'approve': 'auto'}}, confirm_auto=True)
    preflight.require(folder, 'youtube', cfg)
    preflight.guard_prepared(folder / 'upload.json', 'youtube', prepared)
    if change == 'stop':
        preflight.stop(cfg)
    elif change == 'revoke':
        preflight.revoke(folder, 'youtube')
    elif change == 'mode':
        platforms.save(cfg, {'youtube': {'approve': 'each'}})
    elif change == 'post':
        platforms.save(cfg, {'youtube': {'post': False}})
    elif change == 'package':
        save(folder / 'upload.json', {**prepared, 'tags': ['changed']})
    elif change == 'launch':
        (cfg.root / 'onboarding').mkdir()
        save(cfg.root / 'onboarding' / 'active.json', {'key': 'test'})
    with pytest.raises(preflight.Refused, match=message):
        preflight.guard_prepared(folder / 'upload.json', 'youtube', prepared, final=True)


def test_child_and_its_tiktok_copy_inherit_parent_create_only(studio, monkeypatch):
    from tests.conftest import add_job
    cfg, _ = studio()
    parent = add_job(cfg, 'L1', fmt='long', post=True)
    child = add_job(cfg, 'S1', parent='L1', parent_dir=str(parent))
    copy = cfg.root / 'TikTok' / 'S1_DE'
    copy.mkdir(parents=True)
    save(copy / 'state.json', {'src': str(child.parent / 'jobs' / 'S1.json')})
    for folder in (child, copy):
        folder.mkdir(exist_ok=True)
        (folder / 'video.mp4').write_bytes(b'export')
    monkeypatch.setattr(preflight, 'problems', lambda *_: [])
    platforms.save(cfg, {p: {'approve': 'auto'} for p in ('youtube', 'tiktok')}, confirm_auto=True)
    preflight.require(child, 'youtube', cfg)
    preflight.require(copy, 'tiktok', cfg)
    add_job(cfg, 'L1', fmt='long', post=False)
    for folder, platform in ((child, 'youtube'), (copy, 'tiktok')):
        with pytest.raises(preflight.Refused, match='create only'):
            preflight.guard(folder, platform)
        with pytest.raises(Wait, match='create only'):
            preflight.require(folder, platform, cfg)
    assert 'create only' in preflight.create_only_reason(parent)
    (child.parent / 'jobs' / 'L1.json').unlink()
    assert 'cannot be verified' in preflight.create_only_reason(child)


def test_tiktok_final_tap_does_not_run_after_stop_or_revoke(studio, monkeypatch, tmp_path):
    import tiktok_schedule as ts
    cfg, _ = studio()
    up = tmp_path / 'upload.json'
    spec = {'title': 'T', 'description': 'D #tag'}
    save(up, spec)
    (tmp_path / 'video.mp4').write_bytes(b'export')
    monkeypatch.setattr(preflight, 'problems', lambda *_: [])
    preflight.approve(tmp_path, 'tiktok')
    preflight.require(tmp_path, 'tiktok', cfg)
    monkeypatch.setattr(ts.a, 'find', lambda *_: object())
    monkeypatch.setattr(ts.a, 'pause', lambda *_: preflight.revoke(tmp_path, 'tiktok'))
    monkeypatch.setattr(ts.a, 'tap', lambda *_: pytest.fail('must not tap after revocation'))
    with pytest.raises(preflight.Refused, match='waiting for your approval'):
        ts.publish(lambda: preflight.guard_prepared(up, 'tiktok', spec, final=True))


@pytest.mark.parametrize('text,clear', [
    ('Copyright check complete\nNo issues found', True),
    ('Checking your content\nNo issues found', False),
    ('Copyright check complete\nCopyright claim', False),
    ('Copyright check complete\nNo issues found\nStill checking your content', False),
])
def test_youtube_rights_require_positive_clearance(monkeypatch, text, clear):
    import importlib
    import sys
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules, 'config', SimpleNamespace(CHANNEL='test-channel', CFG={}, require=lambda: None))
    monkeypatch.delitem(sys.modules, 'youtube_upload', raising=False)
    mod = importlib.import_module('youtube_upload')
    try:
        if clear:
            mod._require_clear_copyright(text)
        else:
            with pytest.raises(RuntimeError, match='copyright checks'):
                mod._require_clear_copyright(text)
    finally:
        sys.modules.pop('youtube_upload', None)
