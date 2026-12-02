"""Engine control, effective configuration and decision history (master architecture §11, Phase 6).

Engine state comes from the engine's own files: ``runner.lock`` (its pid; a dead pid means it stopped without
cleaning up), ``runner_heartbeat`` (last tick) and ``ENGINE_PAUSED`` (the owner's pause, honoured by
``studio.runner`` before every new stage). Start launches the one fixed command ``python -m studio run`` with this
dashboard's configuration, and only when no engine runs; it keeps running when the browser or the dashboard closes.
There is no "kill": pausing lets running work finish. The emergency publishing stop is separate (studio.preflight).

The configuration view shows the effective settings with every key, token and password removed.
The history merges the dashboard journal (sections/ui/audit.py) with each video's release record history; the
journal only exists since Phase 4 of the redesign, which the view says instead of inventing older events.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from . import audit, context as ctx
from .http import HttpError

AGENCY = Path(__file__).resolve().parents[2]
SECRET_WORDS = ('key', 'token', 'secret', 'password', 'passwd', 'cookie', 'session', 'api')


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8').strip()
    except OSError:
        return ''


def status() -> dict[str, Any]:
    from studio import runner
    from .process_scan import pid_alive
    ws = ctx.current()
    pid_text = _read_text(ws.studio_dir / 'runner.lock')
    pid = int(pid_text) if pid_text.isdigit() else None
    alive = bool(pid) and pid_alive(pid)
    paused_file = ws.studio_dir / runner.PAUSE_FILE
    paused = None
    if paused_file.exists():
        try:
            paused = json.loads(paused_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            paused = {'at': '', 'reason': ''}
    state = 'running' if alive else 'crashed' if pid else 'stopped'
    running_stages = []
    for st_file in [*ws.daily.glob('*/*/state.json'), *ws.extra.glob('*/*/state.json'), *ws.tiktok.glob('*/state.json')]:
        try:
            st = json.loads(st_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for sid, cur in (st.get('stages') or {}).items():
            if isinstance(cur, dict) and cur.get('status') == 'running':
                running_stages.append({'video': st_file.parent.name, 'stage': sid, 'since': cur.get('started') or ''})
    return {'state': state, 'pid': pid if alive else None, 'paused': paused, 'last_tick': _read_text(ws.studio_dir / runner.HEARTBEAT_FILE),
            'running_stages': running_stages, 'config': str(ws.config_path), 'shadow': ws.shadow,
            'note': ('The engine stopped without cleaning up (its lock names a process that is gone). Start it again; '
                     'stages that were running are retried.' if state == 'crashed' else '')}


def control(body: dict[str, Any]) -> dict[str, Any]:
    from studio import runner
    action = body.get('action')
    ws = ctx.current()
    now = status()
    if action == 'pause':
        ws.studio_dir.mkdir(parents=True, exist_ok=True)
        (ws.studio_dir / runner.PAUSE_FILE).write_text(json.dumps({'at': dt.datetime.now().isoformat(timespec='seconds'),
                                                                    'reason': audit.clean(body.get('reason') or '')}))
    elif action == 'resume':
        (ws.studio_dir / runner.PAUSE_FILE).unlink(missing_ok=True)
    elif action == 'start':
        if now['state'] == 'running':
            raise HttpError(409, f"the engine is already running (pid {now['pid']})", 'engine_running')
        ws.studio_dir.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, 'STUDIO_CONFIG': str(ws.config_path)}
        if os.environ.get('FACTORY_DATA'):
            env['FACTORY_DATA'] = os.environ['FACTORY_DATA']
        with (ws.studio_dir / 'engine_out.log').open('a', encoding='utf-8') as out:
            subprocess.Popen([sys.executable, '-m', 'studio', 'run', '--config', str(ws.config_path)], cwd=AGENCY, env=env,
                             stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=sys.platform != 'win32',
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0)
    else:
        raise HttpError(422, 'action must be start, pause or resume')
    audit.record(f'engine.{action}', reason=body.get('reason') or '', before=now['state'])
    return status()


def _redact(value: Any, key: str = '') -> Any:
    if isinstance(value, dict):
        return {k: _redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, key) for v in value]
    if any(word in key.lower() for word in SECRET_WORDS):
        return 'set' if value else 'not set'
    if isinstance(value, Path):
        return str(value)
    return value


def config_view() -> dict[str, Any]:
    from sections.common import settings
    from studio import platforms
    ws = ctx.current()
    cfg = ctx.config()
    shown = {k: cfg.get(k) for k in ('root', 'tiktok_root', 'reserve_root', 'switches', 'pipelines', 'write_hour',
                                     'tick_seconds', 'retry_backoff_minutes', 'max_extra_posts', 'tiktok_flag')}
    local_path = Path(os.environ.get('FACTORY_LOCAL_CONFIG') or AGENCY / 'config.local.json')
    try:
        local = json.loads(local_path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        local = {}
    channel = str(local.get('youtube_channel_id') or '')
    return {'config_file': str(ws.config_path), 'revision': ws.revision, 'shadow': ws.shadow,
            'studio': _redact(shown), 'platforms': platforms.load(cfg),
            'settings': _redact({k: v for k, v in settings().items()}),
            'accounts': {'youtube_channel': f'{channel[:4]}…{channel[-4:]}' if len(channel) > 10 else ('set' if channel else 'not set'),
                         'tiktok_handle': str(local.get('tiktok_handle') or '') or 'not set'}}


def history(action: str = '', limit: int = 200) -> dict[str, Any]:
    """The owner's actions (journal) and every video's release events (release.json), newest first."""
    from . import releases
    events = [{**e, 'source': 'dashboard journal'} for e in audit.read(limit=limit, action=action)]
    if not action or action.startswith('release'):
        for folder in releases._folders():
            try:
                rec = json.loads((folder / 'release.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            for h in rec.get('history') or []:
                if isinstance(h, dict):
                    events.append({'at': h.get('at', ''), 'action': f"release.record.{h.get('to') or 'replacement approved'}",
                                   'job': releases.ref_of(folder), 'platform': rec.get('platform', ''),
                                   'reason': audit.clean(h.get('error') or h.get('reason') or h.get('reconciled') or ''),
                                   'fingerprint': str(rec.get('fingerprint') or '')[:16], 'source': 'release record'})
    events.sort(key=lambda e: str(e.get('at') or ''), reverse=True)
    journal = audit.read(limit=1_000_000)
    return {'events': events[:limit], 'total': len(events),
            'journal_since': journal[-1]['at'] if journal else None,
            'coverage': 'Dashboard actions are journalled since the redesign (Phase 4). Earlier decisions exist only as '
                        'their current files (approval.json, platforms.json, PUBLISHING_STOPPED); upload events come '
                        'from each video\'s release record.'}


def render_profile() -> dict[str, Any]:
    """Rendering profile for scene91 episodes: the owner's choice, the live HMA operating prerequisite (verified on
    every request), the last runs, owner instructions and tmpfs scratch hygiene."""
    from studio.scene91 import production
    ws = ctx.current()
    out: dict[str, Any] = dict(production.status(ws.studio_dir))
    out['scratch'] = production.scratch_report()
    return out


def select_render_profile(body: dict[str, Any]) -> dict[str, Any]:
    from studio.scene91 import production
    profile = body.get('profile')
    if profile not in production.CHOICES:
        raise HttpError(422, f"profile must be one of {', '.join(sorted(production.CHOICES))}")
    ws = ctx.current()
    before = production.settings(ws.studio_dir)['profile']
    production.select(ws.studio_dir, profile, audit.clean(body.get('reason') or ''))
    audit.record('render.profile', reason=body.get('reason') or '', before=before, after=profile)
    return render_profile()
