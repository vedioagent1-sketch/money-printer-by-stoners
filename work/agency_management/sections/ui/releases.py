"""Release center: the queue of videos and the owner's release decisions (master architecture §9, Phase 3).

Reads come from the engine's own files (state.json, approval.json, release.json, published.json / tiktok.json);
decisions go through ``studio.preflight`` and ``studio.release`` - the dashboard never writes a decision, ticket or
report itself. Every decision carries the ``revision`` the owner saw: if the video, its metadata, the account, the
decision or the release record changed since then, the request is refused with 409 instead of approving something
the owner did not look at.

A job is named by a scoped reference, never by its id alone (a TikTok copy and a YouTube video can share a prefix,
and the same id could exist in Daily and Extra): ``daily/<day>/<id>``, ``extra/<day>/<id>`` or ``tiktok/<id>``.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import threading
from typing import Any

from . import audit, context as ctx
from .http import HttpError

VID = re.compile(r'[SL]\d{8}(?:_\d+)?(?:_[A-Z]{2})?')
DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
STATUSES = ('needs_approval', 'held', 'unknown', 'rejected', 'approved', 'posted', 'in_production')
PAGE = 50

_hash_lock = threading.Lock()
_hashes: dict[tuple[str, int, int], str] = {}


def video_hash(path: Path) -> str:
    """SHA-256 of a video, cached by (path, size, modification time) so a refresh never re-hashes unchanged files."""
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    with _hash_lock:
        if key in _hashes:
            return _hashes[key]
    with path.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    with _hash_lock:
        if len(_hashes) > 2000:
            _hashes.clear()
        _hashes[key] = digest
    return digest


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- job references
def ref_of(folder: Path) -> str:
    ws = ctx.current()
    if folder.parent == ws.tiktok:
        return f'tiktok/{folder.name}'
    area = 'extra' if folder.parent.parent == ws.extra else 'daily'
    return f'{area}/{folder.parent.name}/{folder.name}'


def resolve(ref: object) -> tuple[Path, str]:
    """The folder and platform of a scoped job reference; HttpError 404/422 for anything else."""
    parts = str(ref or '').split('/')
    ws = ctx.current()
    if len(parts) == 2 and parts[0] == 'tiktok' and VID.fullmatch(parts[1]):
        base, folder, platform = ws.tiktok, ws.tiktok / parts[1], 'tiktok'
    elif len(parts) == 3 and parts[0] in ('daily', 'extra') and DAY.fullmatch(parts[1]) and VID.fullmatch(parts[2]):
        base = ws.daily if parts[0] == 'daily' else ws.extra
        folder, platform = base / parts[1] / parts[2], 'youtube'
    else:
        raise HttpError(422, 'unknown job reference')
    try:
        inside = folder.resolve(strict=True).is_relative_to(base.resolve())
    except OSError:
        inside = False
    if not inside or not folder.is_dir():
        raise HttpError(404, 'video not found')
    return folder, platform


def _folders() -> list[Path]:
    ws = ctx.current()
    found = [*ws.daily.glob('*/*'), *ws.extra.glob('*/*'), *ws.tiktok.glob('*')]
    return sorted((f for f in found if f.is_dir() and VID.fullmatch(f.name) and (f / 'state.json').is_file()),
                  key=lambda f: (f.parent.name if f.parent != ws.tiktok else '', f.name), reverse=True)


# ---------------------------------------------------------------- one job's release state
def describe(folder: Path, platform: str) -> dict[str, Any]:
    from studio import preflight, release
    raw = _read(folder / 'state.json')
    st: dict[str, Any] = raw if isinstance(raw, dict) else {}
    raw_stages = st.get('stages')
    stages: dict[str, Any] = raw_stages if isinstance(raw_stages, dict) else {}
    post: dict[str, Any] = next((stages[k] for k in ('upload', 'schedule') if isinstance(stages.get(k), dict)), {})
    raw_up = _read(folder / 'upload.json')
    up: dict[str, Any] = raw_up if isinstance(raw_up, dict) else {}
    video = preflight.upload_file(folder)
    digest = video_hash(video) if video.is_file() else ''
    decision = preflight.decision(folder, platform)
    rec = release.load(folder)
    current = {'platform': platform, 'video_sha256': digest, 'title': str(up.get('title') or ''),
               'text': preflight.posted_text(platform, up), 'account': preflight.destination(platform)}
    outdated = [label for name, label in (('video_sha256', 'the video'), ('title', 'the title'),
                                          ('text', 'the posted text'), ('platform', 'the platform'),
                                          ('account', 'the destination account'))
                if decision.get('decision') == 'approved' and decision.get(name) != current[name]]
    why = str(post.get('wait_reason') or post.get('error') or '')
    posted = (folder / ('tiktok.json' if platform == 'tiktok' else 'published.json')).exists() \
        or rec.get('state') in release.SETTLED
    if posted:
        status = 'posted'
    elif rec.get('state') == 'unknown':
        status = 'unknown'
    elif decision.get('decision') == 'rejected':
        status = 'rejected'
    elif post.get('status') == 'failed' or why.startswith(('release check failed', 'upload refused')):
        status = 'held'
    elif decision.get('decision') == 'approved' and not outdated:
        status = 'approved'                         # the engine picks it up on its next try (its old wait text stays)
    elif preflight.WAITING in why:
        status = 'needs_approval'
    else:
        status = 'in_production'
    revision = hashlib.sha256(json.dumps([current, decision, rec.get('state'), rec.get('fingerprint'),
                                          rec.get('replace_with'), post.get('status'), why], sort_keys=True,
                                         default=str).encode()).hexdigest()[:16]
    return {'ref': ref_of(folder), 'id': folder.name, 'platform': platform, 'label': preflight.LABELS[platform],
            'title': str(st.get('title') or up.get('title') or folder.name), 'status': status,
            'reason': why[:600], 'stage_status': post.get('status') or '',
            'decision': decision.get('decision') or '', 'decision_reason': decision.get('reason') or '',
            'decided_at': decision.get('at') or '', 'approval_outdated': outdated,
            'account': current['account'], 'video_sha256': digest[:12], 'posted_text': current['text'][:300],
            'release': {'state': rec.get('state') or '', 'summary': release.summary(folder),
                        'remote_id': rec.get('remote_id') or '', 'replace_allowed': bool(rec.get('replace_with'))},
            'has_video': video.is_file(), 'revision': revision}


def queue(status: str = '', page: int = 1) -> dict[str, Any]:
    if status and status not in STATUSES:
        raise HttpError(422, 'unknown filter')
    rows = []
    for folder in _folders():
        platform = 'tiktok' if folder.parent == ctx.tiktok() else 'youtube'
        try:
            rows.append(describe(folder, platform))
        except OSError:
            continue                                # a folder that disappears while listed
    counts = {s: sum(r['status'] == s for r in rows) for s in STATUSES}
    chosen = [r for r in rows if not status or r['status'] == status]
    page = max(1, page)
    return {'counts': counts, 'total': len(chosen), 'page': page, 'pages': max(1, -(-len(chosen) // PAGE)),
            'jobs': chosen[(page - 1) * PAGE: page * PAGE]}


# ---------------------------------------------------------------- decisions (authoritative re-check first)
def _fresh(body: dict[str, Any]) -> tuple[Path, str, dict[str, Any]]:
    folder, platform = resolve(body.get('job'))
    now = describe(folder, platform)
    if str(body.get('expected_revision') or '') != now['revision']:
        raise HttpError(409, 'this video changed since you looked at it - check it again', 'stale_revision',
                        details={'current': now})
    return folder, platform, now


def decide(body: dict[str, Any]) -> dict[str, Any]:
    from studio import preflight
    action = body.get('action')
    if action not in ('approve', 'reject', 'revoke'):
        raise HttpError(422, 'action must be approve, reject or revoke')
    folder, platform, now = _fresh(body)
    if now['status'] == 'posted':
        raise HttpError(409, 'already posted - it is never sent again', 'already_posted')
    if action == 'approve':
        try:
            preflight.approve(folder, platform)
        except ValueError as exc:
            raise HttpError(422, str(exc)) from exc
    elif action == 'reject':
        preflight.reject(folder, platform, str(body.get('reason') or ''))
    else:
        preflight.revoke(folder, platform)
    after = describe(folder, platform)
    audit.record(f'release.{action}', job=after['ref'], platform=platform, reason=body.get('reason') or '',
                 fingerprint=after['video_sha256'], before=now['status'], after=after['status'])
    return after


def reconcile(body: dict[str, Any]) -> dict[str, Any]:
    """An upload whose outcome is unknown: the owner found it on the platform (its id), or confirms it is not there."""
    from studio import release
    folder, platform, now = _fresh(body)
    if now['release']['state'] != 'unknown':
        raise HttpError(409, 'this video has no unknown upload to resolve', 'not_unknown')
    found = str(body.get('found') or '').strip()
    if found and not re.fullmatch(r'[A-Za-z0-9_\- :.]{3,80}', found):
        raise HttpError(422, 'the video id or link looks wrong')
    if not found and body.get('none') is not True:
        raise HttpError(422, 'give the video id you found, or confirm that there is none')
    try:
        release.reconcile(folder, found or None, owner_confirmed_absent=not found)
    except release.Blocked as exc:
        raise HttpError(409, str(exc)) from exc
    after = describe(folder, platform)
    audit.record('release.reconcile', job=after['ref'], platform=platform, reason=f'found {found}' if found else 'owner: not uploaded',
                 fingerprint=after['video_sha256'], after=after['status'])
    return after


def replace(body: dict[str, Any]) -> dict[str, Any]:
    """Approve the current export as the replacement of an already released one (the old upload was removed)."""
    from studio import preflight, release
    folder, platform, _ = _fresh(body)
    try:
        release.allow_replacement(folder, preflight.upload_file(folder), str(body.get('reason') or ''))
    except (release.Blocked, ValueError) as exc:
        raise HttpError(409 if isinstance(exc, release.Blocked) else 422, str(exc)) from exc
    after = describe(folder, platform)
    audit.record('release.replace', job=after['ref'], platform=platform, reason=body.get('reason') or '',
                 fingerprint=after['video_sha256'])
    return after
