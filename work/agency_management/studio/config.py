"""Studio settings: studio.json (production) or another file (shadow.json, a test config). Paths are made absolute."""
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent            # .../work/agency_management/studio
AGENCY = HERE.parent                              # .../work/agency_management (the old factory's code)
PROJECT = HERE.parents[2]                         # .../li
DEFAULT = HERE / 'studio.json'

DEFAULTS = {
    'root': 'outputs', 'tiktok_root': 'outputs/TikTok', 'reserve_root': 'outputs/Reserve',
    'legacy_log': 'work/agency_management/Factory_Log.jsonl',
    'switches': {'publish': True, 'tiktok': True, 'tiktok_post': True, 'writer': True, 'mechanic': False, 'self_fix': True, 'picture_check': True},
    'tiktok_flag': '', 'write_hour': 20, 'tick_seconds': 60, 'retry_backoff_minutes': 5, 'limit_wait_minutes': 60,
    'max_extra_posts': 3, 'days_back': 1, 'foreign_locks': [], 'mechanic': {'model': 'claude-haiku-5-5', 'effort': 'low'},
    'pipeline': str(HERE / 'pipeline.json'),
}


class Config(dict):
    __getattr__ = dict.get

    @property
    def daily(self):
        return self.root / 'Daily'

    @property
    def extra(self):
        return self.root / 'Extra'

    @property
    def studio_dir(self):
        d = self.root / '_studio'
        d.mkdir(parents=True, exist_ok=True)
        return d

    def on(self, switch):
        if not switch:
            return True
        if not self['switches'].get(switch, False):
            return False
        # the owner's pause file (delete TikTok_ON to pause TikTok) can only turn TikTok OFF. It used to answer "on" right
        # here and so skipped the launch approval and the platform settings below (found 22 Nov during the move)
        if switch in ('tiktok', 'tiktok_post') and self.tiktok_flag and not Path(self.tiktok_flag).exists():
            return False
        if switch in ('publish', 'tiktok_post') and not self.launched():
            return False
        from . import platforms                          # the owner's per-platform make/post setting (dashboard)
        return platforms.allows(self, switch)

    def launched(self):
        """An installation set up through Setup (a chosen plan) publishes only after the owner's explicit launch for
        that plan. The original installation, which has no chosen plan, is not affected."""
        onb = self.root / 'onboarding'
        try:
            active = json.loads((onb / 'active.json').read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            # Original installations with no onboarding records keep the legacy path. Missing state in an
            # installation with channel/launch records is damage, not authorization.
            try:
                return not (onb / 'launch.json').exists() and not any((onb / 'channels').glob('*/channel.json'))
            except OSError:
                return False
        except (OSError, ValueError):
            return False
        if not isinstance(active, dict):
            return False
        key = active.get('key')
        if key is None:
            return active.get('legacy') is True
        if not isinstance(key, str) or not key.strip() or Path(key).name != key or key in ('.', '..'):
            return False
        try:
            go = json.loads((onb / 'launch.json').read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            return False
        if not isinstance(go, dict) or go.get('approved') is not True or go.get('key') != key:
            return False
        if (onb / 'channels' / key / 'first_video.json').is_file():
            from onboarding.setup_flow import watched_first_binding
            from onboarding.store import Store

            binding = watched_first_binding(Store(self.root), key)
            return binding is not None and go.get('comic_binding') == binding
        return True


def _abs(p, base):
    if not p:
        return ''
    p = Path(p)
    return p if p.is_absolute() else (base / p)


def load(path=None, base=None):
    """Load a config file. `base` (default: the project root) anchors relative paths (tests pass a temp folder)."""
    path = Path(path or os.environ.get('STUDIO_CONFIG') or DEFAULT)
    raw = json.loads(path.read_text(encoding='utf-8'))
    cfg = Config({**DEFAULTS, **{k: v for k, v in raw.items() if not k.startswith('_')}})
    cfg['switches'] = {**DEFAULTS['switches'], **raw.get('switches', {})}
    base = Path(base or raw.get('base') or PROJECT)
    for k in ('root', 'tiktok_root', 'reserve_root', 'legacy_log'):
        cfg[k] = _abs(cfg[k], base)
    cfg['tiktok_flag'] = _abs(cfg['tiktok_flag'], base) if cfg['tiktok_flag'] else ''
    cfg['pipeline'] = _abs(cfg['pipeline'], path.parent)
    cfg['foreign_locks'] = [str(_abs(g, base)) for g in cfg['foreign_locks']]
    data = os.environ.get('FACTORY_DATA')
    if data and not raw.get('base'):       # one switch moves ALL of an installation's data (demo / second channel)
        cfg['root'], cfg['tiktok_root'], cfg['reserve_root'] = Path(data), Path(data) / 'TikTok', Path(data) / 'Reserve'
    cfg['path'] = str(path.resolve())
    cfg['base'] = base
    if os.environ.get('FACTORY_TEST_ISOLATION'):
        _require_test_data(cfg, raw)
    return cfg


def _within(path, root):
    """True when `path` is `root` or inside it (component-wise: /data/auth-evil is not inside /data/auth)."""
    try:
        return path == root or os.path.commonpath([path, root]) == root
    except ValueError:
        return False  # Different Windows drives cannot contain one another.


def _env_paths(name):
    return [os.path.realpath(p) for p in os.environ.get(name, '').split(os.pathsep) if p]


def _require_test_data(cfg, raw):
    """Test runs only (tests/isolation.py sets FACTORY_TEST_ISOLATION, inherited by worker subprocesses). Every data
    location, after resolving symlinks, must lie inside an explicitly authorised test root (FACTORY_TEST_ROOTS) and
    outside every protected location (FACTORY_TEST_PROTECTED, plus this checkout's outputs/ and factory log, wherever
    the checkout lives - also inside a temp directory). A config that resolves to real data, for example a local
    studio.json whose explicit ``base`` takes precedence over FACTORY_DATA, fails closed instead of being written."""
    allowed = _env_paths('FACTORY_TEST_ROOTS')
    if not allowed:
        raise RuntimeError('test isolation: no authorised test data roots (FACTORY_TEST_ROOTS is empty)')
    protected = _env_paths('FACTORY_TEST_PROTECTED') + [os.path.realpath(PROJECT / 'outputs'),
                                                        os.path.realpath(AGENCY / 'Factory_Log.jsonl')]
    root = Path(cfg['root'])
    # a key the file leaves out follows the file's root (a test config often names only its root); a key the file
    # names, and the root itself, must already be test data
    implied = {'tiktok_root': root / 'TikTok', 'reserve_root': root / 'Reserve', 'legacy_log': root / '_studio' / 'legacy_log.jsonl'}
    moved = bool(os.environ.get('FACTORY_DATA')) and not raw.get('base')     # load() already moved tiktok/reserve
    for key, where in implied.items():
        if key not in raw and not (moved and key != 'legacy_log'):
            cfg[key] = where
    for key in ('root', 'tiktok_root', 'reserve_root', 'legacy_log'):
        where = os.path.realpath(str(cfg[key]))
        hit = next((p for p in protected if _within(where, p) or _within(p, where)), None)
        if hit:
            raise RuntimeError(f'test isolation: {key} {where} from {cfg["path"]} reaches protected data {hit}')
        if not any(_within(where, a) for a in allowed):
            raise RuntimeError(f'test isolation: {key} {where} from {cfg["path"]} is outside the authorised test '
                               'roots; tests may not resolve real data')
