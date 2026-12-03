"""The dashboard gateway over real HTTP: owner session, Host, Origin, CSRF, paths, limits and replay protection."""
import http.client
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

import dashboard
from sections.ui import context, router, security


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_DASHBOARD_OWNER', str(tmp_path / 'owner.json'))
    monkeypatch.setattr(context, '_override', context.for_root(tmp_path / 'data'))
    security.SESSIONS.clear()
    security.LIMITER.reset()
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), dashboard.H)
    port = httpd.server_address[1]
    monkeypatch.setattr(dashboard, 'PORT', port)
    monkeypatch.setattr(dashboard, 'LOCAL_HOSTS', security.allowed_hosts(port))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    key = security.new_owner_key()
    yield type('Server', (), {'port': port, 'key': key, 'origin': f'http://127.0.0.1:{port}'})
    httpd.shutdown()
    httpd.server_close()


def call(srv, method, path, body=None, headers=None, host=None, raw=None):
    conn = http.client.HTTPConnection('127.0.0.1', srv.port, timeout=10)
    h = {'Host': host or f'127.0.0.1:{srv.port}', **(headers or {})}
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    if data is not None and 'Content-Type' not in h:
        h['Content-Type'] = 'application/json'
    conn.request(method, path, body=data, headers=h)
    r = conn.getresponse()
    payload = r.read()
    conn.close()
    try:
        parsed = json.loads(payload) if payload else None
    except ValueError:
        parsed = payload
    return r.status, dict(r.getheaders()), parsed


def login(srv):
    status, headers, body = call(srv, 'POST', '/api/v2/session/login', {'key': srv.key}, {'Origin': srv.origin})
    assert status == 200 and body['ok'], body
    cookie = headers['Set-Cookie'].split(';')[0]
    _, _, session = call(srv, 'GET', '/api/v2/session', headers={'Cookie': cookie})
    return {'Cookie': cookie, 'Origin': srv.origin, 'X-CSRF-Token': session['data']['csrf'], 'X-Dashboard': '1'}


def test_private_pages_api_and_media_need_a_session(server):
    assert call(server, 'GET', '/')[:2][0] == 303
    assert call(server, 'GET', '/')[1]['Location'] == '/login'
    for path in ('/api/state', '/api/platforms', '/api/video/S20991231_1', '/preview/S20991231_1',
                 '/download/2099-12-31/S20991231_1', '/frame/2099-12-31/S20991231_1'):
        status, _, body = call(server, 'GET', path)
        if path.startswith('/api/'):
            assert status == 401 and body['error']['code'] == 'login_required', path
        else:
            assert status == 401, path
    status, headers, page = call(server, 'GET', '/login')
    assert status == 200 and headers['Content-Type'].startswith('text/html')
    assert call(server, 'GET', '/static/login.js')[0] == 200
    assert call(server, 'GET', '/static/login.css')[0] == 200
    status, headers, _ = call(server, 'GET', '/static/css/factory-brand.css')
    assert status == 200 and headers['Content-Type'].startswith('text/css')
    assert call(server, 'GET', '/static/css/studio.css')[1]['Location'] == '/login'


def test_login_cookie_and_logout(server):
    status, _, body = call(server, 'POST', '/api/v2/session/login', {'key': 'wrong'}, {'Origin': server.origin})
    assert status == 401 and body['error']['message'] == 'wrong owner key'
    status, headers, body = call(server, 'POST', '/api/v2/session/login', {'key': server.key}, {'Origin': server.origin})
    cookie = headers['Set-Cookie']
    assert status == 200 and 'HttpOnly' in cookie and 'SameSite=Strict' in cookie and 'Path=/' in cookie
    assert 'Domain' not in cookie and server.key not in json.dumps(body)
    auth = login(server)
    assert call(server, 'GET', '/api/platforms', headers={'Cookie': auth['Cookie']})[0] == 200
    status, headers, page = call(server, 'GET', '/', headers={'Cookie': auth['Cookie']})
    assert status == 200 and b'/static/js/app.js' in page and headers['Cache-Control'] == 'no-store'
    assert call(server, 'POST', '/api/v2/session/logout', {}, auth)[0] == 200
    assert call(server, 'GET', '/api/platforms', headers={'Cookie': auth['Cookie']})[0] == 401


def test_login_is_rate_limited_and_needs_the_dashboard_origin(server):
    assert call(server, 'POST', '/api/v2/session/login', {'key': server.key})[0] == 403             # no Origin
    assert call(server, 'POST', '/api/v2/session/login', {'key': server.key},
                {'Origin': 'http://evil.example'})[0] == 403
    for _ in range(security.LOGIN_FAILURES):
        call(server, 'POST', '/api/v2/session/login', {'key': 'x'}, {'Origin': server.origin})
    status, _, body = call(server, 'POST', '/api/v2/session/login', {'key': server.key}, {'Origin': server.origin})
    assert status == 429 and body['error']['retryable'] is True


