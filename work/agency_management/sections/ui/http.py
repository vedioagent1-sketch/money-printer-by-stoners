"""Consistent JSON answers for the dashboard API (v2) and request-body parsing.

Success: ``{"ok": true, "data": ..., "revision": ..., "request_id": ..., "generated_at": ...}``.
Error: ``{"ok": false, "error": {"code", "message", "details", "retryable"}, "request_id": ...}`` with a real HTTP
status. Messages are plain English and never contain tracebacks, paths to private files or credentials. Legacy
endpoints keep their own payloads (they are adapters over the same services).
"""
from __future__ import annotations

import datetime as dt
import json
import secrets
from typing import Any

MAX_BODY = 1 << 20          # 1 MiB: every dashboard request body is small JSON

STATUS_CODES = {400: 'bad_request', 401: 'login_required', 403: 'forbidden', 404: 'not_found', 405: 'method_not_allowed',
                409: 'conflict', 413: 'too_large', 415: 'unsupported_media_type', 422: 'invalid', 429: 'rate_limited',
                500: 'internal_error', 503: 'unavailable'}


class HttpError(Exception):
    def __init__(self, status: int, message: str, code: str | None = None, *, retryable: bool = False,
                 details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status, self.message, self.retryable = status, message, retryable
        self.code = code or STATUS_CODES.get(status, 'error')
        self.details = details or {}


def request_id() -> str:
    return secrets.token_hex(6)


def now() -> str:
    return dt.datetime.now().isoformat(timespec='seconds')


def ok(data: Any, revision: str = '', rid: str | None = None) -> dict[str, Any]:
    return {'ok': True, 'data': data, 'revision': revision, 'request_id': rid or request_id(), 'generated_at': now()}


def error(exc: HttpError, rid: str | None = None) -> dict[str, Any]:
    return {'ok': False, 'error': {'code': exc.code, 'message': exc.message, 'details': exc.details,
                                   'retryable': exc.retryable}, 'request_id': rid or request_id()}


def read_json(handler: Any) -> dict[str, Any]:
    """The request body as a JSON object; raises HttpError 413 / 415 / 400."""
    try:
        length = int(handler.headers.get('Content-Length') or 0)
    except ValueError:
        raise HttpError(400, 'invalid Content-Length') from None
    if length > MAX_BODY:
        raise HttpError(413, 'request body too large')
    if length and 'application/json' not in (handler.headers.get('Content-Type') or ''):
        raise HttpError(415, 'send JSON (Content-Type: application/json)')
    raw = handler.rfile.read(length) if length else b''
    try:
        body = json.loads(raw or b'{}')
    except (ValueError, UnicodeDecodeError):
        raise HttpError(400, 'the request body is not valid JSON') from None
    if not isinstance(body, dict):
        raise HttpError(400, 'the request body must be a JSON object')
    return body
