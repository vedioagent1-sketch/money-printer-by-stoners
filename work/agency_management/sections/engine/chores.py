"""Read-only daily reports and the optional local dashboard supervisor."""
import datetime as dt
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from typing import Any

from sections.platform.paths import AGENCY


def daily_report(cfg: Any) -> None:
    target = Path(cfg.root) / 'Daily_Report.md'
    now = dt.datetime.now()
    if target.exists() and dt.date.fromtimestamp(target.stat().st_mtime) == now.date():
        return
    lines = [f'# Daily report ({now:%Y-%m-%d %H:%M})', '']
    for offset in (-1, 0, 1):
        date = now.date() + dt.timedelta(days=offset)
        day = cfg.daily / str(date)
        jobs = sorted((day / 'jobs').glob('*.json'))
        lines.append(f'## {date}  ({len(jobs)} jobs)')
        for path in jobs:
            try:
                spec = json.loads(path.read_text(encoding='utf-8-sig'))
                job_id = spec['id']
                video = day / job_id
                released = video / 'published.json'
                if released.is_file():
                    state = 'PUBLISHED ' + json.loads(released.read_text(encoding='utf-8')).get('url', '')
                elif (video / 'FAILED').is_file():
                    state = 'FAILED'
                elif (video / 'upload.json').is_file():
                    state = 'rendered, waiting for its slot'
                else:
                    state = 'queued'
                lines.append(f"- {job_id} {spec.get('format')}: {spec.get('title', '')[:60]} -> {state}")
            except (OSError, ValueError, KeyError, TypeError):
                lines.append(f'- {path.stem}: job could not be read')
        lines.append('')
    log = Path(cfg.legacy_log)
    if log.is_file():
        recent = log.read_text(encoding='utf-8', errors='replace').splitlines()[-400:]
        lines.extend(['## Recent problems', *[f'- {item[:220]}' for item in recent if '_failed' in item or 'error' in item][-10:]])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def dashboard_tick(cfg: Any) -> None:
    port = int(os.environ.get('DASHBOARD_PORT', '8765'))
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=2):
            return
    except OSError:
        pass
    out_path = Path(cfg.root) / '_studio' / 'Dashboard_out.log'
    out_path.parent.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'DETACHED_PROCESS', 0)
    # the dashboard works on exactly this engine's configuration and data (sections/ui/context.py)
    env = {**os.environ, 'FACTORY_DATA': str(cfg.root), 'DASHBOARD_PORT': str(port)}
    if cfg.get('path'):
        env['STUDIO_CONFIG'] = str(cfg['path'])
    with out_path.open('a', encoding='utf-8') as out:
        subprocess.Popen([sys.executable, str(AGENCY / 'dashboard.py')], cwd=AGENCY, env=env,
                         stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         creationflags=flags if sys.platform == 'win32' else 0,
                         start_new_session=sys.platform != 'win32')
