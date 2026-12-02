"""Release center (Phase 3): queue states, revision-checked decisions, reconciliation and replacement.
Nothing here posts: decisions go through studio.preflight / studio.release exactly as the CLI does."""
import json

import pytest

from sections.ui import context, releases
from sections.ui.http import HttpError
from studio import preflight, release
from tests.sections.test_dashboard_routes import LocalRequest


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


def job(root, vid, *, area='Daily', day='2099-12-31', post=None, upload=None, video=b'export'):
    folder = (root / 'TikTok' / vid) if area == 'TikTok' else (root / area / day / vid)
    save(folder / 'state.json', {'title': f'{vid} title', 'kind': 'tiktok' if area == 'TikTok' else 'youtube',
                                 'stages': {('schedule' if area == 'TikTok' else 'upload'): post or {'status': 'pending'}}})
    save(folder / 'upload.json', upload or {'title': f'{vid} title', 'description': 'Text #tag', 'caption': 'Text #tag'})
    (folder / 'video.mp4').write_bytes(video)
    return folder


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    monkeypatch.setattr(context, '_override', context.for_root(root))
    return root


WAIT = {'status': 'waiting', 'wait_reason': 'waiting for your approval of this exact video on YouTube - it passed every check'}


def test_queue_shows_every_release_state(ws):
    job(ws, 'S20991231_1', post=WAIT)
    job(ws, 'S20991231_2', post={'status': 'failed', 'error': 'release check failed - nothing was sent: technical QC: the video did not pass'})
    unknown = job(ws, 'S20991231_3')
    release.intend(unknown, unknown / 'video.mp4', 'now', 't')
    release.unknown(unknown, 'no answer')
    rejected = job(ws, 'S20991231_4')
    preflight.reject(rejected, 'youtube', 'off-brand')
    approved = job(ws, 'S20991231_5')
    preflight.approve(approved, 'youtube')
    posted = job(ws, 'S20991231_6')
    save(posted / 'published.json', {'video_id': 'abc'})
    job(ws, 'S20991231_7_DE', area='TikTok', post=WAIT)
    job(ws, 'S20991231_8', area='Extra')
    q = releases.queue()
    status = {j['ref']: j['status'] for j in q['jobs']}
    assert status == {'daily/2099-12-31/S20991231_1': 'needs_approval', 'daily/2099-12-31/S20991231_2': 'held',
                      'daily/2099-12-31/S20991231_3': 'unknown', 'daily/2099-12-31/S20991231_4': 'rejected',
                      'daily/2099-12-31/S20991231_5': 'approved', 'daily/2099-12-31/S20991231_6': 'posted',
                      'tiktok/S20991231_7_DE': 'needs_approval', 'extra/2099-12-31/S20991231_8': 'in_production'}
    assert q['counts']['needs_approval'] == 2 and releases.queue('held')['total'] == 1
    tt = next(j for j in q['jobs'] if j['platform'] == 'tiktok')
    assert tt['account'] == '@test_account' and tt['posted_text'] == 'Text #tag'
    with pytest.raises(HttpError) as bad:
        releases.queue('everything')
    assert bad.value.status == 422


def test_decisions_need_the_revision_the_owner_saw(ws):
    folder = job(ws, 'S20991231_1', post=WAIT)
    ref = 'daily/2099-12-31/S20991231_1'
    seen = releases.describe(folder, 'youtube')['revision']
    (folder / 'video.mp4').write_bytes(b'rendered again meanwhile')
    with pytest.raises(HttpError) as stale:
        releases.decide({'job': ref, 'action': 'approve', 'expected_revision': seen})
    assert stale.value.status == 409 and stale.value.code == 'stale_revision' and not preflight.approved(folder, 'youtube')
    fresh = stale.value.details['current']['revision']
    after = releases.decide({'job': ref, 'action': 'approve', 'expected_revision': fresh})
    assert after['status'] == 'approved' and preflight.approved(folder, 'youtube')
    after = releases.decide({'job': ref, 'action': 'reject', 'expected_revision': after['revision'], 'reason': 'no'})
    assert after['status'] == 'rejected' and 'no' in preflight.rejected(folder, 'youtube')
    after = releases.decide({'job': ref, 'action': 'revoke', 'expected_revision': after['revision']})
    assert after['decision'] == '' and after['status'] == 'needs_approval'


def test_metadata_or_account_changes_invalidate_the_approval(ws, monkeypatch):
    folder = job(ws, 'S20991231_1')
    preflight.approve(folder, 'youtube')
    assert releases.describe(folder, 'youtube')['status'] == 'approved'
    save(folder / 'upload.json', {'title': 'New title', 'description': 'Text #tag'})
    row = releases.describe(folder, 'youtube')
    assert row['status'] != 'approved' and row['approval_outdated'] == ['the title']
    save(folder / 'upload.json', {'title': 'S20991231_1 title', 'description': 'Text #tag', 'caption': 'Text #tag'})
    monkeypatch.setattr(preflight, 'destination', lambda platform: 'UC' + 'Z' * 22)
    assert releases.describe(folder, 'youtube')['approval_outdated'] == ['the destination account']


