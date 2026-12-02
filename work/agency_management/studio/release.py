"""Release record per video: what was intended, what the platform confirmed, and whether a retry is safe.

The failure this prevents: the platform accepts an upload, then the connection drops before the factory hears back.
A naive retry sends a second copy. Here the intent (export fingerprint, slot, title) is written BEFORE the platform
action, and an action that ends without a clear answer leaves the record ``unknown`` - which blocks every retry until
the record is reconciled (the original submission is found, or the owner confirms there is none).

States (``release.json`` next to the video):

    intended -> submitted -> scheduled -> public
                    \\-> unknown  (no answer: held until reconciled)

* ``public`` is only set from evidence (a public oEmbed answer), never from a slot time passing.
* Replacing the export (a new render) changes the fingerprint; a record for the old export no longer counts as
  approval for the new one.
* A video that was already released is never sent again as a second copy, even as a new export: the owner first
  removes the old upload and approves the replacement for that exact export (``allow_replacement``).
* An ``unknown`` outcome blocks every export of the video, not only the one that was being sent.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

FILE = 'release.json'
SETTLED = ('submitted', 'scheduled', 'public')


def now() -> str:
    return dt.datetime.now().isoformat(timespec='seconds')


def fingerprint(video: Path, chunk: int = 1 << 20) -> str:
    """SHA-256 of the first and last MiB plus the size: unique per export, fast on multi-GB files."""
    size = video.stat().st_size
    h = hashlib.sha256(str(size).encode())
    with video.open('rb') as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(chunk, size - chunk))
            h.update(f.read(chunk))
    return h.hexdigest()[:32]


def load(folder: Path) -> dict:
    try:
        return json.loads((Path(folder) / FILE).read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return {}


def _save(folder: Path, rec: dict) -> dict:
    path = Path(folder) / FILE
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)
    return rec


def _move(folder: Path, rec: dict, state: str, **fields) -> dict:
    rec.setdefault('history', []).append({'at': now(), 'from': rec.get('state'), 'to': state, **fields})
    rec.update(state=state, **fields)
    return _save(folder, rec)


class Blocked(RuntimeError):
    """A platform action must not run now (already released, or an earlier attempt's outcome is unknown)."""


def intend(folder: Path, video: Path, slot: str, title: str, platform: str = 'youtube') -> dict:
    """Record the intent before any platform action. Raises Blocked when a retry would risk a duplicate."""
    from sections.writing.editorial_v2 import diagnostic_problem
    why = diagnostic_problem(folder)
    if why:
        raise Blocked(why)
    rec = load(folder)
    fp = fingerprint(video)
    if rec.get('state') == 'intended':
        history = rec.get('history') or []
        last = history[-1] if history else {}
        if not last.get('not_sent') and last.get('reconciled') != 'owner confirmed no upload exists':
            rec = unknown(folder, 'previous upload stopped before recording its outcome')
    if rec.get('state') == 'unknown':
        raise Blocked('the last upload attempt ended without an answer - reconcile before any retry')
    if rec.get('state') in SETTLED:
        if rec.get('fingerprint') == fp:
            raise Blocked(f'already {rec["state"]} as {rec.get("remote_id") or "?"} - not sent again')
        if rec.get('replace_with') != fp:
            raise Blocked(f'this video was already released as {rec.get("remote_id") or "?"}; a new export is not sent '
                          'as a second copy - remove the old one on the platform, then approve the replacement: '
                          'python -m studio release <video> --replace "why"')
        rec = {'superseded': rec}            # the owner approved this exact export as the replacement
    rec.update(platform=platform, fingerprint=fp, slot=slot or 'now', title=title, video=str(video))
    return _move(folder, rec, 'intended')


def allow_replacement(folder: Path, video: Path, reason: str) -> dict:
    """The owner's decision that this exact export replaces an already released one (the old upload was removed).
    Bound to the export's fingerprint: rendering again needs a new decision."""
    rec = load(folder)
    if rec.get('state') not in SETTLED:
        raise Blocked('nothing has been released for this video - no replacement to approve')
    if not reason.strip():
        raise ValueError('say why this export replaces the released video')
    fp = fingerprint(video)
    if fp == rec.get('fingerprint'):
        raise Blocked('this is the export that was already released - render the replacement first')
    rec.setdefault('history', []).append({'at': now(), 'replacement_approved': fp, 'reason': reason.strip()[:300]})
    rec.update(replace_with=fp)
    return _save(folder, rec)


def submitted(folder: Path, remote_id: str, scheduled_for: str | None = None) -> dict:
    rec = load(folder)
    return _move(folder, rec, 'scheduled' if scheduled_for else 'submitted', remote_id=remote_id,
                 scheduled_for=scheduled_for or None)


def not_sent(folder: Path, reason: str) -> None:
    """Allow one more attempt after the uploader explicitly stopped before submission."""
    rec = load(folder)
    if rec.get('state') == 'intended':
        _move(folder, rec, 'intended', not_sent=reason)


def unknown(folder: Path, error: str) -> dict:
    return _move(folder, load(folder), 'unknown', error=str(error)[:300])


def oembed_public(remote_id: str, http: Callable[[str], int] | None = None) -> bool:
    """YouTube answers oEmbed only for public (or unlisted) videos: evidence that the video is really out."""
    url = 'https://www.youtube.com/oembed?' + urllib.parse.urlencode({'url': f'https://youtu.be/{remote_id}', 'format': 'json'})
    if http is None:
        def http(u):
            try:
                with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'VideoFactory/1.0'}), timeout=15) as r:
                    return r.status
            except Exception:
                return 0
    return http(url) == 200


def verify_public(folder: Path, http: Callable[[str], int] | None = None) -> dict:
    """Promote submitted/scheduled to public only on evidence. Call after the slot; idempotent."""
    rec = load(folder)
    if rec.get('state') in ('submitted', 'scheduled') and rec.get('remote_id') and oembed_public(rec['remote_id'], http):
        return _move(folder, rec, 'public', verified_at=now())
    return rec


def reconcile(folder: Path, found_remote_id: str | None, owner_confirmed_absent: bool = False) -> dict:
    """Resolve an ``unknown`` record: the original upload was found (keep it), or the owner confirmed nothing went
    out (a retry is allowed). Without either, the record stays blocked."""
    rec = load(folder)
    if rec.get('state') != 'unknown':
        return rec
    if found_remote_id:
        return _move(folder, rec, 'submitted', remote_id=found_remote_id, reconciled='found on the platform')
    if owner_confirmed_absent:
        return _move(folder, rec, 'intended', reconciled='owner confirmed no upload exists')
    raise Blocked('still unknown: find the upload on the platform, or confirm that none exists')


def summary(folder: Path) -> str:
    rec = load(folder)
    if not rec:
        return 'not released'
    return {'intended': 'about to upload', 'submitted': 'uploaded - not yet confirmed public',
            'scheduled': f'scheduled for {rec.get("scheduled_for")} - not yet confirmed public',
            'public': f'public - verified {rec.get("verified_at", "")[:16]}',
            'unknown': 'upload outcome unknown - held for inspection'}.get(rec.get('state'), rec.get('state', '?'))
