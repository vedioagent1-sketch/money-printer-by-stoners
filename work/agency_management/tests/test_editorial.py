"""Editorial hold: Setup channels hold videos with unresolved problems; overrides are tied to the exact export."""
import json

import pytest

from onboarding import service
from onboarding.store import Store
from studio import editorial, stages
from studio.resources import Wait
from tests.test_onboarding import draft
from tests.test_release import ctx, make_video  # noqa: F401  (fixture)

IDS = {'opening', 'review', 'upload'}


def bad_checks(folder):
    (folder / 'opening.json').write_text(json.dumps({'ok': False, 'note': 'no tile shows the canister'}))
    (folder / 'review.json').write_text(json.dumps([{'defects': [{'severity': 'high', 'note': 'off-topic poster'}]}]))


def setup_channel(root, hold=True):
    store = Store(root)
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    if not hold:
        service.edit_channel(store, key, {'editorial_hold': False})
    service.activate(store, key)


def test_original_installation_is_never_held(tmp_path):
    video = make_video(tmp_path)
    bad_checks(tmp_path)
    assert editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data') is None


def test_setup_channel_holds_and_explains(tmp_path):
    video = make_video(tmp_path)
    bad_checks(tmp_path)
    setup_channel(tmp_path / 'data')
    reason = editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data')
    assert 'opening not proven' in reason and '1 serious picture problem' in reason and '--override' in reason


def test_override_applies_to_that_export_only(tmp_path):
    video = make_video(tmp_path)
    bad_checks(tmp_path)
    setup_channel(tmp_path / 'data')
    with pytest.raises(ValueError):
        editorial.override(tmp_path, video, '  ')
    editorial.override(tmp_path, video, 'poster is a deliberate comparison')
    assert editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data') is None
    make_video(tmp_path, b're-rendered' * 100_000)                       # a new export needs a new decision
    assert editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data') is not None


def test_channel_can_switch_holds_off(tmp_path):
    video = make_video(tmp_path)
    bad_checks(tmp_path)
    setup_channel(tmp_path / 'data', hold=False)
    assert editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data') is None


def test_upload_stage_waits_on_a_hold(ctx, monkeypatch):                # noqa: F811
    ctx.st['pipeline'] = [{'id': 'opening'}, {'id': 'review'}, {'id': 'upload'}]   # the pro pipeline's checks ran
    bad_checks(ctx.dir)
    setup_channel(ctx.cfg.root)
    monkeypatch.setattr(stages.subprocess, 'run', lambda *a, **k: pytest.fail('uploaded despite the hold'))
    with pytest.raises(Wait, match='editorial hold'):
        stages.upload(ctx)

def test_first_week_requires_owner_even_after_clean_review(tmp_path):
    from datetime import datetime, timedelta
    data = tmp_path / 'data'
    setup_channel(data)
    active = json.loads((data / 'onboarding/active.json').read_text())
    launch = data / 'onboarding/launch.json'
    video = make_video(tmp_path)
    for age, expected in [(1, True), (8, False)]:
        launch.write_text(json.dumps(dict(active, approved=True, at=(datetime.now()-timedelta(days=age)).isoformat())))
        assert bool(editorial.hold_reason(tmp_path, video, IDS, data)) == expected
    launch.write_text(json.dumps(dict(active, approved=True, at=datetime.now().isoformat())))
    editorial.override(tmp_path, video, 'Owner checked this export')
    assert editorial.hold_reason(tmp_path, video, IDS, data) is None


def test_override_is_bound_to_the_whole_export(tmp_path):
    head, tail = b'h' * (1 << 20), b't' * (1 << 20)
    video = make_video(tmp_path, head + b'middle one' + tail)
    bad_checks(tmp_path)
    setup_channel(tmp_path / 'data')
    editorial.override(tmp_path, video, 'checked by the owner')
    assert editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data') is None
    make_video(tmp_path, head + b'middle two' + tail)    # same size, start and end: only the full hash differs
    assert editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data') is not None


def test_an_override_from_before_full_fingerprints_no_longer_counts(tmp_path):
    from studio import release
    video = make_video(tmp_path)
    bad_checks(tmp_path)
    setup_channel(tmp_path / 'data')
    (tmp_path / editorial.OVERRIDE).write_text(json.dumps({'fingerprint': release.fingerprint(video), 'reason': 'old'}))
    assert editorial.hold_reason(tmp_path, video, IDS, tmp_path / 'data') is not None
