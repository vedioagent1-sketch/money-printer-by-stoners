"""Capabilities and hardware center (master architecture §10, Phase 5).

* The scan is the existing ``sections.platform.capabilities.scan`` plus a few cheap, secret-free checks; it runs only
  when the owner asks and is stored in ``<data root>/_studio/capabilities.json`` with its time. Evidence older than
  its time-to-live is shown as **stale**, never as current.
* The encode benchmark is opt-in, runs in the background (one at a time) and is **deferred while the engine renders**
  (its ``cpu_busy.lock`` exists) or when RAM / disk headroom is low (the scanner's own rule).
* A binary or key being present is ``installed``, not ``verified``: a stock key is never called working, a font is
  verified only when it loads, a phone only when ADB lists a connected device. Unknown stays unknown.
* No installs, downloads, account connections, payments or secret values. Capabilities never authorise publication.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Any

from . import audit, context as ctx
from .http import HttpError

FILE = 'capabilities.json'
SCAN_TTL = 24 * 3600
_scan_lock = threading.Lock()
_ops: dict[str, dict[str, Any]] = {}
_ops_lock = threading.Lock()

# Production profiles: requirement groups (any one capability of a group is enough).
PROFILES = (
    {'name': 'Faceless Short (narrated)', 'format': '1080×1920, 20–175 s',
     'requires': [['render.h264'], ['text.layout'], ['voice.tts'], ['captions.aligned'], ['assets.stock', 'graphics.local'],
                  ['qc.tools']]},
    {'name': 'Motion-graphics explainer', 'format': '1080×1920 or 1920×1080',
     'requires': [['render.h264'], ['text.layout'], ['graphics.local'], ['qc.tools']]},
    {'name': 'Narrated documentary (long)', 'format': '1920×1080, 3–15 min',
     'requires': [['render.h264'], ['text.layout'], ['voice.tts'], ['assets.stock'], ['facts.writer'], ['qc.tools']]},
    {'name': 'German TikTok copy', 'format': '1080×1920',
     'requires': [['render.h264'], ['voice.multilingual'], ['captions.aligned'], ['translation.writer'], ['tiktok.device']]},
    {'name': 'Accelerated encoding (graphics chip)', 'format': 'any',
     'requires': [['render.h264_vaapi', 'render.h264_qsv']]},
    {'name': 'AI-generated footage', 'format': '—',
     'requires': [['footage.generator']]},
)
UNLOCK = {
    'render.h264': 'Run the benchmark (Capabilities → Run benchmark) when no video is rendering.',
    'render.h264_vaapi': 'Install the free Intel media driver (sudo apt install intel-media-va-driver), then run the benchmark again.',
    'render.h264_qsv': 'Install the free Intel media driver, then run the benchmark again.',
    'text.layout': 'Select an installed font in Settings (settings.json "font").',
    'voice.tts': 'Make a test video in Get started – a finished test video proves the local voice (no paid voice service is used).',
    'voice.multilingual': 'Install the optional German voice (run the installer again: ./install.sh, or Install.bat on Windows), then finish one German TikTok copy: '
                          'a finished copy that passed QC proves it.',
    'captions.aligned': 'Install the Whisper caption models (run the installer again: ./install.sh, or Install.bat on Windows); a finished video with word-timed '
                        'subtitles that passed QC proves them.',
    'pictures.match': 'Install the picture-matching model (run the installer again: ./install.sh, or Install.bat on Windows); a finished pro video proves it.',
    'assets.stock': 'Add a free Pexels or Pixabay key in Get started; it is checked when pictures are searched.',
    'graphics.local': 'Install Pillow (part of the factory install).',
    'qc.tools': 'Run the encode benchmark: it also proves FFprobe and decoding (install FFmpeg with FFprobe if missing).',
    'facts.writer': 'Connect a free or local AI writer in Settings → AI writers and test it there.',
    'translation.writer': 'Connect a free or local AI writer in Settings → AI writers and test it there.',
    'tiktok.device': 'Connect the authorised Android phone over USB (ADB) and run the scan again.',
    'footage.generator': 'No free, authorised footage generator is set up. Paid services are not used.',
}


def _path() -> Path:
    return ctx.current().studio_dir / FILE


def _read_saved() -> dict[str, Any] | None:
    try:
        data = json.loads(_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def engine_busy() -> bool:
    """True while the engine holds the CPU for a render (studio/runner.py writes cpu_busy.lock)."""
    return (ctx.current().studio_dir / 'cpu_busy.lock').exists()


def _extra_evidence(now: float) -> list[dict[str, Any]]:
    from sections.common import settings
    out: list[dict[str, Any]] = []

    def add(cap: str, status: str, reason: str, ttl: int = 24 * 3600) -> None:
        out.append({'capability': cap, 'status': status, 'reason': reason, 'checked_at': now, 'ttl': ttl, 'metrics': []})
    s = settings()
    font = str(s.get('font') or '')
    if font and Path(font).is_file():
        try:
            from PIL import ImageFont
            ImageFont.truetype(font, 40)
            add('text.layout', 'verified', f'Font {Path(font).name} loads.')
        except (OSError, ImportError) as exc:
            add('text.layout', 'degraded', f'Font {Path(font).name} does not load: {type(exc).__name__}.')
    else:
        add('text.layout', 'locked', 'No font selected in settings.')
    try:
        from PIL import Image, ImageDraw
        img = Image.new('RGB', (64, 64))
        ImageDraw.Draw(img).rectangle((8, 8, 56, 56), fill=(255, 214, 10))
        drawn = img.getpixel((32, 32)) == (255, 214, 10)
        add('graphics.local', 'verified' if drawn else 'degraded',
            'Pillow drew a test picture.' if drawn else 'Pillow did not draw the test picture correctly.')
    except ImportError:
        add('graphics.local', 'locked', 'Pillow is not installed.')
    have_ff = bool(shutil.which(str(s.get('ffmpeg') or 'ffmpeg'))) and bool(shutil.which(str(s.get('ffprobe') or 'ffprobe')))
    add('qc.tools', 'installed' if have_ff else 'locked',
        'FFmpeg and FFprobe found (QC is proven per video).' if have_ff else 'FFmpeg / FFprobe not found.')
    keys = [k for k in ('pexels_key', 'pixabay_key')
            if isinstance(s.get(k), str) and re.fullmatch(r'[A-Za-z0-9_-]{16,100}', str(s.get(k)))]
    add('assets.stock', 'installed' if keys else 'locked',
        f'{len(keys)} free stock key(s) configured – not verified until a picture search succeeds.' if keys
        else 'No free stock-picture key configured.')
    for cap, status, reason in _model_evidence():
        add(cap, status, reason)
    add('facts.writer', 'unknown', 'Writers are tested in Setup → AI writers; not tested here.')
    add('translation.writer', 'unknown', 'Writers are tested in Setup → AI writers; not tested here.')
    add('footage.generator', 'locked', 'No free, authorised footage generator is set up.')
    adb = shutil.which('adb')
    if not adb:
        add('tiktok.device', 'locked', 'ADB is not installed.', ttl=3600)
    else:
        try:
            listed = subprocess.run([adb, 'devices'], capture_output=True, text=True, timeout=10).stdout
            devices = [line for line in listed.splitlines()[1:] if line.strip().endswith('\tdevice')]
            add('tiktok.device', 'verified' if devices else 'locked',
                'An authorised Android device is connected.' if devices else 'No authorised Android device connected.', ttl=3600)
        except (OSError, subprocess.SubprocessError):
            add('tiktok.device', 'unknown', 'ADB did not answer.', ttl=3600)
    return out


def _assets() -> dict[str, bool]:
    """Installer items present on disk (install_assets.status; checksums were verified when they were downloaded)."""
    import importlib
    try:
        mod = importlib.import_module('install_assets')
        rows = mod.status()
    except Exception:   # noqa: BLE001 - an unreadable installer list means "unknown", never a crash of the scan
        return {}
    return {str(r[0]): bool(r[3]) for r in rows if isinstance(r, tuple) and len(r) == 4}


def _voice_package() -> bool:
    """chatterbox-tts in the factory's own environment (work/comic_pipeline/.venv) or in this Python."""
    import importlib.util
    venv = Path(__file__).resolve().parents[3] / 'comic_pipeline' / '.venv'
    return importlib.util.find_spec('chatterbox') is not None or any(venv.glob('lib/python3*/site-packages/chatterbox/tts.py')) \
        or (venv / 'Lib' / 'site-packages' / 'chatterbox' / 'tts.py').is_file()


