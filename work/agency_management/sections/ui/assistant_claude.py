"""Assistant > Ask Claude: the owner talks to Claude Code about the factory and the channel, and Claude can do the work
in this installation (order a comic story, change a style, explain a hold, repair a stage). It runs headless
(`claude -p`) in permission mode "auto" - the same safety classifier as an interactive session - in the project
folder, with one ongoing session (--resume), so it remembers the conversation. The local Assistant (no AI) stays as
it was; this is the optional second half of the page.

Files: <data>/_studio/assistant_claude.json (messages, session, running pid), assistant_claude.log (stream-json).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from sections.ui.http import HttpError

PROJECT = Path(__file__).resolve().parents[4]
_LOCK = threading.Lock()
SYSTEM = (f'You are the assistant of Money Printer by Stoners, this faceless-video factory ({PROJECT}). The owner is not technical: answer in '
          'short, plain sentences, no code. The factory runs on its engine (work/agency_management/studio, '
          'pipeline.json); comic story videos use the profile comic_story_v1 (studio/stages_comic.py, '
          'work/comic/PLAYBOOK.md). To order a comic story video use '
          '`python -m studio order "<topic>" 1 --profile comic_story_v1` from work/agency_management, or the '
          'dashboard Special orders page. Video folders: outputs/Daily/<date>/<id>/ (state.json says what happened). '
          'Never upload or post anything yourself, never change platform/approval settings, never use paid APIs, '
          'never change CPU or system settings. Say what you changed.')


def _data() -> Path:
    from sections.ui import context
    return Path(context.data())


def _files() -> tuple[Path, Path]:
    d = _data() / '_studio'
    d.mkdir(parents=True, exist_ok=True)
    return d / 'assistant_claude.json', d / 'assistant_claude.log'


def _read(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _write(p: Path, data: Any) -> None:
    tmp = p.with_suffix(p.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
    tmp.replace(p)


def _alive(pid: Any) -> bool:
    """Is the Claude process of this chat still running? Linux, Mac and Windows (on Windows os.kill(pid, 0) would
    send Ctrl+C instead of checking, so it asks tasklist)."""
    try:
        pid = int(pid)
    except (ValueError, TypeError):
        return False
    try:
        if sys.platform == 'win32':
            out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH', '/FO', 'CSV'], capture_output=True,
                                 text=True, timeout=10).stdout
            return 'claude' in out.lower()
        os.kill(pid, 0)
        cmdline = Path(f'/proc/{pid}/cmdline')
        if cmdline.exists():                       # Linux: make sure the pid was not reused by another program
            return 'claude' in cmdline.read_bytes().decode(errors='ignore')
        out = subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True, timeout=10).stdout
        return 'claude' in out
    except (OSError, subprocess.SubprocessError):
        return False


def _short(x: str, n: int) -> str:
    x = ' '.join(str(x).split())
    return x if len(x) <= n else x[:n - 1] + '…'


def _events(log: Path) -> tuple[list[str], dict[str, Any]]:
    lines: list[str] = []
    result: dict[str, Any] = {}
    try:
        raw = log.read_text(encoding='utf-8', errors='ignore').splitlines()[-1500:]
    except OSError:
        return [], {}
    for r in raw:
        try:
            e = json.loads(r)
        except ValueError:
            continue
        if e.get('type') == 'assistant':
            for part in (e.get('message') or {}).get('content', []):
                if part.get('type') == 'tool_use':
                    inp = part.get('input') or {}
                    lines.append(_short(f"{part.get('name')}: {inp.get('description') or inp.get('query') or inp.get('file_path') or ''}", 120))
                elif part.get('type') == 'text' and part.get('text', '').strip():
                    lines.append(_short(part['text'], 160))
        elif e.get('type') == 'result':
            result = {'text': e.get('result', ''), 'error': bool(e.get('is_error')), 'session': e.get('session_id', '')}
    return lines, result


def chat() -> dict[str, Any]:
    state_f, log = _files()
    st = _read(state_f, {'messages': []})
    running = _alive(st.get('pid'))
    lines, result = _events(log)
    if not running and st.get('pid') and result:              # the answer finished: keep it once
        st['messages'].append({'who': 'claude', 'text': result.get('text') or '(no answer)', 'error': result.get('error'),
                               'at': dt.datetime.now().isoformat(timespec='seconds')})
        if result.get('session') and not result.get('error'):
            st['session'] = result['session']
        st['pid'] = None
        _write(state_f, st)
    return {'messages': st['messages'][-40:], 'thinking': running, 'working': lines[-3:] if running else []}


def say(body: dict[str, Any]) -> dict[str, Any]:
    text = str(body.get('text') or '').strip()
    if not 1 <= len(text) <= 4000:
        raise HttpError(422, 'write a message (up to 4000 characters)')
    claude = shutil.which('claude') or str(Path.home() / '.local' / 'bin' / 'claude')
    with _LOCK:
        state_f, log = _files()
        st = _read(state_f, {'messages': []})
        if _alive(st.get('pid')):
            raise HttpError(409, 'Claude is still answering the last message')
        st['messages'].append({'who': 'me', 'text': text, 'at': dt.datetime.now().isoformat(timespec='seconds')})
        args = [claude, '-p', text, '--permission-mode', 'auto', '--output-format', 'stream-json', '--verbose',
                '--append-system-prompt', SYSTEM] + (['--resume', st['session']] if st.get('session') else [])
        env = {k: v for k, v in os.environ.items() if not k.startswith(('ANTHROPIC_API_KEY', 'OPENAI_'))}
        with log.open('w') as out:
            p = subprocess.Popen(args, cwd=str(PROJECT), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 start_new_session=True, env=env)
        st['pid'] = p.pid
        _write(state_f, st)
    return chat()


def clear() -> dict[str, Any]:
    state_f, _ = _files()
    st = _read(state_f, {'messages': []})
    if _alive(st.get('pid')):
        raise HttpError(409, 'Claude is still answering')
    _write(state_f, {'messages': []})
    return chat()
