"""The system checks the internet itself: online work waits while it is down and continues when it is back."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from studio import resources, stages_comic as comic
from studio.resources import Wait
from studio.state import write_json

REAL_CHECK = resources.check_internet          # captured at import, before the tests' offline stub


def test_online_needs_wait_while_the_internet_is_down():
    cfg = SimpleNamespace()
    down = {'internet': lambda: resources.OFFLINE, 'browser': lambda: None}
    assert resources.check('browser', cfg, down) == resources.OFFLINE
    assert resources.check('ai', cfg, down) == resources.OFFLINE
    assert resources.check('phone', cfg, {**down, 'phone': lambda: None}) is None      # offline work is not held
    assert resources.check('browser', cfg, {'internet': lambda: None, 'browser': lambda: None}) is None


def test_the_internet_check_asks_the_network_once_per_window(monkeypatch):
    calls = []
    monkeypatch.setattr(resources, 'port_open', lambda host, port, timeout=2: calls.append(host) or False)
    clock = iter([100.0, 105.0, 120.0])
    monkeypatch.setattr(resources.time, 'monotonic', lambda: next(clock))
    monkeypatch.setitem(resources._online, 'at', -1e9)
    assert REAL_CHECK() == resources.OFFLINE and len(calls) == len(resources.ONLINE_HOSTS)
    assert REAL_CHECK() == resources.OFFLINE and len(calls) == len(resources.ONLINE_HOSTS)   # cached
    monkeypatch.setattr(resources, 'port_open', lambda host, port, timeout=2: True)
    assert REAL_CHECK() is None                                                          # back: work continues


def test_no_picture_request_is_sent_while_offline(tmp_path, monkeypatch):
    comic._lib()
    import chatgpt_image as image
    (tmp_path / 'art/inbox').mkdir(parents=True)
    write_json(tmp_path / 'art_plan.json', {'cast': [], 'scenes': {'Q1': {'prompt': 'a castle at dawn'}}})
    write_json(tmp_path / 'script.json', {'chapters': [{'id': 'c1', 'title': 'Castle', 'art': ['Q1'],
                                                        'text': 'Dawn breaks.', 'cues': {'Q1': 'Dawn breaks'}}]})
    ctx = SimpleNamespace(dir=tmp_path, stage={'id': 'art'}, cfg=SimpleNamespace(studio_dir=tmp_path))
    monkeypatch.setattr(comic, '_budget', lambda _: {'images': 10, 'clips': 3})
    monkeypatch.setattr(comic, '_tidy_chats', lambda _: None)
    monkeypatch.setattr(comic, '_sheet_strips', lambda *a: {})
    monkeypatch.setattr(image, 'recover_pending', lambda *a: None)
    monkeypatch.setattr(comic, 'check_internet', lambda: resources.OFFLINE)
    draw = Mock()
    monkeypatch.setattr(image, 'draw', draw)
    with pytest.raises(Wait, match='paused before .*: no internet'):
        comic.art(ctx)
    assert not draw.called and not list(Path(tmp_path / 'art/inbox').glob('Q1*'))
