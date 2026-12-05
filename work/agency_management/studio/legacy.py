"""Load the legacy entry points with the paths for the current studio invocation."""
from contextvars import ContextVar
from functools import wraps
import importlib
import time
from pathlib import Path, PureWindowsPath

from sections.platform.paths import AGENCY, HELPERS, PROJECT, add_import_paths  # noqa: F401 - AGENCY: legacy.AGENCY
from .state import append_jsonl
from sections.platform.runtime import Paths, using_paths

MAKE_VIDEO = HELPERS / 'make_video.py'
_cfg = ContextVar('legacy_config', default=None)
_bound = ContextVar('legacy_modules', default=None)
CONTEXT = {'video': None, 'stage': None}     # usage log labels
_path = add_import_paths  # backwards-compatible helper bootstrap


def bind(cfg):
    if _cfg.get() is not cfg:
        _cfg.set(cfg)
        _bound.set({})
    Path(cfg.legacy_log).parent.mkdir(parents=True, exist_ok=True)


class _BoundLegacy:
    _fields = {'DAILY': 'daily', 'EXTRA': 'extra', 'RESERVE': 'reserve', 'TT': 'tiktok',
               'JOBS': 'jobs', 'POSTED': 'posted', 'LOG': 'log', 'ACTIVITY': 'activity'}

    def __init__(self, module, paths):
        self.module, self.paths = module, paths

    def __getattr__(self, name):
        if name in self._fields:
            return getattr(self.paths, self._fields[name])
        target = getattr(self.module, name)
        if not callable(target):
            return target

        @wraps(target)
        def call(*args, **kwargs):
            with using_paths(self.paths):
                return target(*args, **kwargs)
        return call


def _load(name):
    add_import_paths()
    module = importlib.import_module(name)
    cfg, bound = _cfg.get(), _bound.get()
    if cfg is None or bound is None or name not in ('daily_writer', 'tiktok_de', 'tiktok_schedule'):
        return module
    if name not in bound:
        paths = Paths(Path(cfg.daily), Path(cfg.extra), Path(cfg.reserve_root), Path(cfg.tiktok_root), Path(cfg.legacy_log))
        bound[name] = _BoundLegacy(module, paths)
    return bound[name]


def daily_writer():
    return _load('daily_writer')


def tiktok_de():
    return _load('tiktok_de')


def tiktok_schedule():
    tiktok_de()
    return _load('tiktok_schedule')


def adb():
    return _load('adb_ui')


def make_video():
    return _load('make_video')


def kill_tree(proc):
    add_import_paths()
    from platform_paths import kill_tree as k
    return k(proc)


def venv_python():
    add_import_paths()
    from platform_paths import venv_python as v
    return v(PROJECT / 'work' / 'comic_pipeline' / '.venv')


# ---- usage log: every claude/codex call made through the old modules ----
def ai_call_info(cmd):
    if not isinstance(cmd, (list, tuple)) or not cmd:
        return None
    host = PureWindowsPath(str(cmd[0])).stem.lower()
    if host not in ('claude', 'codex'):
        return None
    args = [str(a) for a in cmd]
    model = effort = None
    for i, a in enumerate(args[:-1]):
        if a in ('--model', '-m'):
            model = args[i + 1]
        if a == '--effort':
            effort = args[i + 1]
        if a == '-c' and 'reasoning_effort' in args[i + 1]:
            effort = args[i + 1].split('=')[-1].strip('"\'')
    return {'host': host, 'model': model, 'effort': effort}


def record_usage(info, ok, ms, limit=False):
    cfg = _cfg.get()
    if cfg is None:
        return
    import os
    append_jsonl(cfg.studio_dir / 'usage.jsonl', {**info, 'video': CONTEXT['video'], 'stage': CONTEXT['stage'],
                                                    'ok': ok, 'ms': int(ms), 'limit': limit,
                                                    # Phase 8.10b: requested model, host order, fallback taken
                                                    **(CONTEXT.get('call') or {}),
                                                    # Phase 8 pilots: an answer typed through the session relay is
                                                    # manual assistance, not unattended production time
                                                    **({'relay': True} if os.environ.get('FACTORY_AI_RELAY') else {})})


class _UsageShim:
    """Records AI usage when explicitly called by a writer; passes other commands through."""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, k):
        return getattr(self._real, k)

    def run(self, cmd, *a, **kw):
        info = ai_call_info(cmd)
        if not info:
            return self._real.run(cmd, *a, **kw)
        from .limits import is_limit
        t = time.time()
        try:
            p = self._real.run(cmd, *a, **kw)
        except Exception:
            record_usage(info, False, (time.time() - t) * 1000)
            raise
        out = f'{p.stdout or ""}{p.stderr or ""}' if isinstance(p.stdout, (str, type(None))) else ''
        record_usage(info, p.returncode == 0, (time.time() - t) * 1000, limit=p.returncode != 0 and is_limit(out))
        return p
