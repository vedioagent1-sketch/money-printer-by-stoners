"""Quality control and repair center (master architecture §7-8, Phase 4).

Evidence is read from the engine's own files and compared with the current export's SHA-256: every report is
``matching``, ``stale`` (it judged another render), ``legacy`` (made before fingerprints), ``missing`` or
``unreadable``. A passed report on an old render is shown as stale, never as approval of the current video.

Repairs delegate to narrow engine operations (studio/runner.py): retry failed/waiting stages, run one finished stage
and everything after it again (re-render, review again …), and re-measure the export (media probe). Technical QC is
part of the render and cannot run alone - that is shown, not faked. The dashboard never edits a report, a hash or a
gate result. One repair per video at a time; each carries the revision the owner saw (409 when stale).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading
from typing import Any

from . import audit, context as ctx, releases
from .http import HttpError

SEVERITIES = ('error', 'hold', 'wait', 'warning')
HEAVY = ('cpu', 'ai')
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _read(path: Path) -> tuple[Any, str]:
    """(data, problem) - problem is '' when the file was read, else missing/unreadable."""
    if not path.exists():
        return None, 'missing'
    try:
        return json.loads(path.read_text(encoding='utf-8-sig')), ''
    except (OSError, ValueError):
        return None, 'unreadable'


def _state(folder: Path) -> dict[str, Any]:
    data, _ = _read(folder / 'state.json')
    return data if isinstance(data, dict) else {}


def _match(recorded: object, current: str) -> str:
    if not recorded:
        return 'legacy'
    return 'matching' if recorded == current else 'stale'


def evidence(folder: Path, platform: str) -> dict[str, Any]:
    from studio import preflight
    video = preflight.upload_file(folder)
    current = releases.video_hash(video) if video.is_file() else ''
    out: dict[str, Any] = {'video_sha256': current, 'has_video': bool(current)}

    probe, why = _read(folder / 'media_probe.json')
    out['probe'] = {'state': why or ('stale' if not current else _match((probe or {}).get('video_sha256'), current)),
                    **({k: probe.get(k) for k in ('duration_s', 'size_bytes', 'width', 'height', 'streams')}
                       if isinstance(probe, dict) else {})}

    qc, why = _read(folder / 'qc.json')
    qc = qc if isinstance(qc, dict) else {}
    out['qc'] = {'state': why or _match(qc.get('video_sha256'), current), 'pass': qc.get('pass'),
                 'fail_reasons': qc.get('fail_reasons') or [], 'integrated_lufs': qc.get('integrated_lufs'),
                 'true_peak': qc.get('true_peak'), 'longest_stale_sec': qc.get('longest_stale_sec')}

    rounds, why = _read(folder / 'review.json')
    if isinstance(rounds, list) and rounds:
        last = rounds[-1] if isinstance(rounds[-1], dict) else {}
        defects = [d for d in last.get('defects') or [] if isinstance(d, dict)]
        out['review'] = {'state': _match(last.get('video_sha256'), current), 'rounds': len(rounds),
                         'opening_ok': last.get('opening_ok'),
                         'defects': {s: sum(d.get('severity') == s for d in defects) for s in ('high', 'medium', 'low')},
                         'notes': [str(d.get('note') or '')[:200] for d in defects if d.get('severity') == 'high'][:10],
                         'history': [{'round': i + 1, 'video_sha256': str((r or {}).get('video_sha256') or '')[:12],
                                      'high': sum(isinstance(d, dict) and d.get('severity') == 'high'
                                                  for d in (r or {}).get('defects') or [])}
                                     for i, r in enumerate(rounds) if isinstance(r, dict)]}
    else:
        out['review'] = {'state': why or ('unreadable' if rounds is not None else 'missing')}

    facts, why = _read(folder / 'factcheck.json')
    claims = [c for c in (facts or {}).get('claims') or [] if isinstance(c, dict)] if isinstance(facts, dict) else []
    out['facts'] = {'state': why or 'present', 'claims': len(claims),
                    'verified': sum(c.get('label') == 'FACT' and c.get('verified') is True for c in claims),
                    'unverified': [str(c.get('claim') or '')[:200] for c in claims
                                   if c.get('label') == 'FACT' and c.get('verified') is not True][:10],
                    'changed': len((facts or {}).get('changed') or []) if isinstance(facts, dict) else 0}

    state = _state(folder)
    raw_checks = state.get('section_checks')
    checks: dict[str, Any] = raw_checks if isinstance(raw_checks, dict) else {}
    out['gates'] = [{'section': section, 'stage': stage, 'status': r.get('status'),
                     'problems': [{'severity': p.get('severity'), 'what': p.get('what'), 'fix_hint': p.get('fix_hint')}
                                  for p in r.get('problems') or [] if isinstance(p, dict)]}
                    for section, stages in checks.items() if isinstance(stages, dict)
                    for stage, r in stages.items() if isinstance(r, dict)]
    out['stages'] = [{'id': s.get('id'), 'status': (state.get('stages') or {}).get(s.get('id'), {}).get('status') or 'pending',
                      'attempts': (state.get('stages') or {}).get(s.get('id'), {}).get('attempts') or 0,
                      'reason': str((state.get('stages') or {}).get(s.get('id'), {}).get('wait_reason')
                                    or (state.get('stages') or {}).get(s.get('id'), {}).get('error') or '')[:300],
                      'needs': s.get('needs') or []}
                     for s in state.get('pipeline') or [] if isinstance(s, dict)]
    return out


def revision(folder: Path) -> str:
    """Changes whenever a stage, a decision, the release record or the export changes."""
    state = _state(folder)
    stages = {k: (v or {}).get('status') for k, v in (state.get('stages') or {}).items() if isinstance(v, dict)}
    video = folder / 'video.mp4'
    try:
        st = video.stat()
        vid = (st.st_size, st.st_mtime_ns)
    except OSError:
        vid = (0, 0)
    platform = 'tiktok' if folder.parent == ctx.tiktok() else 'youtube'
    rel = releases.describe(folder, platform)['revision']
    return hashlib.sha256(json.dumps([stages, vid, rel], sort_keys=True).encode()).hexdigest()[:16]


def repairs(folder: Path, platform: str) -> list[dict[str, Any]]:
    """What the owner can do, with what it touches; unavailable operations say why instead of pretending."""
    from studio import editorial, preflight, release, runner
    state = _state(folder)
    stages = state.get('stages') or {}
    pipeline = [s for s in state.get('pipeline') or [] if isinstance(s, dict) and s.get('id')]
    ids = [s['id'] for s in pipeline]
    running = [i for i in ids if (stages.get(i) or {}).get('status') == 'running']
    rec = release.load(folder)
    posted = (folder / 'published.json').exists() or (folder / 'tiktok.json').exists() or rec.get('state') in release.SETTLED
    blocked = ('a stage is running now' if running else 'already posted' if posted
               else 'upload outcome unknown - reconcile it first' if rec.get('state') == 'unknown' else '')
    stuck = [i for i in ids if (stages.get(i) or {}).get('status') in ('failed', 'waiting')
             or ((stages.get(i) or {}).get('status') == 'pending' and (stages.get(i) or {}).get('retry_at'))]
    ops: list[dict[str, Any]] = [{
        'operation': 'stop', 'label': f'Stop the running step now ({", ".join(running)})' if running else 'Stop the running step now',
        'available': bool(running), 'why_not': '' if running else 'nothing of this video is running',
        'runs': [], 'affects': running, 'invalidates_approval': False, 'heavy': False,
        'note': 'the step is stopped, not retried; afterwards Retry or "Run ... again" decides what runs next'}, {
        'operation': 'retry', 'label': 'Retry the stuck stages', 'available': bool(stuck) and not running,
        'why_not': '' if stuck and not running else ('a stage is running now' if running else 'no failed or waiting stage'),
        'runs': stuck, 'affects': [], 'invalidates_approval': False, 'heavy': False}]
    for i, spec in enumerate(pipeline):
        sid = spec['id']
        if sid in runner.POSTING_STAGES:
            continue
        later = ids[i:]
        render_again = 'render' in later
        ops.append({'operation': 'rerun', 'stage': sid, 'label': f'Run "{sid}" again (and the {len(later) - 1} stages after it)',
                    'available': not blocked, 'why_not': blocked, 'runs': later,
                    'affects': sorted({o for s in pipeline[i:] for o in s.get('outputs') or []}),
                    'invalidates_approval': render_again, 'heavy': any(n in HEAVY for s in pipeline[i:] for n in s.get('needs') or [])})
    video = preflight.upload_file(folder)
    ops.append({'operation': 'reprobe', 'label': 'Measure the current export again (media probe)',
                'available': video.is_file() and 'render' not in running,
                'why_not': '' if video.is_file() and 'render' not in running else
                ('no rendered video' if not video.is_file() else 'the render is running'),
                'runs': [], 'affects': ['media_probe.json'], 'invalidates_approval': False, 'heavy': False,
                'note': 'measures the file only - it does not approve or pass anything'})
    ops.append({'operation': 'technical_qc', 'label': 'Technical QC alone', 'available': False,
                'why_not': 'technical QC runs as part of the render - run "render" again for fresh QC',
                'runs': [], 'affects': [], 'invalidates_approval': False, 'heavy': False})
    setup = editorial.active_plan_requires_hold(ctx.data())
    held = editorial.problems(folder, set(ids)) if setup else []
    ops.append({'operation': 'override', 'label': 'Release an editorial hold for this exact export (Setup channels)',
                'available': bool(held) and video.is_file() and not posted,
                'why_not': '' if held else ('only for Setup channels with an editorial hold' if not setup else 'no editorial hold'),
                'runs': [], 'affects': ['editorial_override.json'], 'invalidates_approval': False, 'heavy': False,
                'note': 'does not pass a failed check - the release check still runs before posting'})
    return ops


def job_detail(body_or_query: dict[str, Any]) -> dict[str, Any]:
    folder, platform = releases.resolve(body_or_query.get('job'))
    from .creative_evidence import summary
    from sections.writing.editorial_exception import review
    editorial_failed = _state(folder).get('stages', {}).get('editorial', {}).get('status') == 'failed'
    return {'ref': releases.ref_of(folder), 'id': folder.name, 'platform': platform, 'revision': revision(folder),
            'evidence': evidence(folder, platform), 'repairs': repairs(folder, platform),
            'release': releases.describe(folder, platform), 'creative': summary(folder),
            'editorial_exception': review(folder) if editorial_failed else {}}


def quality(section: str = '', severity: str = '', platform: str = '') -> dict[str, Any]:
    """Every recorded gate problem across videos, filterable; only persisted results, no checks re-run on read."""
    from sections.base import SECTIONS
    if section and section not in SECTIONS:
        raise HttpError(422, 'unknown section')
    if severity and severity not in SEVERITIES:
        raise HttpError(422, 'unknown severity')
    if platform and platform not in ('youtube', 'tiktok'):
        raise HttpError(422, 'unknown platform')
    rows = []
    for folder in releases._folders():
        plat = 'tiktok' if folder.parent == ctx.tiktok() else 'youtube'
        if platform and plat != platform:
            continue
        state = _state(folder)
        raw_checks = state.get('section_checks')
        checks: dict[str, Any] = raw_checks if isinstance(raw_checks, dict) else {}
        for sec, stages in checks.items():
            if section and sec != section or not isinstance(stages, dict):
                continue
            for stage, r in stages.items():
                for p in (r or {}).get('problems') or []:
                    if isinstance(p, dict) and (not severity or p.get('severity') == severity):
                        rows.append({'ref': releases.ref_of(folder), 'id': folder.name, 'platform': plat,
                                     'title': str(state.get('title') or folder.name), 'section': sec, 'stage': stage,
                                     'severity': p.get('severity'), 'what': p.get('what'), 'fix_hint': p.get('fix_hint')})
    order = {s: i for i, s in enumerate(SEVERITIES)}
    rows.sort(key=lambda r: (order.get(r['severity'], 9), r['id']))
    counts = {s: sum(r['severity'] == s for r in rows) for s in SEVERITIES}
    return {'problems': rows[:500], 'total': len(rows), 'counts': counts}


def repair(body: dict[str, Any]) -> dict[str, Any]:
    """Run one repair through the engine's own operations (one per video at a time, revision-checked)."""
    from studio import editorial, preflight, runner
    from studio.state import Video
    folder, platform = releases.resolve(body.get('job'))
    with _locks_guard:
        lock = _locks.setdefault(str(folder), threading.Lock())
    if not lock.acquire(blocking=False):
        raise HttpError(409, 'another repair of this video is running', 'repair_in_progress', retryable=True)
    try:
        if str(body.get('expected_revision') or '') != revision(folder):
            raise HttpError(409, 'this video changed since you looked at it - check it again', 'stale_revision')
        op, ref = body.get('operation'), releases.ref_of(folder)
        offered = {(o['operation'], o.get('stage')): o for o in repairs(folder, platform)}
        chosen = offered.get((op, body.get('stage') if op == 'rerun' else None))
        if chosen is None:
            raise HttpError(422, 'unknown repair')
        if not chosen['available']:
            raise HttpError(409, f"not possible now: {chosen['why_not']}", 'not_available')
        try:
            if op == 'stop':
                done = runner.stop_running(Video(folder))
            elif op == 'retry':
                done = runner.reset_for_retry(Video(folder))
            elif op == 'rerun':
                done = runner.rerun_from(Video(folder), chosen['stage'])
            elif op == 'reprobe':
                from sections.edit.run import refresh_media_probe
                refresh_media_probe(folder)
                done = ['media_probe.json']
            else:                                            # override
                reason = str(body.get('reason') or '')
                editorial.override(folder, preflight.upload_file(folder), reason)
                done = ['editorial override recorded']
        except runner.RepairRefused as exc:
            raise HttpError(409, str(exc), 'not_available') from exc
        except FileNotFoundError as exc:
            raise HttpError(503, 'FFprobe could not be started - install FFmpeg or correct its path', retryable=True) from exc
        except (ValueError, OSError) as exc:
            raise HttpError(422, str(exc)) from exc
        from studio import interventions
        interventions.record(folder, f'repair_{op}', f"{chosen.get('stage') or ''} {body.get('reason') or ''}".strip(), by='owner (dashboard)')
        audit.record(f'repair.{op}', job=ref, platform=platform, reason=body.get('reason') or '',
                     stage=chosen.get('stage') or '', fingerprint=evidence(folder, platform)['video_sha256'])
        return {'done': done, **job_detail({'job': ref})}
    finally:
        lock.release()


