"""Local dashboard HTTP server and compatibility imports for existing commands."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import json

from sections.ui.shared import PORT as PORT

from sections.ui.shared import (
    jload as jload,
)

from sections.ui.reports import (
    log_events as log_events,
    ago as ago,
    stage_name as stage_name,
    studio_states as studio_states,
    studio_current as studio_current,
    video_state as video_state,
    day_videos as day_videos,
    tiktok_list as tiktok_list,
    journal as journal,
    fixes as fixes,
    extras as extras,
    pipeline_rows as pipeline_rows,
)

from sections.ui.routes_state import (
    health as health,
    upcoming as upcoming,
    video_detail as video_detail,
    tt_handle as tt_handle,
    state as state,
)

from sections.ui.process_scan import (
    engine_alive as engine_alive,
    _secs as _secs,
    ps_unix as ps_unix,
    processes as processes,
    typical_minutes as typical_minutes,
    job_progress as job_progress,
    active as active,
    pid_alive as pid_alive,
)

from sections.ui.routes_media import (
    find_folder as find_folder,
    section_video_folder as section_video_folder,
    frame as frame,
    flow_data as flow_data,
    flow_image as flow_image,
)

from sections.ui.routes_orders import (
    first_request as first_request,
    capabilities as capabilities,
)

from sections.ui.routes_state import ReadRoutes

from sections.ui.routes_media import MediaRoutes

from sections.ui.routes_orders import OrderRoutes

from sections.ui.routes_onboarding import OnboardingRoutes

from sections.ui import commands, router, security
from sections.ui.http import HttpError, error as json_error, ok as json_ok, read_json

import sys
from pathlib import Path

WEB = Path(__file__).resolve().parent / 'dashboard_web'
STATIC_TYPES = {'.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml',
                '.png': 'image/png', '.ico': 'image/x-icon', '.html': 'text/html; charset=utf-8', '.json': 'application/json'}
LOCAL_HOSTS = security.allowed_hosts(PORT)


class H(ReadRoutes, OrderRoutes, OnboardingRoutes, MediaRoutes, BaseHTTPRequestHandler):
    """Gateway: Host -> route table -> owner session -> Origin + CSRF on mutations -> handler (docs/dashboard)."""
    server_version = 'FactoryDashboard'
    sys_version = ''
    session = None
    strict_csp = True           # every page is the app (no inline script): the strict policy is enforced everywhere

    # ------------------------------------------------------------------ responses
    def end_headers(self):
        for name, value in security.HEADERS.items():
            self.send_header(name, value)
        if self.strict_csp:
            self.send_header('Content-Security-Policy', security.CSP_STRICT)
        else:
            self.send_header('Content-Security-Policy', security.CSP_ENFORCED)
            self.send_header('Content-Security-Policy-Report-Only', security.CSP_STRICT)
        super().end_headers()

    def send_json(self, status, obj, cookie=None):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(data)

    def send_failure(self, exc):
        self.send_json(exc.status, json_error(exc))

    def _bytes(self, status, data, ctype, extra=()):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, status, location):
        self.send_response(status)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def _local_host(self):
        """Kept for older callers: True for a request addressed to this computer's dashboard."""
        return (self.headers.get('Host') or '').strip().lower() in LOCAL_HOSTS

    # ------------------------------------------------------------------ the gateway
    def _gate(self, method):
        """The route when the request may go on; otherwise the refusal has been sent and None is returned."""
        host = (self.headers.get('Host') or '').strip().lower()
        if host not in LOCAL_HOSTS:          # DNS rebinding and anything not addressed to this dashboard
            self.send_response(403); self.send_header('Content-Length', '0'); self.end_headers()
            return None
        path = self.path.split('?', 1)[0]
        if any(seg in ('.', '..') for seg in path.split('/')):
            self.send_failure(HttpError(400, 'invalid path'))
            return None
        route = router.find(method, path)
        if route is None:
            known = router.known_path(path)
            exc = HttpError(405 if known else 404, 'method not allowed' if known else 'not found')
            if not path.startswith('/api/'):
                self.send_response(exc.status); self.send_header('Content-Length', '0'); self.end_headers()
            else:
                self.send_failure(exc)
            return None
        canonical = f'127.0.0.1:{PORT}'
        if host != canonical:                # the session cookie belongs to one host: send aliases there first
            if method == 'GET':
                self._redirect(308, security.canonical_origin(PORT) + self.path)
            else:
                self.send_failure(HttpError(403, 'use ' + security.canonical_origin(PORT)))
            return None
        self.session = security.SESSIONS.get(security.cookie_value(self.headers.get('Cookie')))
        if route.access != 'public' and self.session is None:
            if route.access == 'page':
                self._redirect(303, '/login')
            else:
                self.send_failure(HttpError(401, 'login required'))
            return None
        if method == 'POST':
            if route.access == 'public':     # login: same origin only (no login CSRF)
                if (self.headers.get('Origin') or '') != security.canonical_origin(PORT):
                    self.send_failure(HttpError(403, 'request from another origin'))
                    return None
            else:
                why = security.mutation_problem(self.headers, self.session, PORT)
                if why:
                    self.send_failure(HttpError(403, why))
                    return None
            try:
                if int(self.headers.get('Content-Length') or 0) > 1 << 20:
                    self.send_failure(HttpError(413, 'request body too large'))
                    return None
            except ValueError:
                self.send_failure(HttpError(400, 'invalid Content-Length'))
                return None
        return route

    def do_GET(self):
        route = self._gate('GET')
        if route is None:
            return
        path = self.path.split('?', 1)[0]
        try:
            if path == '/login':
                if self.session is not None:
                    return self._redirect(303, '/')
                return self._static('login.html')
            if path.startswith('/pilot-opening/'):
                from sections.ui import releases
                from studio import comic_pilot

                candidate = section_video_folder(path.rsplit('/', 1)[1])
                if candidate is None:
                    raise HttpError(404, 'opening proof not found')
                folder, _ = releases.resolve(releases.ref_of(candidate))
                script = jload(folder / 'script.json') or {}
                if not isinstance(script, dict) or not comic_pilot.enabled(script) or not comic_pilot.valid_pass(folder, script):
                    raise HttpError(404, 'the current job has no qualified opening proof')
                return self.preview(folder, folder / comic_pilot.VIDEO)
            if path.startswith('/static/'):
                return self._static(path[len('/static/'):])
            if path in ('/', '/index.html'):
                return self._static('index.html')
            if path == '/api/v2/session':
                return self.send_json(200, json_ok({'csrf': self.session.csrf, 'owner_key': security.has_owner_key()}))
            if path in ('/api/v2/capabilities', '/api/v2/catalog', '/api/v2/hardware') or path.startswith('/api/v2/operations/'):
                from sections.ui import capabilities_center as cc
                if path.startswith('/api/v2/operations/'):
                    return self.send_json(200, json_ok(cc.operation(path.rsplit('/', 1)[1])))
                return self.send_json(200, json_ok({'/api/v2/capabilities': cc.capabilities, '/api/v2/catalog': cc.catalog,
                                                    '/api/v2/hardware': cc.hardware}[path]()))
            if path in ('/api/v2/production-floor', '/api/v2/production-floor/image'):
                from urllib.parse import parse_qs, urlsplit
                from sections.ui import production_floor
                query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                if path.endswith('/image'):
                    return self._bytes(200, production_floor.image(query.get('job'), query.get('key')), 'image/jpeg')
                return self.send_json(200, json_ok(production_floor.snapshot(query.get('job'))))
            if path == '/api/v2/render-profile':
                from sections.ui import engine_center as ec
                return self.send_json(200, json_ok(ec.render_profile()))
            if path in ('/api/v2/engine', '/api/v2/config', '/api/v2/audit'):
                from urllib.parse import parse_qs, urlsplit
                from sections.ui import engine_center as ec
                query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                if path == '/api/v2/audit':
                    try:
                        limit = max(1, min(1000, int(query.get('limit', '200'))))
                    except ValueError:
                        raise HttpError(422, 'limit must be a number') from None
                    return self.send_json(200, json_ok(ec.history(query.get('action', ''), limit)))
                return self.send_json(200, json_ok(ec.status() if path == '/api/v2/engine' else ec.config_view()))
            if path in ('/api/v2/voice', '/api/v2/voice/audio'):
                from urllib.parse import parse_qs, urlsplit
                from sections.ui import releases, voice_review
                query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                folder, _ = releases.resolve(query.get('job'))
                if path == '/api/v2/voice/audio':
                    return self.preview(folder, folder / 'narration.wav', content_type='audio/wav')
                return self.send_json(200, json_ok(voice_review.review(folder, releases.ref_of(folder))))
            if path in ('/api/v2/quality', '/api/v2/jobs/detail'):
                from urllib.parse import parse_qs, urlsplit
                from sections.ui import quality_center
                query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                if path == '/api/v2/quality':
                    return self.send_json(200, json_ok(quality_center.quality(query.get('section', ''),
                                                                              query.get('severity', ''), query.get('platform', ''))))
                return self.send_json(200, json_ok(quality_center.job_detail(query)))
            if path == '/api/v2/assistant/claude':
                from sections.ui import assistant_claude
                return self.send_json(200, json_ok(assistant_claude.chat()))
            if path == '/api/v2/releases':
                from urllib.parse import parse_qs, urlsplit
                from sections.ui import releases
                query = parse_qs(urlsplit(self.path).query)
                try:
                    page = int((query.get('page') or ['1'])[0])
                except ValueError:
                    raise HttpError(422, 'page must be a number') from None
                return self.send_json(200, json_ok(releases.queue((query.get('status') or [''])[0], page)))
            return ReadRoutes.do_GET(self)
        except HttpError as exc:
            return self.send_failure(exc)
        except Exception as exc:                                     # never a traceback or a 200 for a failure
            print(f'dashboard GET {path}: {type(exc).__name__}: {exc}', file=sys.stderr)
            return self.send_failure(HttpError(500, 'unexpected error - see the dashboard log'))

    def do_POST(self):
        route = self._gate('POST')
        if route is None:
            return
        path = self.path.split('?', 1)[0]
        key = (self.headers.get('Idempotency-Key') or '').strip()[:100]
        if not key and path.startswith('/api/v2/') and not path.startswith('/api/v2/session/'):
            return self.send_failure(HttpError(400, 'an Idempotency-Key header is required', 'idempotency_key_required'))
        if key and self.session is not None:
            replay_key = (self.session.sid, path, key)
            with commands.REPLAY.lock_for(replay_key):                # a second identical request waits, then replays
                previous = commands.REPLAY.answer(replay_key)
                if previous is not None:
                    self.wfile.write(previous)
                    return
                tee = self.wfile = commands.Tee(self.wfile)
                self._post(path)
                commands.REPLAY.remember(replay_key, bytes(tee.copy))
            return
        self._post(path)

    def _post(self, path):
        try:
            if path == '/api/v2/session/login':
                return self._login()
            if path == '/api/v2/session/logout':
                security.SESSIONS.end(self.session.sid)
                return self.send_json(200, json_ok({'logged_out': True}), cookie=security.clear_cookie())
            if path == '/api/v2/engine/control':
                from sections.ui import engine_center as ec
                return self.send_json(200, json_ok(ec.control(read_json(self))))
            if path == '/api/v2/render-profile':
                from sections.ui import engine_center as ec
                return self.send_json(200, json_ok(ec.select_render_profile(read_json(self))))
            if path == '/api/v2/capabilities/scan':
                from sections.ui import capabilities_center as cc
                read_json(self)
                return self.send_json(200, json_ok(cc.scan(benchmark=False)))
            if path == '/api/v2/capabilities/benchmark':
                from sections.ui import capabilities_center as cc
                read_json(self)
                return self.send_json(202, json_ok(cc.start_benchmark()))
            if path in ('/api/v2/voice/decision', '/api/v2/voice/regenerate'):
                from sections.ui import releases, voice_review
                body = read_json(self)
                folder, _ = releases.resolve(body.get('job'))
                action = voice_review.decide if path.endswith('decision') else voice_review.regenerate
                return self.send_json(200, json_ok(action(folder, body)))
            if path == '/api/v2/editorial/authorize':
                from sections.ui.quality_center import authorize_script
                return self.send_json(200, json_ok(authorize_script(read_json(self))))
            if path == '/api/v2/repairs':
                from sections.ui import quality_center
                return self.send_json(200, json_ok(quality_center.repair(read_json(self))))
            if path in ('/api/v2/assistant/claude', '/api/v2/assistant/claude/clear'):
                from sections.ui import assistant_claude
                body = read_json(self)
                return self.send_json(200, json_ok(assistant_claude.clear() if path.endswith('clear')
                                                   else assistant_claude.say(body)))
            if path.startswith('/api/v2/releases/'):
                from sections.ui import releases
                action = {'decision': releases.decide, 'reconcile': releases.reconcile,
                          'replace': releases.replace}[path.rsplit('/', 1)[1]]
                return self.send_json(200, json_ok(action(read_json(self))))
            return OrderRoutes.do_POST(self)
        except HttpError as exc:
            return self.send_failure(exc)
        except Exception as exc:
            print(f'dashboard POST {path}: {type(exc).__name__}: {exc}', file=sys.stderr)
            return self.send_failure(HttpError(500, 'unexpected error - see the dashboard log'))

    def _login(self):
        if security.LIMITER.blocked():
            raise HttpError(429, 'too many wrong keys - wait a minute', retryable=True)
        if not security.has_owner_key():
            raise HttpError(503, 'no owner key yet: run  python dashboard.py --new-owner-key  in a terminal')
        body = read_json(self)
        if not security.check_owner_key(str(body.get('key') or '')):
            security.LIMITER.failed()
            raise HttpError(401, 'wrong owner key')
        security.LIMITER.reset()
        session = security.SESSIONS.create()
        self.send_json(200, json_ok({'next': '/'}), cookie=security.set_cookie(session))

    def _static(self, name):
        """Files of dashboard_web/ only: known types, no hidden files, no way out of the folder (symlinks included)."""
        base = WEB.resolve()
        target = (WEB / name).resolve()
        if not target.is_relative_to(base) or not target.is_file() or target.suffix not in STATIC_TYPES \
                or any(part.startswith('.') for part in target.relative_to(base).parts):
            raise HttpError(404, 'not found')
        return self._bytes(200, target.read_bytes(), STATIC_TYPES[target.suffix])

    def log_message(self, *a):
        pass


def main(argv):
    if '--new-owner-key' in argv or ('--ensure-owner-key' in argv and not security.has_owner_key()):
        key = security.new_owner_key()
        print('\nYour dashboard owner key (shown only now - keep it somewhere safe):\n\n    ' + key + '\n\n'
              'Paste it on the login page. A new key logs out every open dashboard: python dashboard.py --new-owner-key\n')
        return
    if '--ensure-owner-key' in argv:
        return
    if not security.has_owner_key():
        print('No dashboard owner key yet. Run  python dashboard.py --new-owner-key  in a terminal to make one.', flush=True)
    print(f'dashboard on {security.canonical_origin(PORT)}', flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()


if __name__ == '__main__':
    main(sys.argv[1:])
