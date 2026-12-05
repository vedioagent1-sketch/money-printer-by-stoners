import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

AGENCY = Path(__file__).resolve().parents[1]


def _test_font():
    """A real TrueType font on this machine: the factory's installed caption font, else a system font."""
    candidates = [AGENCY.parent / 'comic_pipeline' / 'fonts' / 'Anton-Regular.ttf']
    if shutil.which('fc-match'):
        found = subprocess.run(['fc-match', '-f', '%{file}', 'sans:style=Bold'], capture_output=True, text=True).stdout
        candidates.append(Path(found.strip()))
    candidates += [Path(p) for p in ('C:/Windows/Fonts/arialbd.ttf', 'C:/Windows/Fonts/arial.ttf',
                                     '/System/Library/Fonts/Supplemental/Arial Bold.ttf',
                                     '/System/Library/Fonts/Supplemental/Arial.ttf',
                                     '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')]
    return next((str(p) for p in candidates if p.suffix.lower() in ('.ttf', '.otf') and p.is_file()), None)


def _test_settings():
    """The tests never read the owner's settings.json (personal keys, local paths): they get their own, with the
    tools found on this machine - the FFmpeg installed by install_assets.py or on PATH, and a real font."""
    import platform_paths
    found = {'ffmpeg': platform_paths.bundled_ffmpeg('ffmpeg') or shutil.which('ffmpeg'),
             'ffprobe': platform_paths.bundled_ffmpeg('ffprobe') or shutil.which('ffprobe'),
             'font': _test_font(), 'pixabay_key': '', 'pexels_key': ''}
    path = Path(tempfile.mkdtemp(prefix='factory-test-settings-')) / 'settings.json'
    path.write_text(json.dumps({k: v for k, v in found.items() if v is not None}), encoding='utf-8')
    return path


os.environ['FACTORY_SETTINGS'] = str(_test_settings())        # before any factory module reads its settings
_LOCAL = Path(tempfile.mkdtemp(prefix='factory-test-local-')) / 'config.local.json'
_LOCAL.write_text(json.dumps({'youtube_channel_id': 'UC' + 'T' * 22, 'tiktok_handle': '@test_account'}), encoding='utf-8')
os.environ['FACTORY_LOCAL_CONFIG'] = str(_LOCAL)              # destination accounts: never the owner's config.local.json

from tests import isolation  # noqa: E402  (before any factory module resolves a data root)

isolation.install()
from studio import config, runner  # noqa: E402

FAKE = 'tests.fakes:step'


def fake_pipes(**over):
    yt = [
        {'id': 'voice', 'step': FAKE, 'needs': ['cpu'], 'outputs': ['narration.wav'], 'retries': 1, 'timeout_min': 1},
        {'id': 'render', 'step': FAKE, 'needs': ['cpu'], 'outputs': ['video.mp4'], 'retries': 1, 'timeout_min': 1},
        {'id': 'upload', 'step': FAKE, 'needs': ['browser'], 'switch': 'publish', 'outputs': ['published.json'], 'retries': 2, 'timeout_min': 1},
    ]
    tt = [
        {'id': 'translate', 'step': FAKE, 'needs': ['ai'], 'retries': 2, 'timeout_min': 1},
        {'id': 'render', 'step': FAKE, 'needs': ['cpu'], 'outputs': ['video.mp4'], 'retries': 1, 'timeout_min': 1},
        {'id': 'schedule', 'step': FAKE, 'needs': ['phone'], 'switch': 'tiktok_post', 'outputs': ['tiktok.json'], 'retries': 2, 'timeout_min': 1},
    ]
    day = [{'id': 'write', 'step': FAKE, 'needs': ['ai'], 'switch': 'writer', 'retries': 1, 'timeout_min': 1}]
    p = {'youtube': yt, 'tiktok': tt, 'day': day}
    p.update(over)
    return p


@pytest.fixture
def studio(tmp_path):
    """A temp studio with fake workers. Returns a factory: make(pipes=None, switches=None, **cfg) -> (cfg, runner)."""
    def make(pipes=None, switches=None, checks=None, now=None, **extra):
        pf = tmp_path / 'pipeline.json'
        pf.write_text(json.dumps(pipes or fake_pipes()))
        raw = {'base': str(tmp_path), 'root': 'out', 'tiktok_root': 'out/TikTok', 'reserve_root': 'out/Reserve',
               'legacy_log': 'out/legacy_log.jsonl', 'pipeline': str(pf), 'step_python': sys.executable,
               'tick_seconds': 1, 'retry_backoff_minutes': 0, 'switches': {'publish': True, 'tiktok': False, 'tiktok_post': True,
                                                                         'writer': False, 'mechanic': False, 'self_fix': False, 'picture_check': False, **(switches or {})}}
        raw.update(extra)
        cf = tmp_path / 'studio.json'
        cf.write_text(json.dumps(raw))
        cfg = config.load(cf)
        free = {'cpu': lambda: None, 'browser': lambda: None, 'phone': lambda: None, 'internet': lambda: None}
        r = runner.Runner(cfg, checks={**free, **(checks or {})}, now=now, log=lambda *a: None)
        return cfg, r
    return make