def test_mutations_need_origin_csrf_and_same_site(server):
    auth = login(server)
    body = {'stop': True, 'reason': 'test'}
    for broken in ({'X-CSRF-Token': ''}, {'X-CSRF-Token': 'forged'}, {'Origin': 'http://evil.example'},
                   {'Origin': f'http://localhost:{server.port}'}, {'Sec-Fetch-Site': 'cross-site'}):
        status, _, answer = call(server, 'POST', '/api/publishing', body, {**auth, **broken})
        assert status == 403 and answer['ok'] is False, broken
    assert not (server_root := context.current().studio_dir / 'PUBLISHING_STOPPED').exists()
    status, _, answer = call(server, 'POST', '/api/publishing', body, auth)
    assert status == 200 and server_root.exists()
    assert call(server, 'POST', '/api/publishing', {'stop': False}, auth)[0] == 200


def test_host_names_other_than_this_dashboard_are_refused(server):
    auth = login(server)
    for host in ('evil.example', f'evil.example:{server.port}', f'127.0.0.1:{server.port + 1}'):
        assert call(server, 'GET', '/api/platforms', headers={'Cookie': auth['Cookie']}, host=host)[0] == 403
    conn = http.client.HTTPConnection('127.0.0.1', server.port, timeout=10)      # no Host header at all
    conn.putrequest('GET', '/api/platforms', skip_host=True)
    conn.putheader('Cookie', auth['Cookie'])
    conn.endheaders()
    assert conn.getresponse().status == 403
    conn.close()
    status, headers, _ = call(server, 'GET', '/api/platforms?a=1', host=f'localhost:{server.port}')
    assert status == 308 and headers['Location'] == f'{server.origin}/api/platforms?a=1'
    assert call(server, 'POST', '/api/publishing', {'stop': True}, auth, host=f'localhost:{server.port}')[0] == 403


def test_paths_cannot_leave_their_folders(server, tmp_path, monkeypatch):
    auth = {'Cookie': login(server)['Cookie']}
    for path in ('/download/../dashboard.py', '/static/../dashboard.py', '/static/./login.js'):
        assert call(server, 'GET', path, headers=auth)[0] == 400, path
    for path in ('/download/%2e%2e/x', '/static/%2e%2e/dashboard.py', '/api/video/%2e%2e', '/preview/S1/../../etc'):
        assert call(server, 'GET', path, headers=auth)[0] in (400, 404), path
    web = tmp_path / 'web'
    web.mkdir()
    (tmp_path / 'secret.js').write_text('secret')
    (web / 'escape.js').symlink_to(tmp_path / 'secret.js')
    (web / '.hidden.js').write_text('x')
    (web / 'ok.js').write_text('ok')
    monkeypatch.setattr(dashboard, 'WEB', web)
    assert call(server, 'GET', '/static/ok.js', headers=auth)[0] == 200
    assert call(server, 'GET', '/static/escape.js', headers=auth)[0] == 404
    assert call(server, 'GET', '/static/.hidden.js', headers=auth)[0] == 404


def test_bodies_are_bounded_and_errors_are_consistent(server, monkeypatch):
    auth = login(server)
    status, _, body = call(server, 'POST', '/api/v2/session/login', raw=b'{broken', headers={'Origin': server.origin})
    assert status == 400 and body == {'ok': False, 'error': {'code': 'bad_request', 'message': 'the request body is '
                                       'not valid JSON', 'details': {}, 'retryable': False}, 'request_id': body['request_id']}
    status, _, body = call(server, 'POST', '/api/v2/session/login', raw=b'key=x',
                           headers={'Origin': server.origin, 'Content-Type': 'application/x-www-form-urlencoded'})
    assert status == 415
    conn = http.client.HTTPConnection('127.0.0.1', server.port, timeout=10)
    conn.putrequest('POST', '/api/publishing', skip_host=True)
    for name, value in {**auth, 'Host': f'127.0.0.1:{server.port}', 'Content-Length': str(2 << 20)}.items():
        conn.putheader(name, value)
    conn.endheaders()
    assert conn.getresponse().status == 413
    conn.close()
    assert call(server, 'GET', '/api/approve', headers={'Cookie': auth['Cookie']})[0] == 405
    assert call(server, 'GET', '/nowhere', headers={'Cookie': auth['Cookie']})[0] == 404
    from sections.ui import routes_state
    monkeypatch.setattr(routes_state, 'state', lambda: (_ for _ in ()).throw(RuntimeError('secret path /home/x')))
    status, _, body = call(server, 'GET', '/api/state', headers={'Cookie': auth['Cookie']})
    assert status == 500 and body['ok'] is False and 'secret' not in json.dumps(body)


