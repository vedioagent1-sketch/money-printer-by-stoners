"""Last check before anything leaves this machine (YouTube upload, TikTok post).

Order, for every publishing path and in both posting modes ('auto' and 'each', studio/platforms.py):

1. Emergency stop: while it is on, nothing is published (it overrides both modes).
2. The owner's rejection of the video for this platform.
3. The section gates on the final export (edit, review, facts, publish/tiktok) plus the release evidence: technical QC
   and the last visual review must carry the SHA-256 of the exact file that is sent, the fact check must exist when
   the pipeline has one, and the AI disclosure must be on. An owner approval never releases a failed check.
4. Mode 'each': the owner's approval of this exact release - video SHA-256, title, posted text, platform and
   destination account. Any change to one of them invalidates the approval.
5. A release ticket is written. The low-level posting code (youtube_upload.py, tiktok_schedule.py, tiktok_post.py)
   refuses to act without a fresh ticket that matches the release in the folder (``guard``), so running a posting
   script by hand cannot skip these checks. Duplicate protection (studio/release.py) runs after this check.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path

GATES = {'youtube': ('edit', 'review', 'facts', 'publish'), 'tiktok': ('edit', 'review', 'facts', 'tiktok')}
LABELS = {'youtube': 'YouTube', 'tiktok': 'TikTok'}
APPROVAL = 'approval.json'
TICKET = 'release_ticket.json'
STOP = 'PUBLISHING_STOPPED'
TICKET_MINUTES = 60
WAITING = 'waiting for your approval'
AGENCY = Path(__file__).resolve().parents[1]


class Refused(RuntimeError):
    """The low-level posting code may not act: nothing was sent."""


# ---------------------------------------------------------------- small helpers
def _now() -> str:
    return dt.datetime.now().isoformat(timespec='seconds')


def _sha256(video: Path) -> str:
    with video.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def _platform(platform: str) -> str:
    if platform not in GATES:
        raise ValueError(f'unknown platform {platform}')
    return platform


# ---------------------------------------------------------------- emergency stop
def stop_file(cfg) -> Path:
    return Path(cfg.root) / '_studio' / STOP


def stopped(cfg) -> dict | None:
    """The emergency stop record while publishing is stopped, else None."""
    f = stop_file(cfg)
    return (_read(f) or {'reason': ''}) if f.exists() else None


def stop(cfg, reason: str = '') -> dict:
    f = stop_file(cfg)
    f.parent.mkdir(parents=True, exist_ok=True)
    rec = {'at': _now(), 'reason': reason.strip()[:300]}
    _write(f, rec)
    return rec


def resume(cfg) -> None:
    stop_file(cfg).unlink(missing_ok=True)


def _stop_reason(rec: dict) -> str:
    why = f" ({rec['reason']})" if rec.get('reason') else ''
    return f'publishing is stopped (emergency stop{why}) - nothing is posted until you resume publishing'


# ---------------------------------------------------------------- what exactly would be released
def destination(platform: str) -> str:
    """The configured destination account (config.local.json, or FACTORY_LOCAL_CONFIG for tests)."""
    local = _read(Path(os.environ.get('FACTORY_LOCAL_CONFIG') or AGENCY / 'config.local.json'))
    value = local.get('youtube_channel_id' if platform == 'youtube' else 'tiktok_handle')
    return str(value or '').strip()


def posted_text(platform: str, upload: dict) -> str:
    """The text the platform receives: YouTube's description; TikTok's caption (tiktok_schedule.post_text)."""
    if platform == 'tiktok':
        text = upload.get('caption') or upload.get('description') or ''
        return str(text).replace('| KI-Stimme', '').strip()
    return str(upload.get('description') or '')


def upload_file(folder: Path) -> Path:
    up = _read(folder / 'upload.json')
    return Path(str(up.get('file') or folder / 'video.mp4'))


def _package(up: dict) -> str:
    data = {'upload': up}
    if up.get('thumbnail') and up.get('format') != 'short':
        data['thumbnail_sha256'] = _sha256(Path(up['thumbnail']))
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def binding(folder: Path, platform: str) -> dict:
    """Everything an approval is bound to. Raises ValueError when there is no rendered video."""
    _platform(platform)
    up = _read(folder / 'upload.json')
    video = Path(str(up.get('file') or folder / 'video.mp4'))
    if not video.is_file():
        raise ValueError('this video has not been rendered yet')
    return {'platform': platform, 'video_sha256': _sha256(video), 'title': str(up.get('title') or ''),
            'text': posted_text(platform, up), 'account': destination(platform), 'package_sha256': _package(up)}


# ---------------------------------------------------------------- owner decisions
def _decisions(folder: Path) -> dict:
    return _read(folder / APPROVAL)


def _decide(folder: Path, platform: str, rec: dict | None) -> None:
    data = _decisions(folder)
    if rec is None:
        data.pop(platform, None)
    else:
        data[platform] = rec
    if data:
        _write(folder / APPROVAL, data)
    else:
        (folder / APPROVAL).unlink(missing_ok=True)


def approve(folder: Path, platform: str) -> dict:
    """The owner approves posting this exact release (video, title, text, platform, account)."""
    from sections.writing.editorial_v2 import diagnostic_problem
    why = diagnostic_problem(folder)
    if why:
        raise ValueError(why)
    rec = {'decision': 'approved', **binding(folder, _platform(platform)), 'at': _now()}
    _decide(folder, platform, rec)
    return rec


def reject(folder: Path, platform: str, reason: str = '') -> dict:
    """The owner rejects the video for this platform: it is not posted in either mode until the rejection is revoked."""
    rec = {'decision': 'rejected', 'platform': _platform(platform), 'reason': reason.strip()[:300], 'at': _now()}
    _decide(folder, platform, rec)
    return rec


def revoke(folder: Path, platform: str) -> bool:
    """Withdraw the owner's approval or rejection. True when there was one."""
    had = _platform(platform) in _decisions(folder)
    _decide(folder, platform, None)
    return had


