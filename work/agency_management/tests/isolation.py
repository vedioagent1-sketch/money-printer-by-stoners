"""Test data isolation (Phase 9.1 repair, 28 Nov 2026).

A regression run once wrote fake order ids, a daily report and a dashboard log into the real qualification data,
because the local studio.json carries an explicit ``base`` (which, by design, takes precedence over FACTORY_DATA), and
fixture orders into the checkout's outputs/ through a hard-coded module path. Tests therefore get three layers:

1. an isolated session config: STUDIO_CONFIG, FACTORY_DATA and studio.config.DEFAULT point at a temp copy of the
   on-disk studio.json with ``base`` removed, every data path moved into a temp folder and publishing switched off;
2. a write guard (``sys.addaudithook``): any write, create, rename or delete under a real data root is refused with
   PermissionError and recorded; a recorded attempt fails the whole session (conftest.pytest_sessionfinish);
3. FACTORY_TEST_ISOLATION=1, inherited by worker subprocesses: studio.config.load refuses any data root that is not
   inside an explicitly authorised test root (FACTORY_TEST_ROOTS: this session's isolated folder and pytest's own
   base temp folder for this user) or that reaches a protected location (FACTORY_TEST_PROTECTED, and always the
   checkout's outputs/ and factory log, even when the checkout itself lives in a temp directory). Symlinks are
   resolved first; containment is component-wise. Fail closed where the in-process guard cannot reach.

(28 Nov closure fix: the guard used to accept anything under the system temp directory, which let a checkout placed
in /tmp pass its own outputs/ as test data.)

The production configuration file itself is never modified."""
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

PROTECTED_DIRS: list[str] = []
PROTECTED_FILES: list[str] = []
VIOLATIONS: list[tuple[str, str]] = []
ISOLATED: Path | None = None
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_PATH_EVENTS = {'os.mkdir', 'os.rename', 'os.replace', 'os.remove', 'os.rmdir', 'os.symlink', 'os.link',
                'os.truncate', 'os.utime', 'os.chmod', 'os.chown', 'shutil.rmtree', 'shutil.move', 'shutil.copyfile',
                'shutil.copytree'}
_expected: list[int] = [0]


def _norm(path):
    p = os.path.abspath(os.fsdecode(path))
    return {p, os.path.realpath(p)}


def protect_dir(path):
    for p in _norm(path):
        if p not in PROTECTED_DIRS:
            PROTECTED_DIRS.append(p)


def protect_file(path):
    for p in _norm(path):
        if p not in PROTECTED_FILES:
            PROTECTED_FILES.append(p)


def _within(path, root):
    try:
        return path == root or os.path.commonpath([path, root]) == root
    except ValueError:              # Windows: different drives (C:\ temp vs D:\ checkout) - never inside each other
        return False


def blocked(path):
    for p in _norm(path):
        if p in PROTECTED_FILES or any(_within(p, d) for d in PROTECTED_DIRS):
            return True
    return False


def _hook(event, args):
    if event == 'open':
        path, _mode, flags = args
        if not isinstance(path, (str, bytes, os.PathLike)) or flags is None or not flags & _WRITE_FLAGS:
            return
        targets = [path]
    elif event in _PATH_EVENTS:
        targets = [a for a in args[:2] if isinstance(a, (str, bytes, os.PathLike))]
    else:
        return
    for target in targets:
        if blocked(target):
            if not _expected[0]:
                VIOLATIONS.append((event, os.fsdecode(target)))
            raise PermissionError(f'test isolation: {event} into real data refused: {os.fsdecode(target)}')


@contextmanager
def expect_blocked():
    """For the guard's own tests: a refused write here is the expected outcome, not a leak."""
    _expected[0] += 1
    try:
        yield
    finally:
        _expected[0] -= 1


def _real_locations(config_file):
    """Data locations a config file resolves to without the test overrides (FACTORY_DATA ignored, as with ``base``)."""
    from studio import config
    saved = {k: os.environ.pop(k) for k in ('FACTORY_DATA', 'FACTORY_TEST_ISOLATION') if k in os.environ}
    try:
        cfg = config.load(config_file)
    except (OSError, ValueError):
        return
    finally:
        os.environ.update(saved)
    for key in ('root', 'tiktok_root', 'reserve_root'):
        protect_dir(cfg[key])
    protect_dir(Path(cfg['base']) / 'outputs')
    for key in ('legacy_log', 'tiktok_flag'):
        if cfg.get(key):
            protect_file(cfg[key])


def authorised_roots():
    """Where test data may live: this session's isolated folder, and pytest's default base temp folder for this user
    (tmp_path). A run with --basetemp elsewhere fails closed until that folder is added here."""
    import getpass
    return [str(ISOLATED), os.path.join(tempfile.gettempdir(), f'pytest-of-{getpass.getuser()}')]


def install():
    global ISOLATED
    if ISOLATED is not None:
        return
    from studio import config
    # FACTORY_TEST_SOURCE_CONFIG: run the suite against an isolated copy of another config shape (e.g. the committed
    # studio.json) without touching the file on disk; its real roots are protected like the on-disk one's
    source = Path(os.environ.get('FACTORY_TEST_SOURCE_CONFIG') or config.DEFAULT)
    real_default = source
    _real_locations(config.DEFAULT)
    protect_dir(config.PROJECT / 'outputs')
    protect_file(config.AGENCY / 'Factory_Log.jsonl')                 # daily_writer's module-level log
    _real_locations(real_default)
    if os.environ.get('STUDIO_CONFIG'):
        _real_locations(os.environ['STUDIO_CONFIG'])
    if os.environ.get('FACTORY_DATA'):
        protect_dir(os.environ['FACTORY_DATA'])
    ISOLATED = Path(tempfile.mkdtemp(prefix='factory-test-data-'))
    data = ISOLATED / 'data'
    try:
        raw = json.loads(real_default.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raw = {}
    raw = {k: v for k, v in raw.items() if not k.startswith('_') and k not in ('base', 'step_python')}
    raw.update(root=str(data), tiktok_root=str(data / 'TikTok'), reserve_root=str(data / 'Reserve'),
               legacy_log=str(data / '_studio' / 'legacy_log.jsonl'), tiktok_flag='', foreign_locks=[])
    raw['switches'] = {**raw.get('switches', {}), 'publish': False, 'tiktok': False, 'tiktok_post': False}
    raw['_isolated_from'] = str(source)
    if raw.get('pipeline') and not Path(raw['pipeline']).is_absolute():
        raw['pipeline'] = str(real_default.parent / raw['pipeline'])
    isolated_config = ISOLATED / 'studio.json'
    isolated_config.write_text(json.dumps(raw, indent=1), encoding='utf-8')
    os.environ['STUDIO_CONFIG'] = str(isolated_config)
    os.environ['FACTORY_DATA'] = str(data)
    os.environ['FACTORY_TEST_ISOLATION'] = '1'
    os.environ['FACTORY_TEST_ROOTS'] = os.pathsep.join(authorised_roots())
    os.environ['FACTORY_TEST_PROTECTED'] = os.pathsep.join(PROTECTED_DIRS + PROTECTED_FILES)
    config.DEFAULT = isolated_config
    sys.addaudithook(_hook)