def test_security_headers_on_every_answer(server):
    auth = {'Cookie': login(server)['Cookie']}
    for path in ('/login', '/api/state', '/', '/static/js/app.js'):
        _, headers, _ = call(server, 'GET', path, headers=auth if path != '/login' else None)
        assert headers['X-Content-Type-Options'] == 'nosniff' and headers['X-Frame-Options'] == 'DENY'
        assert headers['Referrer-Policy'] == 'no-referrer' and "frame-ancestors 'none'" in headers['Content-Security-Policy']
        assert 'FactoryDashboard' in headers['Server'] and 'Python' not in headers['Server']
        assert "script-src 'self'" in headers['Content-Security-Policy'] and "'unsafe-inline'" not in headers['Content-Security-Policy']
        assert 'Content-Security-Policy-Report-Only' not in headers       # enforced everywhere since the classic page retired


def test_a_repeated_command_runs_once(server, monkeypatch):
    from studio import preflight
    auth = login(server)
    calls = []
    real_stop = preflight.stop

    def slow_stop(cfg, reason=''):
        calls.append(reason)
        time.sleep(0.3)
        return real_stop(cfg, reason)
    monkeypatch.setattr(preflight, 'stop', slow_stop)
    headers = {**auth, 'Idempotency-Key': 'click-1'}
    results = []
    threads = [threading.Thread(target=lambda: results.append(call(server, 'POST', '/api/publishing',
                                                                   {'stop': True, 'reason': 'twice'}, headers)))
               for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls == ['twice'] and [r[0] for r in results] == [200, 200, 200]
    assert len({json.dumps(r[2], sort_keys=True) for r in results}) == 1           # the same answer, replayed
    call(server, 'POST', '/api/publishing', {'stop': True, 'reason': 'again'}, {**auth, 'Idempotency-Key': 'click-2'})
    assert calls == ['twice', 'again']


def test_sessions_expire_and_a_new_key_ends_them(server, monkeypatch):
    auth = login(server)
    sid = auth['Cookie'].split('=', 1)[1]
    security.SESSIONS.get(sid).seen -= security.IDLE_SECONDS + 1
    assert call(server, 'GET', '/api/platforms', headers={'Cookie': auth['Cookie']})[0] == 401
    auth = login(server)
    security.new_owner_key()
    assert call(server, 'GET', '/api/platforms', headers={'Cookie': auth['Cookie']})[0] == 401


def test_owner_key_is_stored_only_as_a_verifier(server, tmp_path):
    stored = (tmp_path / 'owner.json').read_text()
    assert server.key not in stored and json.loads(stored)['scheme'] == 'scrypt'
    if os.name == 'posix':
        assert (tmp_path / 'owner.json').stat().st_mode & 0o077 == 0
    assert security.check_owner_key(server.key) and not security.check_owner_key(server.key + 'x')


def test_every_route_in_the_table_has_a_handler_and_every_post_is_protected():
    for route in router.ROUTES:
        assert route.access in ('public', 'page', 'api', 'media')
        if route.method == 'POST' and route.access == 'public':
            assert route.pattern == r'/api/v2/session/login'
    sample = {'/': 'GET', '/api/state': 'GET', '/api/x/active': 'GET', '/api/approve': 'POST', '/api/extra_post': 'POST',
              '/api/onboarding/quick/test': 'POST', '/api/onboarding/channel/history': 'GET', '/download/d/S1': 'GET'}
    for path, method in sample.items():
        assert router.find(method, path) is not None, path


def test_factory_floor_and_pilot_route_are_private_and_do_not_guess_progress(server):
    from PIL import Image
    from studio.state import write_json

    ref = 'L20991231_41'
    folder = context.current().daily / '2099-12-31' / ref
    inbox = folder / 'art/inbox'
    inbox.mkdir(parents=True)
    Image.new('RGB', (72, 48), '#345678').save(inbox / 'A1.png')
    write_json(folder / 'state.json', {'title': 'Synthetic demo', 'status': 'running',
                                       'pipeline': [{'id': 'render'}],
                                       'stages': {'art': {'status': 'done'},
                                                  'render': {'status': 'running', 'started': 'one'}}})
    floor = '/api/v2/production-floor?job=' + ref
    pilot = '/pilot-opening/' + ref
    for private in (floor, pilot, '/api/v2/production-floor/image?job=' + ref + '&key=A1'):
        assert call(server, 'GET', private)[0] == 401
    assert call(server, 'GET', '/static/factory-floor.html')[0] == 303
    auth = login(server)
    assert call(server, 'GET', '/static/factory-floor.html', headers=auth)[0] == 200
    _, _, result = call(server, 'GET', floor, headers=auth)
    job = result['data']['job']
    assert job['artwork_total'] == 1 and job['artwork'][0]['key'] == 'A1'
    assert job['render']['active'] is True and job['render']['done'] is None
    code, headers, thumb = call(server, 'GET', job['artwork'][0]['url'], headers=auth)
    assert code == 200 and headers['Content-Type'] == 'image/jpeg' and thumb.startswith(bytes((255, 216)))
    assert call(server, 'GET', pilot, headers=auth)[0] == 404