def test_posted_videos_cannot_be_decided_again(ws):
    folder = job(ws, 'S20991231_1')
    save(folder / 'published.json', {'video_id': 'abc'})
    row = releases.describe(folder, 'youtube')
    with pytest.raises(HttpError) as posted:
        releases.decide({'job': row['ref'], 'action': 'approve', 'expected_revision': row['revision']})
    assert posted.value.status == 409


def test_unknown_outcome_is_reconciled_never_retried(ws):
    folder = job(ws, 'S20991231_1')
    release.intend(folder, folder / 'video.mp4', 'now', 't')
    release.unknown(folder, 'timeout')
    row = releases.describe(folder, 'youtube')
    for bad in ({}, {'found': '<script>'}):
        with pytest.raises(HttpError) as refused:
            releases.reconcile({'job': row['ref'], 'expected_revision': row['revision'], **bad})
        assert refused.value.status == 422
    row = releases.reconcile({'job': row['ref'], 'expected_revision': row['revision'], 'found': 'dQw4w9WgXcQ'})
    assert row['status'] == 'posted' and release.load(folder)['remote_id'] == 'dQw4w9WgXcQ'
    with pytest.raises(HttpError) as again:
        releases.reconcile({'job': row['ref'], 'expected_revision': row['revision'], 'none': True})
    assert again.value.status == 409


def test_owner_confirms_nothing_was_uploaded(ws):
    folder = job(ws, 'S20991231_1')
    release.intend(folder, folder / 'video.mp4', 'now', 't')
    release.unknown(folder, 'timeout')
    row = releases.describe(folder, 'youtube')
    row = releases.reconcile({'job': row['ref'], 'expected_revision': row['revision'], 'none': True})
    assert release.load(folder)['state'] == 'intended' and row['status'] != 'unknown'


def test_replacement_of_a_released_video(ws):
    folder = job(ws, 'S20991231_1')
    release.intend(folder, folder / 'video.mp4', 'now', 't')
    release.submitted(folder, 'OLD')
    (folder / 'video.mp4').write_bytes(b'new cut')
    row = releases.describe(folder, 'youtube')
    with pytest.raises(HttpError) as no_reason:
        releases.replace({'job': row['ref'], 'expected_revision': row['revision'], 'reason': ' '})
    assert no_reason.value.status == 422
    row = releases.replace({'job': row['ref'], 'expected_revision': row['revision'], 'reason': 'old one deleted in Studio'})
    assert row['release']['replace_allowed'] is True


def test_job_references_are_scoped_and_contained(ws, tmp_path):
    job(ws, 'S20991231_1')
    for ref in ('', 'S20991231_1', 'daily/../S20991231_1', 'daily/2099-12-31/../../x', 'tiktok/S1', 'other/2099-12-31/S20991231_1'):
        with pytest.raises(HttpError) as bad:
            releases.resolve(ref)
        assert bad.value.status == 422, ref
    with pytest.raises(HttpError) as missing:
        releases.resolve('daily/2099-12-31/S20991231_9')
    assert missing.value.status == 404
    outside = tmp_path / 'elsewhere' / 'S20991231_5'
    outside.mkdir(parents=True)
    (ws / 'Daily' / '2099-12-31').mkdir(parents=True, exist_ok=True)
    (ws / 'Daily' / '2099-12-31' / 'S20991231_5').symlink_to(outside)
    with pytest.raises(HttpError) as escaped:
        releases.resolve('daily/2099-12-31/S20991231_5')
    assert escaped.value.status == 404


def test_release_center_over_the_gateway(ws):
    folder = job(ws, 'S20991231_1', post=WAIT)
    listing = LocalRequest('/api/v2/releases?status=needs_approval')
    listing.do_GET()
    body = json.loads(listing.wfile.getvalue().split(b'\r\n\r\n', 1)[-1] or listing.wfile.getvalue())
    row = body['data']['jobs'][0]
    no_key = LocalRequest('/api/v2/releases/decision', payload={'job': row['ref'], 'action': 'approve',
                                                               'expected_revision': row['revision']},
                          headers={'Content-Type': 'application/json'})
    no_key.do_POST()
    assert no_key.code == 400 and not preflight.decision(folder, 'youtube')
    ok = LocalRequest('/api/v2/releases/decision', payload={'job': row['ref'], 'action': 'approve',
                                                           'expected_revision': row['revision']},
                      headers={'Content-Type': 'application/json', 'Idempotency-Key': 'k1'})
    ok.do_POST()
    assert ok.code == 200 and preflight.approved(folder, 'youtube')
    stale = LocalRequest('/api/v2/releases/decision', payload={'job': row['ref'], 'action': 'reject',
                                                              'expected_revision': row['revision']},
                         headers={'Content-Type': 'application/json', 'Idempotency-Key': 'k2'})
    stale.do_POST()
    assert stale.code == 409 and preflight.approved(folder, 'youtube')


def test_an_approval_from_the_release_center_never_releases_a_failed_check(ws, tmp_path, monkeypatch):
    folder = job(ws, 'S20991231_1', post=WAIT)
    row = releases.describe(folder, 'youtube')
    releases.decide({'job': row['ref'], 'action': 'approve', 'expected_revision': row['revision']})
    monkeypatch.setattr(preflight, 'problems', lambda f, p, stages=(): ['technical QC: the video did not pass'])
    from sections.engine.context import Hold
    with pytest.raises(Hold, match='technical QC'):
        preflight.require(folder, 'youtube')
