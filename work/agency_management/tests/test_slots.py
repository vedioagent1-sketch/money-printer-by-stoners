"""Owner, 22 Nov: choose how many videos are MADE per day and how many are POSTED per day, per platform; extras queue."""
import datetime as dt
import json
from types import SimpleNamespace

import pytest

import channel_rules
import daily_writer
from studio import platforms, slots, stages
from studio.resources import Wait
from tests.test_channel_rules import MONDAY, activate_space, data  # noqa: F401  (fixture)

NOON = dt.datetime(2026, 11, 23, 8, 0)


def test_times_spread_over_the_day_and_follow_the_count():
    assert slots.spread(5) == ['09:00', '12:00', '15:00', '18:00', '21:00']
    assert slots.spread(3) == ['09:00', '15:00', '21:00'] and slots.spread(1) == ['15:00'] and slots.spread(0) == []
    assert slots.times_for(2, ['18:00', '09:30']) == ['09:30', '18:00']
    assert slots.times_for(3, ['18:00']) == slots.spread(3)              # the count wins over a short list


def test_make_5_post_3_queues_the_rest_into_the_next_day():
    booked, got = [], []
    for _ in range(5):
        s = slots.next_slot(['12:00', '18:00', '21:00'], 3, booked, NOON)
        booked.append(s)
        got.append(s.strftime('%d %H:%M'))
    assert got == ['23 12:00', '23 18:00', '23 21:00', '24 12:00', '24 18:00']
    assert slots.queue(booked, NOON, 3) == {'waiting': 2, 'days': 0.7, 'last': '2026-11-24'}


def test_a_missed_time_today_posts_at_once_and_a_full_day_moves_on():
    late = dt.datetime(2026, 11, 23, 13, 0)
    assert slots.next_slot(['09:00', '12:00'], 2, [], late) == late                 # 09:00 missed: out now
    full = [dt.datetime(2026, 11, 23, 9), late]
    assert slots.next_slot(['09:00', '12:00'], 2, full, late) == dt.datetime(2026, 11, 24, 9)
    assert slots.next_slot(['09:00'], 0, [], late) is None                          # posts 0 a day


def test_booked_times_come_from_release_records_and_old_uploads(tmp_path):
    def video(name, **files):
        d = tmp_path / 'Daily' / '2026-11-23' / name
        d.mkdir(parents=True)
        for f, v in files.items():
            (d / f'{f}.json').write_text(json.dumps(v))
        return d
    video('S20261123_1', release={'state': 'scheduled', 'slot': '2026-11-23 12:00'})
    video('S20261123_2', published={'publish_at': '2026-11-23 18:00'})                 # old factory upload
    video('S20261123_3', release={'state': 'intended', 'slot': 'now', 'history': [{'to': 'intended', 'at': '2026-11-23T07:30:00'}]})
    me = video('S20261123_4', release={'state': 'scheduled', 'slot': '2026-11-24 12:00'})
    video('L20261123', release={'state': 'scheduled', 'slot': '2026-11-23 19:00'})
    got = sorted(t.strftime('%d %H:%M') for t in slots.youtube_booked(tmp_path, 'short', exclude=me))
    assert got == ['23 07:30', '23 12:00', '23 18:00']
    assert [t.hour for t in slots.youtube_booked(tmp_path, 'long')] == [19]


# ---------------- settings ----------------
def test_default_posting_is_exactly_the_old_schedule(studio):
    cfg, _ = studio()
    p = platforms.load(cfg)
    assert p['youtube']['shorts_per_day'] == 5 and p['youtube']['short_times'] == ['09:00', '12:00', '15:00', '18:00', '21:00']
    assert p['youtube']['long_times'] == ['19:00'] and p['tiktok']['per_day'] == 3 and p['tiktok']['times'] == ['12:00', '18:00', '21:00']


@pytest.mark.parametrize('bad, why', [
    ({'youtube': {'shorts_per_day': 9}}, 'must be 0-5'),
    ({'youtube': {'long_per_day': 2}}, 'must be 0-1'),
    ({'tiktok': {'per_day': 6}}, 'must be 0-5'),
    ({'tiktok': {'times': ['25:00', '1', '2']}}, 'look like 18:00'),
])
def test_posting_over_the_safe_caps_is_refused(studio, bad, why):
    cfg, _ = studio()
    with pytest.raises(ValueError, match=why):
        platforms.save(cfg, bad)


def test_fewer_posts_get_evenly_spread_times(studio):
    cfg, _ = studio()
    p = platforms.save(cfg, {'youtube': {'shorts_per_day': 3}, 'tiktok': {'per_day': 2, 'times': ['20:00', '11:00']}})
    assert p['youtube']['short_times'] == ['09:00', '15:00', '21:00'] and p['tiktok']['times'] == ['11:00', '20:00']
    assert 'posts 3 Shorts + 1 long/day' in platforms.summary(cfg)


# ---------------- the upload step uses it ----------------
def test_youtube_upload_takes_the_next_free_posting_time(studio):
    cfg, _ = studio()
    platforms.save(cfg, {'youtube': {'shorts_per_day': 2, 'short_times': ['12:00', '18:00']}})
    day = cfg.root / 'Daily' / '2026-11-23'
    for k, slot in ((1, '2026-11-23 12:00'), (2, '2026-11-23 18:00')):
        (day / f'S20261123_{k}').mkdir(parents=True)
        (day / f'S20261123_{k}' / 'release.json').write_text(json.dumps({'state': 'scheduled', 'slot': slot}))
    (day / 'S20261123_3').mkdir()
    ctx = SimpleNamespace(cfg=cfg, dir=day / 'S20261123_3', st={})
    assert stages.publish_time(ctx, now=NOON) == '2026-11-24 12:00'              # today is full: tomorrow, in the queue
    platforms.save(cfg, {'youtube': {'shorts_per_day': 0}})
    with pytest.raises(Wait, match='waits in the queue'):
        stages.publish_time(ctx, now=NOON)


# ---------------- making ----------------
def test_up_to_8_shorts_a_day_can_be_made(data):  # noqa: F811
    activate_space(data, shorts_per_day=12, long_per_week=9)
    plan = channel_rules.day_plan('20261123', MONDAY)
    assert len(plan.short_ids) == channel_rules.MAX_SHORTS == 8 and plan.long_id == 'L20261123'


def test_eight_shorts_may_reuse_an_ending_only_after_all_five_are_used():
    ends = ['debate', 'prediction', 'ranking', 'challenge', 'open-loop', 'debate', 'ranking', 'challenge']
    hooks = ['statistic', 'mistake', 'contrarian', 'insider', 'question', 'impossible', 'receipt', 'statistic']
    jobs = [{'id': f'S20991231_{i}', 'format': 'short', 'hook_type': h, 'ending_type': e,
             'script': f'Opening {i} line here. Middle part {i}. Different close {i}.'} for i, (h, e) in enumerate(zip(hooks, ends))]
    assert not [p for p in daily_writer.sameness(jobs) if 'repeated' in p]
    jobs[7]['ending_type'] = 'debate'                                       # a third "debate": too many
    assert any('ending_type repeated' in p for p in daily_writer.sameness(jobs))
