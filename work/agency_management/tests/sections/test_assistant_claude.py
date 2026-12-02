"""Assistant > Ask Claude: one ongoing session, one message at a time, the answer kept once (Claude is faked)."""
import json

import pytest

from sections.ui import assistant_claude as A, router
from sections.ui.http import HttpError


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(A, '_data', lambda: tmp_path)
    alive, calls = set(), []

    class P:
        def __init__(self, args, **kw):
            calls.append(args)
            self.pid = 4000 + len(calls)
            alive.add(self.pid)
    monkeypatch.setattr(A.subprocess, 'Popen', P)
    monkeypatch.setattr(A, '_alive', lambda pid: pid in alive)
    return tmp_path, alive, calls


def test_routes_are_owner_only():
    assert router.find('GET', '/api/v2/assistant/claude').access == 'api'
    assert router.find('POST', '/api/v2/assistant/claude/clear').access == 'api'


def test_conversation(home):
    tmp, alive, calls = home
    c = A.say({'text': 'Make a comic story about Thor'})
    assert c['thinking'] and '--permission-mode' in calls[0] and calls[0][calls[0].index('--permission-mode') + 1] == 'auto'
    with pytest.raises(HttpError):
        A.say({'text': 'again'})
    alive.clear()
    (tmp / '_studio' / 'assistant_claude.log').write_text(json.dumps({'type': 'result', 'result': 'Ordered L20261203_1.', 'session_id': 's9'}))
    c = A.chat()
    assert [m['who'] for m in c['messages']] == ['me', 'claude'] and c['messages'][1]['text'] == 'Ordered L20261203_1.'
    assert A.chat()['messages'] == c['messages']                 # kept once
    A.say({'text': 'thanks'})
    assert calls[-1][-2:] == ['--resume', 's9']
    with pytest.raises(HttpError):
        A.say({'text': ''})
