"""ChatGPT's daily picture limit: recognised (also on a reopened chat), waited out until it resets, never charged."""
import datetime as dt
import hashlib
from unittest.mock import Mock

from studio import stages_comic as comic
from studio.state import read_json, write_json

comic._lib()
import chatgpt_image as image  # noqa: E402

URL = 'https://chatgpt.com/c/01234567-890a-bcde-f012-3456789abcde'
PROMPT = 'Make one illustration.'
LIMIT_REPLY = ('region "Conversation"\n- heading "ChatGPT said:"\n- paragraph: Image generation failed because you have '
               'reached your daily image generation limit.\n- paragraph: Limit resets in: 1 hour and 52 minutes '
               '(approximately 2:59 AM Pakistan time).')


def test_the_reset_time_is_read_from_chatgpts_reply():
    now = dt.datetime(2026, 12, 5, 1, 5)
    assert image.limit_until(LIMIT_REPLY, now) == '2026-12-05T02:59'          # 1 h 52 min + 2 min margin
    assert image.limit_until('resets in 3 hours', now) == '2026-12-05T04:07'
    assert image.limit_until('no time given', now) == ''
    assert image.picture_state(LIMIT_REPLY) == 'limit'


def test_a_reopened_chat_that_hit_the_limit_is_recorded_as_a_limit(tmp_path, monkeypatch):
    path = tmp_path / 'art/raw/20261205-010713-A14.json'
    write_json(path, {'key': 'A14', 'sent': True, 'images': [], 'error': 'no image after 10 minutes', 'chat': URL,
                      'prompt_sha256': hashlib.sha256(PROMPT.encode()).hexdigest()})
    (tmp_path / 'art/inbox').mkdir()
    n = Mock()
    n.run.return_value = 7
    n.call.side_effect = lambda name, _: {'pages': [{'page': 7, 'url': URL}]} if name == 'tabs' else {}
    monkeypatch.setattr(image, 'Neo', lambda: n)
    shots = iter(['region "Conversation"\n- heading "You said:"', LIMIT_REPLY])      # placeholder first, then the reply
    monkeypatch.setattr(image, 'snap', lambda *_: next(shots))
    monkeypatch.setattr(image.time, 'sleep', lambda s: None)
    rec = image.recover_pending(tmp_path, 'A14', PROMPT)
    assert rec['limit'] and not rec['waiting'] and rec['limit_until'] and 'limit' in rec['error']
    assert read_json(path)['limit']


def test_limit_turnaways_do_not_use_the_allowance_and_the_art_step_waits_until_the_reset(tmp_path):
    at = dt.datetime.now() + dt.timedelta(minutes=40)
    assert abs((comic._limit_until({'limit_until': at.isoformat(timespec='minutes')}) - at).total_seconds()) < 60
    later = comic._limit_until({})                                              # no reset time: three hours
    assert dt.timedelta(hours=2, minutes=59) < later - dt.datetime.now() <= dt.timedelta(hours=3)
    from sections.ui import floor_insights
    raw = tmp_path / 'art/raw'
    raw.mkdir(parents=True)
    write_json(raw / 'a-A1.json', {'sent': True, 'images': [{'file': 'x'}]})
    write_json(raw / 'a-A2.json', {'sent': True, 'images': [], 'limit': True})
    write_json(raw / 'a-A3.json', {'sent': False})
    assert floor_insights.allowance(tmp_path)['used'] == 1