def _english_voice_model() -> bool:
    """The English Chatterbox weights the voice package keeps in the Hugging Face cache (fetched on first narration)."""
    hub = os.environ.get('HF_HUB_CACHE') or str(Path(os.environ.get('HF_HOME') or Path.home() / '.cache' / 'huggingface') / 'hub')
    return any(Path(hub).glob('models--ResembleAI--chatterbox/snapshots/*/t3_cfg.safetensors'))


def _proof(limit: int = 300) -> dict[str, str]:
    """Capabilities proven by finished videos of this workspace: technical QC passed on the export that holds the
    output (narration, word-timed subtitles, matched pictures). -> {capability: 'video id'}."""
    root = ctx.current().root
    found: dict[str, str] = {}
    states = sorted([*root.glob('Daily/*/*/state.json'), *root.glob('TikTok/*/state.json')],
                    key=lambda f: f.stat().st_mtime if f.exists() else 0, reverse=True)[:limit]
    for f in states:
        folder = f.parent
        try:
            st = json.loads(f.read_text(encoding='utf-8'))
            qc = json.loads((folder / 'qc.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(st, dict) or not isinstance(qc, dict) or qc.get('pass') is not True:
            continue
        raw = st.get('stages')
        stages: dict[str, Any] = raw if isinstance(raw, dict) else {}
        voiced = (folder / 'narration.wav').is_file() and dict(stages.get('voice') or {}).get('status') == 'done'
        try:
            job = json.loads((folder / 'pro_job.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            job = {}
        lang = str((job if isinstance(job, dict) else {}).get('lang') or ('de' if st.get('kind') == 'tiktok' else 'en'))
        if voiced:
            found.setdefault('voice.tts' if lang == 'en' else 'voice.multilingual', folder.name)
        if (folder / 'subtitles.srt').is_file():
            found.setdefault('captions.aligned', folder.name)
        if (folder / 'visuals.json').is_file() and dict(stages.get('visuals') or {}).get('status') == 'done':
            found.setdefault('pictures.match', folder.name)
    return found


def _model_evidence() -> list[tuple[str, str, str]]:
    """Local AI models: 'installed' when their files are present, 'verified' only when a finished video proves them."""
    assets, proof = _assets(), _proof()
    package = _voice_package()
    rows: list[tuple[str, str, str]] = []

    def one(cap: str, present: bool, what: str) -> None:
        if cap in proof and present:
            rows.append((cap, 'verified', f'{what}: installed and proven by the finished video {proof[cap]} (QC passed).'))
        elif present:
            rows.append((cap, 'installed', f'{what}: installed; not proven by a finished video in this workspace yet.'))
        else:
            rows.append((cap, 'locked', f'{what}: not installed.'))
    one('voice.tts', package and _english_voice_model(), 'English voice (Chatterbox, local, free)')
    one('voice.multilingual', package and assets.get('voice_multi', False), 'German voice (Chatterbox multilingual, local, free)')
    one('captions.aligned', assets.get('whisper_en', False), 'Word-timed captions (faster-whisper small.en'
        + (' + multilingual small)' if assets.get('whisper_multi') else ')'))
    one('pictures.match', assets.get('siglip2', False), 'Picture-to-sentence matching (SigLIP 2)')
    return rows


def _with_freshness(saved: dict[str, Any] | None) -> dict[str, Any]:
    now = time.time()
    if not saved:
        return {'scanned_at': None, 'stale': True, 'inventory': {}, 'evidence': [], 'busy': engine_busy()}
    evidence = []
    for e in saved.get('evidence') or []:
        if isinstance(e, dict):
            age = now - float(e.get('checked_at') or 0)
            status = e.get('status')
            evidence.append({**e, 'stale': age > float(e.get('ttl') or 3600),
                             'effective': 'stale' if status == 'verified' and age > float(e.get('ttl') or 3600) else status})
    return {**saved, 'evidence': evidence, 'stale': now - float(saved.get('scanned_at') or 0) > SCAN_TTL,
            'busy': engine_busy()}


def capabilities() -> dict[str, Any]:
    return _with_freshness(_read_saved())


def scan(benchmark: bool = False) -> dict[str, Any]:
    """Run the scanner now (the benchmark only when asked and the engine is not rendering) and store the result."""
    from sections.platform import capabilities as scanner
    if benchmark and engine_busy():
        raise HttpError(409, 'a video is rendering - the benchmark waits until it ends', 'engine_busy', retryable=True)
    if not _scan_lock.acquire(blocking=False):
        raise HttpError(409, 'a scan is already running', 'scan_running', retryable=True)
    try:
        now = time.time()
        result = scanner.scan(ctx.current().root if ctx.current().root.exists() else Path.cwd(), benchmark=benchmark)
        found = result.get('evidence')
        evidence = {e['capability']: e for e in (found if isinstance(found, list) else []) if isinstance(e, dict)}
        previous = {e['capability']: e for e in (_read_saved() or {}).get('evidence', []) if isinstance(e, dict)}
        if not benchmark:                                      # keep earlier benchmark results; they age on their own
            for cap, old in previous.items():
                if cap.startswith('render.') and old.get('status') in ('verified', 'degraded'):
                    evidence[cap] = old
        for e in _extra_evidence(now):
            evidence[e['capability']] = e
        render = evidence.get('render.h264') or {}
        if render.get('status') == 'verified':              # the benchmark encoded, probed and decoded a test video
            evidence['qc.tools'] = {**evidence['qc.tools'], 'status': 'verified', 'checked_at': render.get('checked_at', now),
                                    'ttl': render.get('ttl', 3600),
                                    'reason': 'FFmpeg encoded, FFprobe measured and FFmpeg decoded a test video in the benchmark.'}
        saved = {'schema_version': 1, 'scanned_at': now, 'benchmark': benchmark,
                 'inventory': result.get('inventory') or {}, 'evidence': list(evidence.values())}
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(saved, indent=1), encoding='utf-8')
        os.replace(tmp, path)
        audit.record('capabilities.benchmark' if benchmark else 'capabilities.scan')
        return _with_freshness(saved)
    finally:
        _scan_lock.release()


def start_benchmark() -> dict[str, Any]:
    """The benchmark in the background: 202 with an operation id; GET /api/v2/operations/<id> reports progress."""
    if engine_busy():
        raise HttpError(409, 'a video is rendering - the benchmark waits until it ends', 'engine_busy', retryable=True)
    with _ops_lock:
        if any(op['status'] in ('pending', 'running') for op in _ops.values()):
            raise HttpError(409, 'a benchmark is already running', 'scan_running', retryable=True)
        op_id = os.urandom(6).hex()
        _ops[op_id] = {'id': op_id, 'kind': 'benchmark', 'status': 'running', 'started': time.time(), 'error': ''}

    def run() -> None:
        try:
            scan(benchmark=True)
            _ops[op_id].update(status='succeeded', ended=time.time())
        except HttpError as exc:
            _ops[op_id].update(status='failed', error=exc.message, ended=time.time())
        except Exception as exc:                              # reported, never hidden
            _ops[op_id].update(status='failed', error=f'{type(exc).__name__}', ended=time.time())
    threading.Thread(target=run, daemon=True, name=f'benchmark-{op_id}').start()
    return dict(_ops[op_id])


def operation(op_id: str) -> dict[str, Any]:
    op = _ops.get(op_id)
    if op is None:
        raise HttpError(404, 'unknown operation')
    return dict(op)


def hardware() -> dict[str, Any]:
    """Cheap live readings for the header and the capability page (no process scan, no FFmpeg)."""
    from sections.platform import capabilities as scanner
    load = scanner._read(scanner.PROC / 'loadavg').split()[:3]
    mem = scanner._memory(scanner.PROC)
    root = ctx.current().root
    try:
        disk = shutil.disk_usage(root if root.exists() else Path.cwd())
        disk_info = {'free_bytes': disk.free, 'total_bytes': disk.total}
    except OSError:
        disk_info = {}
    return {'cpus': os.cpu_count(), 'load': [float(x) for x in load if re.fullmatch(r'[\d.]+', x)],
            'memory_available_bytes': mem.get('MemAvailable'), 'memory_total_bytes': mem.get('MemTotal'),
            'disk': disk_info, 'max_temp_c': scanner._max_temp_c(scanner.SYS),
            'battery': scanner._battery(scanner.SYS), 'engine_busy': engine_busy(), 'measured_at': time.time()}


def catalog() -> dict[str, Any]:
    """Production profiles against the stored evidence: renderable now, or exactly what is missing and how to unlock
    it. Publication is never decided here (the release check does that per video)."""
    caps = capabilities()
    usable = {e['capability'] for e in caps['evidence'] if e.get('effective') == 'verified'}
    present = {e['capability']: e for e in caps['evidence']}
    profiles = []
    for p in PROFILES:
        missing = []
        for group in p['requires']:
            if any(c in usable for c in group):
                continue
            missing.append([{'capability': c, 'status': (present.get(c) or {}).get('effective', 'unknown'),
                             'reason': (present.get(c) or {}).get('reason', 'not scanned yet'), 'unlock': UNLOCK.get(c, '')}
                            for c in group])
        profiles.append({'name': p['name'], 'format': p['format'], 'status': 'available' if not missing else 'locked',
                         'missing': missing, 'publication_authorized': False})
    from .routes_orders import capabilities as order_options
    return {'scanned_at': caps['scanned_at'], 'stale': caps['stale'], 'profiles': profiles, 'options': order_options()}
