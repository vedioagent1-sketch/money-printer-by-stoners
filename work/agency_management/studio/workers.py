"""Running a stage step in its own process, and reading back what happened.

The runner never blocks: a worker runs `python -m studio.step <video> <stage>` in the background, and the
step writes reports/<stage>.result.json. The pid lives in state.json, so a restarted runner picks the work up
again instead of starting it twice (this replaces render.lock / .writer_lock).
"""
import importlib
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

from . import legacy
from .config import AGENCY
from .limits import LimitError, is_limit, parse_reset
from .resources import Wait, is_wait
from .state import read_json, write_json

PROCS = {}     # pid -> Popen, for workers started by this runner process


def resolve(spec):
    mod, fn = spec.split(':')
    return getattr(importlib.import_module(mod), fn)


def result_path(video, sid):
    return video.dir / 'reports' / f'{sid}.result.json'


def classify(exc, cfg=None):
    """Turn whatever a step raised into a result dict."""
    from .stages import Hold, Rewind, Skip
    if isinstance(exc, Rewind):               # the step repaired its own hold: run again from an earlier stage
        return {'rewind': exc.to, 'keep': list(exc.keep), 'error': f'REPAIR: {exc}'}
    if isinstance(exc, Hold):                 # quality hold: fail now, visibly, without spending retries
        return {'error': f'HELD: {exc}', 'final': True}
    if isinstance(exc, Wait):
        return {'wait': str(exc)}
    if isinstance(exc, Skip):
        return {'skip': str(exc)}
    if isinstance(exc, LimitError):
        return {'limit': exc.retry_at.isoformat(timespec='minutes') if exc.retry_at else None, 'host': exc.host, 'error': str(exc)}
    text = f'{type(exc).__name__}: {exc}'
    if is_wait(text):
        return {'wait': text[:200]}
    if is_limit(text):
        at = parse_reset(text)
        return {'limit': at.isoformat(timespec='minutes') if at else None, 'host': 'ai', 'error': text[:300]}
    return {'error': text[-1500:], 'trace': traceback.format_exc()[-2500:]}


def run_step(cfg, video, stage, last_error=None):
    """Run a step function here (inside a worker process, or inline for quick checks). Returns a result dict."""
    from .stages import Ctx
    legacy.bind(cfg)
    legacy.CONTEXT.update(video=video.id, stage=stage['id'])
    try:
        note = resolve(stage['step'])(Ctx(cfg, video, stage, last_error))
        return {'ok': True, 'note': str(note or '')[:500]}
    except BaseException as e:   # noqa: BLE001  (a step must never take the runner down)
        if isinstance(e, KeyboardInterrupt):
            raise
        return classify(e, cfg)


def start(cfg, video, stage, last_error=None):
    """Start a worker process for one stage. Returns its pid."""
    rp = result_path(video, stage['id'])
    rp.unlink(missing_ok=True)
    rp.parent.mkdir(parents=True, exist_ok=True)
    log = open(video.dir / 'reports' / f"{stage['id']}.log", 'a', encoding='utf-8')
    env = {**os.environ, 'STUDIO_CONFIG': cfg.path, 'STUDIO_LAST_ERROR': last_error or '', 'PYTHONIOENCODING': 'utf-8'}
    if cfg.get('base_override'):
        env['STUDIO_BASE'] = str(cfg.base)
    py = cfg.get('step_python') or cfg.get('python') or str(legacy.venv_python())
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
    pkg_parent = str(Path(__file__).resolve().parents[1])
    env['PYTHONPATH'] = os.pathsep.join([pkg_parent] + [p for p in env.get('PYTHONPATH', '').split(os.pathsep) if p])
    proc = subprocess.Popen([py, '-m', 'studio.step', str(video.dir), stage['id']], cwd=str(AGENCY), env=env,
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags,
                            start_new_session=sys.platform != 'win32')
    log.close()
    PROCS[proc.pid] = proc
    return proc.pid


def finished(pid):
    """True once the worker process has ended (works after a runner restart too)."""
    p = PROCS.get(pid)
    if p is not None:
        return p.poll() is not None
    from .resources import pid_alive
    return not pid_alive(pid)


def read_result(video, sid):
    return read_json(result_path(video, sid))


class _Pid:
    """kill_tree() wants a Popen; after a restart we only have the pid."""
    def __init__(self, pid):
        self.pid = pid

    def kill(self):
        try:
            os.kill(self.pid, 9)
        except OSError:
            pass

    def wait(self, timeout=None):
        return 0


def kill(pid):
    legacy.kill_tree(PROCS.pop(pid, None) or _Pid(pid))      # platform_paths.kill_tree: the whole process tree


def write_result(video, sid, res):
    write_json(result_path(video, sid), res)
