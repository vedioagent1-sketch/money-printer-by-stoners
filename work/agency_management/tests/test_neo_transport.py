"""The factory gives every browser connection back: Neo's pool is small and unclosed sessions block all pictures."""
import neo_transport


class _Resp:
    def __init__(self, sid=None):
        self.headers = {'Mcp-Session-Id': sid} if sid else {}

    def read(self):
        return b'data: {"result": {}}'

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def test_a_finished_connection_is_closed_once(monkeypatch):
    sent = []

    def urlopen(req, timeout=0):
        sent.append((req.get_method(), dict(req.header_items()).get('Mcp-session-id')))
        return _Resp('abc' if not sent[:-1] else None)
    monkeypatch.setattr(neo_transport.urllib.request, 'urlopen', urlopen)
    with neo_transport.Neo() as n:
        assert n.headers['Mcp-Session-Id'] == 'abc'
    n.close()
    assert sent == [('POST', None), ('DELETE', 'abc')]


def test_browser_down_errors_are_recognised():
    from studio import stages_comic as C
    assert C.BROWSER_DOWN.search("{'code': -32603, 'message': 'mcp session start failed: Failed to acquire connection "
                                 "from pool: Connection pool timed out'}")
    assert not C.BROWSER_DOWN.search('ChatGPT refused: policy')
