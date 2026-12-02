"""The nightly writer follows the chosen channel plan; the original channel keeps its brief and "Copied?" rule."""
import datetime as dt
import json

import pytest

import channel_rules
import daily_writer
from onboarding import service
from onboarding.store import Store
from tests.test_onboarding import draft

MONDAY, FRIDAY = dt.date(2026, 11, 23), dt.date(2026, 11, 27)


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(channel_rules, 'DATA', tmp_path)
    return tmp_path


def activate_space(data, **edits):
    store = Store(data)
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    if edits:
        service.edit_channel(store, key, edits)
    service.activate(store, key)
    return key


def test_a_fresh_install_writes_nothing_until_setup(data):
    # 22 Nov sandbox: without a plan the writer used the original channel's own brief (Marvel/DC) on any installation
    plan = channel_rules.day_plan('20261123', MONDAY)
    assert plan.count == 0 and plan.brief == '' and plan.source == 'no plan'


def test_plan_drives_count_brief_and_long_days(data):
    activate_space(data, shorts_per_day=3, long_per_week=2)
    mon, fri = channel_rules.day_plan('20261123', MONDAY), channel_rules.day_plan('20261127', FRIDAY)
    assert mon.short_ids == ('S20261123_1', 'S20261123_2', 'S20261123_3') and mon.long_id == 'L20261123'
    assert fri.long_id is None and fri.count == 3
    assert mon.compare_id is None and 'Copied' not in mon.brief and 'Marvel' not in mon.brief
    assert 'space history' in mon.brief and 'One decision, one object per episode.' in mon.brief


def test_writer_prompt_and_parser_follow_the_plan(data):
    activate_space(data, shorts_per_day=2, long_per_week=0)
    prompt = daily_writer.prompt_for('20261127')
    assert 'exactly 2 objects' in prompt and 'S20261127_1, S20261127_2' in prompt and 'L20261127' not in prompt
    job = lambda i: {'id': f'S20261127_{i}', 'format': 'short', 'title': f'Why Apollo {i} mattered',
                     'script': ' '.join(['word'] * 60), 'description': 'd', 'tags': ['t'], 'broll': ['b']}
    good, problems = daily_writer.parse_jobs(json.dumps([job(1), job(2)]), '20261127')
    assert len(good) == 2 and not problems                          # no "compare" field demanded


def test_switching_the_plan_off_stops_writing(data):
    activate_space(data)
    service.activate(Store(data), None)
    assert channel_rules.day_plan('20261123', MONDAY).count == 0       # no other channel's brief takes over


def test_unknown_plan_cannot_be_activated(data):
    with pytest.raises(KeyError):
        service.activate(Store(data), 'nope')