def add_job(cfg, jid, day=None, fmt='short', root=None, **fields):
    day = day or dt.date.today()
    d = (root or cfg.daily) / str(day) / 'jobs'
    d.mkdir(parents=True, exist_ok=True)
    job = {'id': jid, 'format': fmt, 'title': f'{jid} title #Shorts', 'script': 'one two three.', **fields}
    (d / f'{jid}.json').write_text(json.dumps(job))
    return d.parent / jid


def fake(folder, **stages):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'fake.json').write_text(json.dumps(stages))


def drive(r, until, timeout=40):
    """Tick until `until()` is true (workers are real processes, so give them time)."""
    end = time.time() + timeout
    while time.time() < end:
        r.tick()
        if until():
            return True
        time.sleep(.25)
    return False


def state(folder):
    return json.loads((Path(folder) / 'state.json').read_text(encoding='utf-8'))


def pytest_sessionfinish(session, exitstatus):
    """Fail closed: a write that reached for real data fails the whole run, even if the code under test caught it."""
    if isolation.VIOLATIONS:
        reporter = session.config.pluginmanager.get_plugin('terminalreporter')
        lines = ['TEST ISOLATION: writes into real data were blocked:'] + [f'  {e}: {p}' for e, p in isolation.VIOLATIONS]
        if reporter:
            reporter.write_line('\n'.join(lines), red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True, scope='session')
def _hard_coded_data_paths():
    """Module-level data paths that do not follow the config (found by the isolation guard, 28 Nov): the dashboard's
    special-order folder is ROOT/outputs/CustomRequests and daily_writer's Daily/Reserve/Extra/log paths. Tests get the isolated data folder instead."""
    from sections.ui import routes_orders
    data = isolation.ISOLATED / 'data'
    patches = [(routes_orders, 'CUSTOM_DIR', data / 'CustomRequests')]
    writer = sys.modules.get('daily_writer')               # ROOT/outputs/... and the agency's Factory_Log.jsonl
    if writer is not None:
        patches += [(writer, 'DAILY', data / 'Daily'), (writer, 'RESERVE', data / 'Reserve'), (writer, 'EXTRA', data / 'Extra'),
                    (writer, 'LOG', data / '_studio' / 'legacy_log.jsonl'),
                    (writer, 'ACTIVITY', data / '_studio' / 'writer_activity.json')]
    saved = [(module, name, getattr(module, name)) for module, name, _ in patches]
    for module, name, value in patches:
        setattr(module, name, value)
    yield
    for module, name, value in saved:
        setattr(module, name, value)


def pytest_addoption(parser):
    parser.addoption('--kernel-oom', action='store_true', help='include real kernel OOM fault-injection tests')


def pytest_configure(config):
    config.addinivalue_line('markers', 'kernel_oom: deliberately triggers a contained kernel OOM')


def pytest_collection_modifyitems(config, items):
    if config.getoption('--kernel-oom'):
        return
    skip = pytest.mark.skip(reason='real OOM can alert desktop users; run with --kernel-oom')
    for item in items:
        if item.get_closest_marker('kernel_oom'):
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _no_real_cast_check(monkeypatch):
    """The comic art step's cast check asks an AI to compare pictures; tests use fake pictures and never call an AI.
    Tests of the check itself replace this stub."""
    from studio import stages_comic
    monkeypatch.setattr(stages_comic, '_likeness', lambda folder, cast: {k: {'match': True, 'why': ''} for k in cast})
    monkeypatch.setattr(stages_comic, '_name_places', lambda plan, order: {})   # scripts without location ids

    def no_reword(prompt, why):
        raise RuntimeError('no AI in tests')
    monkeypatch.setattr(stages_comic, '_reword', no_reword)                     # a refused picture is skipped


@pytest.fixture(autouse=True)
def _no_real_codex(monkeypatch):
    """Tests never start a real Codex drawing: Codex answers "usage limit", so pictures go to the (faked) browser.
    Tests of Codex drawing replace this stub."""
    from sections.platform.paths import add_comic_lib
    add_comic_lib()
    import codex_image
    monkeypatch.setattr(codex_image, 'draw', lambda *a, **k: {'images': [], 'limit': True, 'refused': False,
                                                             'failed': False, 'error': 'no Codex in tests'})


@pytest.fixture(autouse=True)
def _online(monkeypatch):
    """Tests never touch the real network: the internet counts as up unless a test says otherwise."""
    from studio import resources, stages_comic
    monkeypatch.setattr(stages_comic, 'check_internet', lambda: None)
    monkeypatch.setattr(resources, 'check_internet', lambda cache_seconds=15: None)