def decision(folder: Path, platform: str) -> dict:
    rec = _decisions(folder).get(platform)
    return rec if isinstance(rec, dict) else {}


def rejected(folder: Path, platform: str) -> str | None:
    rec = decision(folder, platform)
    if rec.get('decision') != 'rejected':
        return None
    return f"you rejected this video for {LABELS[platform]}" + (f": {rec['reason']}" if rec.get('reason') else '') + \
        ' - revoke the rejection to release it'


def approval_problem(folder: Path, platform: str) -> str | None:
    """None when the owner's approval matches the release in the folder now, else why it does not count."""
    rec = decision(folder, platform)
    if rec.get('decision') != 'approved':
        return f'{WAITING} of this exact video on {LABELS[platform]}'
    try:
        now = binding(folder, platform)
    except (OSError, ValueError) as exc:
        return str(exc)
    changed = [label for name, label in (('video_sha256', 'the video'), ('title', 'the title'), ('text', 'the posted text'),
                                        ('platform', 'the platform'), ('account', 'the destination account'))
               if rec.get(name) != now[name]]
    if not changed and rec.get('package_sha256') != now['package_sha256']:
        changed.append('the upload package')
    if changed:
        return f'{WAITING} again: {", ".join(changed)} changed since you approved it'
    return None


def approved(folder: Path, platform: str) -> bool:
    return approval_problem(folder, platform) is None


def create_only_reason(folder: Path) -> str | None:
    """Resolve current order intent for a main video, chapter Short, or copy."""
    jobs = folder.parent / 'jobs'
    order = jobs / f'{folder.name}.json'
    state = _read(folder / 'state.json')
    source = state.get('src')
    def check(path, required=False):
        seen = set()
        while True:
            path = path.resolve()
            job = _read(path)
            if path in seen or (not job and (required or path.exists())):
                return 'posting intent cannot be verified from the order'
            seen.add(path)
            if job.get('post') is False:
                return 'create only: this order stays here for download'
            parent = job.get('parent')
            if parent is None:
                return None
            if not isinstance(parent, str) or Path(parent).name != parent or parent in {'.', '..', ''}:
                return 'posting intent cannot be verified from the parent order'
            path, required = path.with_name(f'{parent}.json'), True
    return check(order, bool(state.get('extra'))) or (check(Path(source), True) if source else None)