def authorize_script(body: dict[str, Any]) -> dict[str, Any]:
    from sections.writing.editorial_exception import read, review
    from studio import interventions, runner
    from studio.state import Video, write_json
    folder, platform = releases.resolve(body.get('job'))
    with _locks_guard:
        lock = _locks.setdefault(str(folder), threading.Lock())
    with lock:
        state = read(folder, 'state.json')
        current = review(folder)
        if (state.get('stages', {}).get('editorial', {}).get('status') != 'failed' or
                not current or current['blocked'] or body.get('authorized') is not True or
                any(body.get(k) != current[k] for k in ('review_hash', 'script_hash'))):
            raise HttpError(409, 'Script, review or mandatory gates do not permit this sign-off.')
        reason = audit.clean(body.get('reason'))
        if not reason:
            raise HttpError(422, 'Enter the reason for this exception.')
        ref = releases.ref_of(folder)
        record = {**current, 'reason': reason, 'by': 'owner (dashboard)'}
        previous = read(folder, 'editorial_override.json')
        interventions.record(folder, 'editorial_override', current['script_hash'] + ' ' + reason, by=record['by'])
        audit.record('editorial.override', job=ref, platform=platform, fingerprint=current['script_hash'], reason=reason)
        write_json(folder / 'editorial_override.json', {**previous, 'script_authorization': record})
        runner.reset_for_retry(Video(folder))
        return {'decision': 'OWNER_OVERRIDE', 'script_hash': current['script_hash']}
