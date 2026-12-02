import socket
import urllib.request
from unittest.mock import Mock

import pytest

from sections.facts import sources_v2


@pytest.mark.parametrize('address', ['127.0.0.1', '10.0.0.1', '::ffff:127.0.0.1', '224.0.0.1'])
def test_citation_rejects_nonpublic_dns_before_opening_a_socket(monkeypatch, address):
    targets = [(socket.AF_INET, socket.SOCK_STREAM, 0, '', (address, 443))]
    monkeypatch.setattr(socket, 'getaddrinfo', Mock(return_value=targets))
    create = Mock()
    monkeypatch.setattr(socket, 'socket', create)
    with pytest.raises(ValueError, match='non-public'):
        sources_v2._public_connect(('citation.example', 443), 1)
    create.assert_not_called()


def test_citation_connects_to_the_checked_address(monkeypatch):
    target = ('8.8.8.8', 443)
    resolve = Mock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, '', target)])
    monkeypatch.setattr(socket, 'getaddrinfo', resolve)
    conn = Mock()
    monkeypatch.setattr(socket, 'socket', Mock(return_value=conn))
    assert sources_v2._public_connect(('citation.example', 443), 1) is conn
    resolve.assert_called_once_with('citation.example', 443, type=socket.SOCK_STREAM)
    conn.connect.assert_called_once_with(target)


@pytest.mark.parametrize('url', ['file:///tmp/test', 'https://user@citation.example/', 'http://citation.example/',
                                'https://citation.example:9000/'])
def test_redirect_rejects_invalid_citation_destination(url):
    req = urllib.request.Request('https://citation.example/')
    with pytest.raises(ValueError):
        sources_v2._RedirectHandler().redirect_request(req, None, 302, '', {}, url)