def _policy(cfg, folder: Path, platform: str) -> str | None:
    if (rec := stopped(cfg)) is not None:
        return _stop_reason(rec)
    if (why := rejected(folder, platform)) or (why := create_only_reason(folder)):
        return why
    active = Path(cfg.root) / 'onboarding' / 'active.json'
    if active.exists() and not _read(active).get('key'):
        return 'the current launch plan cannot be verified'
    if not cfg.on('publish' if platform == 'youtube' else 'tiktok_post'):
        return f'{LABELS[platform]} posting is paused or the current plan is not launched'
    return None


# ---------------------------------------------------------------- the checks
def _evidence(folder: Path, platform: str, stages: set[str]) -> list[str]:
    """Release evidence beyond the gates: reports bound to the exact file that is sent."""
    found = []
    video = upload_file(folder)
    if not video.is_file():
        return ['release: the video file to upload is missing']
    try:
        if video.resolve() != (folder / 'video.mp4').resolve():
            found.append('release: the upload file is not the checked video.mp4 of this folder')
    except OSError:
        found.append('release: the upload file cannot be read')
    digest = _sha256(video)
    up = _read(folder / 'upload.json')
    if up.get('ai_disclosure') is not True:
        found.append(f'release: the AI disclosure is not on for {LABELS[platform]}')
    qc = _read(folder / 'qc.json')
    if not qc:
        found.append('technical QC: no report for this video')
    elif qc.get('pass') is not True:
        found.append('technical QC: the video did not pass')
    elif not qc.get('video_sha256'):
        found.append('technical QC: the report has no video fingerprint (made before fingerprints) - render again')
    elif qc['video_sha256'] != digest:
        found.append('technical QC: the report belongs to another render of this video')
    if 'review' in stages or (folder / 'review.json').exists():
        try:
            rounds = json.loads((folder / 'review.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            rounds = None
        last = rounds[-1] if isinstance(rounds, list) and rounds and isinstance(rounds[-1], dict) else None
        if last is None:
            found.append('visual review: no review of this video')
        elif not last.get('video_sha256'):
            found.append('visual review: the last round has no video fingerprint (made before fingerprints) - review again')
        elif last['video_sha256'] != digest:
            found.append('visual review: the last round judged another render of this video')
    from sections.review import creative_v2         # documentary_v2: a current creative PASS for these exact bytes
    found += creative_v2.release_problems(folder, digest)
    from sections.pictures import provenance        # every picture of this export: verified, compatible licence
    found += [f'pictures: {p.what}' for p in provenance.problems(folder, digest) if p.severity != 'warning']
    if 'factcheck' in stages and not (folder / 'factcheck.json').is_file():
        found.append('fact check: no fact report for this video')
    return found


def problems(folder: Path, platform: str, stages: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Everything that blocks release, in plain words ([] = the checks allow it)."""
    from sections.base import CheckContext, evaluate
    if (folder / 'video.mp4').is_file() and not (folder / 'media_probe.json').is_file():
        from sections.edit.run import refresh_media_probe
        refresh_media_probe(folder)               # raises when FFprobe is missing or the MP4 cannot be read
    found = []
    for section in GATES[_platform(platform)]:
        result = evaluate(section, CheckContext(folder))
        found += [f'{section}: {p.what}' for p in result.problems if p.severity != 'warning']
    return found + _evidence(folder, platform, set(stages))


def require(folder: Path, platform: str, cfg=None, stages=frozenset()) -> None:
    """Raise Wait (stopped, rejected, FFprobe missing, waiting for approval) or Hold (a check failed / unreadable
    export); return - after writing the release ticket - when it may go out. Without cfg only the checks run."""
    from sections.engine.context import Hold
    from studio.resources import Wait
    if cfg is not None and (why := _policy(cfg, folder, platform)):
        raise Wait(why)
    if (why := rejected(folder, platform)) or (why := create_only_reason(folder)):
        raise Wait(why)
    try:
        found = problems(folder, platform, stages)
    except FileNotFoundError as exc:
        raise Wait('FFprobe could not be started - install FFmpeg with FFprobe or correct its path') from exc
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise Hold(f'release check: video.mp4 cannot be measured ({str(exc)[:160]}) - render it again') from exc
    if found:
        raise Hold('release check failed - nothing was sent: ' + '; '.join(found)[:900])
    if cfg is not None:
        from studio import platforms
        if platforms.load(cfg)[platform]['approve'] != 'auto' and (why := approval_problem(folder, platform)):
            raise Wait(f'{why} - it passed every check (dashboard: Approve, or python -m studio release '
                       f'{folder.name} --approve)')
    if cfg is None:
        return                       # checks without live policy never mint a ticket
    tickets = _read(folder / TICKET)
    tickets[platform] = {**binding(folder, platform), 'at': _now(),
                         'config_path': str(cfg.path), 'config_base': str(cfg.base), 'root': str(cfg.root), 'stages': sorted(stages),
                         'approved': approval_problem(folder, platform) is None}
    _write(folder / TICKET, tickets)


def guard(folder: Path, platform: str) -> dict:
    """For the code that talks to the platform: raise Refused unless the release check passed for exactly this
    release within the last hour, publishing is not stopped and the owner has not rejected it."""
    folder = Path(folder)
    ticket = _read(folder / TICKET).get(platform)
    if not isinstance(ticket, dict):
        raise Refused(f'release guard refused: no release check passed for this video on {LABELS.get(platform, platform)} '
                      '- post it through the factory (python -m studio), not by hand')
    try:
        at = dt.datetime.fromisoformat(str(ticket.get('at')))
    except ValueError:
        at = dt.datetime.min
    if at.tzinfo is not None or not dt.timedelta() <= dt.datetime.now() - at <= dt.timedelta(minutes=TICKET_MINUTES):
        raise Refused('release guard refused: the release check is older than an hour - run it again')
    try:
        now = binding(folder, platform)
    except (OSError, ValueError) as exc:
        raise Refused(f'release guard refused: {exc}') from exc
    changed = [k for k in ('video_sha256', 'title', 'text', 'platform', 'account', 'package_sha256') if ticket.get(k) != now[k]]
    if changed:
        raise Refused(f'release guard refused: {", ".join(changed[:1])} changed after the release check')

    from studio import config, platforms
    try:
        if not all(ticket.get(k) for k in ('config_path', 'config_base', 'root')):
            raise ValueError('old release check - run it again')
        cfg = config.load(ticket['config_path'], base=ticket['config_base'])
        if str(cfg.root) != ticket['root']:
            raise ValueError('the factory data location changed')
        why = _policy(cfg, folder, platform)
        if not why and (ticket.get('approved') or platforms.load(cfg)[platform]['approve'] != 'auto'):
            why = approval_problem(folder, platform)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise Refused(f'release guard refused: cannot verify current posting policy ({exc})') from exc
    if why:
        raise Refused(f'release guard refused: {why}')
    return ticket


def guard_prepared(spec_path, platform: str, spec: dict, *, account: str | None = None, final: bool = False) -> None:
    """Check current owner policy and the package that this uploader actually prepared."""
    path = Path(spec_path)
    ticket = _read(path.parent / TICKET).get(platform)
    if final and isinstance(ticket, dict):
        try:
            found = problems(path.parent, platform, ticket.get('stages') or [])
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise Refused(f'release guard refused: cannot recheck the release evidence ({exc})') from exc
        if found:
            raise Refused('release guard refused: ' + '; '.join(found)[:900])
    # Read current mutable policy after the slower evidence check.
    verified_ticket = guard(path.parent, platform)
    if ticket != verified_ticket:
        raise Refused('release guard refused: the release ticket changed during the check')
    ticket = verified_ticket
    try:
        digest = _package(spec)
    except (OSError, ValueError) as exc:
        raise Refused(f'release guard refused: the prepared upload package cannot be measured ({exc})') from exc
    if path.name != 'upload.json' or digest != ticket.get('package_sha256'):
        raise Refused('release guard refused: the prepared upload package changed')
    if account is not None and (not account or account != ticket.get('account')):
        raise Refused('release guard refused: the prepared destination is not the checked account')
