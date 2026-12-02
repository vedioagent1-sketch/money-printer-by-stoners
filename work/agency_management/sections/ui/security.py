"""Local owner authentication and request protection for the dashboard.

Layers (docs/dashboard, master architecture §21-23): loopback binding -> exact Host -> owner session -> Origin and
CSRF token on every mutation -> the engine's own release checks.

* Owner key: a random key made in a terminal (``python dashboard.py --new-owner-key``, or the start script launcher
  on first use). Only a scrypt verifier is stored, in ``dashboard_owner.json`` next to ``config.local.json``
  (untracked, owner-only permissions; ``FACTORY_DASHBOARD_OWNER`` points elsewhere for tests).
* Sessions live in memory only: a dashboard restart needs a new login. Cookie ``fv_session``: HttpOnly,
  SameSite=Strict, host-only, Path=/. 8 h without activity or 24 h in total ends a session. Plain HTTP on loopback:
  the Secure flag is not set because it would stop the cookie from working at all; there is no TLS on loopback.
* Login attempts are limited (5 failures per minute, then 429 for a minute).
* Every mutation needs the exact dashboard Origin, the session's CSRF token (``X-CSRF-Token``) and, when the browser
  sends it, ``Sec-Fetch-Site: same-origin``.

Limit: this protects against other web pages and other local users of the browser, not against software that already
runs as the same Ubuntu user and can read files and processes directly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime as dt
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any

AGENCY = Path(__file__).resolve().parents[2]
COOKIE = 'fv_session'
IDLE_SECONDS = 8 * 3600
MAX_SECONDS = 24 * 3600
MAX_SESSIONS = 20
LOGIN_FAILURES = 5
LOGIN_WINDOW = 60
SCRYPT = {'n': 2 ** 14, 'r': 8, 'p': 1}


def owner_file() -> Path:
    return Path(os.environ.get('FACTORY_DASHBOARD_OWNER') or AGENCY / 'dashboard_owner.json')


def _verifier(key: str, salt: bytes) -> bytes:
    return hashlib.scrypt(key.encode('utf-8'), salt=salt, dklen=32, **SCRYPT)


def new_owner_key() -> str:
    """Make a new owner key, store only its verifier, and return the key (shown once in the terminal)."""
    key = secrets.token_urlsafe(18)                       # 144 bits
    salt = secrets.token_bytes(16)
    rec = {'scheme': 'scrypt', **SCRYPT, 'salt': salt.hex(), 'verifier': _verifier(key, salt).hex(),
           'created': dt.datetime.now().isoformat(timespec='seconds')}
    path = owner_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(rec, f)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    SESSIONS.clear()                                      # a new key ends every existing session
    return key


def has_owner_key() -> bool:
    return owner_file().is_file()


def check_owner_key(key: str) -> bool:
    try:
        rec = json.loads(owner_file().read_text(encoding='utf-8'))
        salt, want = bytes.fromhex(rec['salt']), bytes.fromhex(rec['verifier'])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not isinstance(key, str) or not key or len(key) > 200:
        return False
    return hmac.compare_digest(_verifier(key, salt), want)


@dataclass
class Session:
    sid: str
    csrf: str
    created: float = field(default_factory=time.time)
    seen: float = field(default_factory=time.time)

    def expired(self, now: float) -> bool:
        return now - self.seen > IDLE_SECONDS or now - self.created > MAX_SECONDS


class Sessions:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_id: dict[str, Session] = {}

    def create(self) -> Session:
        with self._lock:
            now = time.time()
            self._by_id = {k: s for k, s in self._by_id.items() if not s.expired(now)}
            while len(self._by_id) >= MAX_SESSIONS:                     # bounded: the oldest goes first
                self._by_id.pop(min(self._by_id.values(), key=lambda s: s.seen).sid)
            s = Session(secrets.token_urlsafe(32), secrets.token_urlsafe(32))
            self._by_id[s.sid] = s
            return s

    def get(self, sid: str | None) -> Session | None:
        if not sid:
            return None
        with self._lock:
            s = self._by_id.get(sid)
            if s is None:
                return None
            now = time.time()
            if s.expired(now):
                self._by_id.pop(sid, None)
                return None
            s.seen = now
            return s

    def end(self, sid: str | None) -> None:
        with self._lock:
            self._by_id.pop(sid or '', None)

    def clear(self) -> None:
        with self._lock:
            self._by_id.clear()


SESSIONS = Sessions()


class LoginLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fails: list[float] = []

    def blocked(self) -> bool:
        with self._lock:
            now = time.time()
            self._fails = [t for t in self._fails if now - t < LOGIN_WINDOW]
            return len(self._fails) >= LOGIN_FAILURES

    def failed(self) -> None:
        with self._lock:
            self._fails.append(time.time())

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()


LIMITER = LoginLimiter()


def cookie_value(header: str | None) -> str | None:
    for part in (header or '').split(';'):
        name, _, value = part.strip().partition('=')
        if name == COOKIE and value:
            return value
    return None


def set_cookie(session: Session) -> str:
    return f'{COOKIE}={session.sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={MAX_SECONDS}'


def clear_cookie() -> str:
    return f'{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'


def canonical_origin(port: int) -> str:
    return f'http://127.0.0.1:{port}'


def allowed_hosts(port: int) -> set[str]:
    return {f'{name}:{port}' for name in ('localhost', '127.0.0.1', '[::1]')}


def mutation_problem(headers: Any, session: Session | None, port: int) -> str | None:
    """None when a state-changing request may run, else why it is refused (403)."""
    if session is None:
        return 'login required'
    if (headers.get('Origin') or '') != canonical_origin(port):
        return 'request from another origin'
    site = headers.get('Sec-Fetch-Site')
    if site is not None and site not in ('same-origin', 'none'):
        return 'cross-site request'
    token = headers.get('X-CSRF-Token') or ''
    if not hmac.compare_digest(token.encode(), session.csrf.encode()):
        return 'missing or wrong CSRF token'
    return None


# Response headers for every dashboard answer. CSP_STRICT is enforced on every response (the app has no inline
# script since the classic page was retired); CSP_ENFORCED is the minimum kept for reference.
CSP_ENFORCED = "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
CSP_STRICT = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
              "media-src 'self' blob:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; "
              "object-src 'none'; base-uri 'none'; form-action 'self'")
HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'X-Frame-Options': 'DENY',
    'Cross-Origin-Opener-Policy': 'same-origin',
    'Cross-Origin-Resource-Policy': 'same-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), usb=(), payment=(), interest-cohort=()',
}
