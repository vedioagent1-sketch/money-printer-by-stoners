"""What this computer can really do: a read-only inventory and an optional, opt-in encode benchmark.

Adapted from the Factory V3 capability seed (24 Nov 2026). Rules:
- The inventory only reads /proc, /sys and PATH. No network, no installs, no secrets.
- The benchmark is opt-in, writes only to a temporary folder inside the workspace (deleted afterwards), and is
  skipped when RAM or disk headroom is low. A passed encode proves the encoder works, not creative quality.
- A recipe is "eligible_for_pilot" only when every requirement group has fresh *verified* evidence;
  "installed" or "unknown" never counts. Nothing here authorises publication.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Literal

Status = Literal['verified', 'installed', 'locked', 'unknown', 'degraded']
TOOLS = ('ffmpeg', 'ffprobe', 'fc-list', 'vainfo', 'espeak-ng', 'piper', 'whisper', 'git', 'adb')
MIN_RAM = 6 * 1024 ** 3
MIN_DISK = 30 * 1024 ** 3
SYS = Path('/sys')
PROC = Path('/proc')


@dataclass(frozen=True)
class Evidence:
    capability: str
    status: Status
    reason: str
    checked_at: float
    ttl: int = 3600
    metrics: tuple[tuple[str, float], ...] = ()

    def usable(self, now: float) -> bool:
        return self.status == 'verified' and 0 <= now - self.checked_at < self.ttl


@dataclass(frozen=True)
class Recipe:
    name: str
    requirements: tuple[tuple[str, ...], ...]


RECIPES = (
    Recipe('Silent text / motion graphic', (('render.h264',), ('text.layout',), ('qc.visual',))),
    Recipe('Narrated faceless short', (('render.h264',), ('script.manual', 'script.ai'), ('voice.manual', 'voice.tts'),
                                       ('assets.licensed', 'graphics.verified'), ('captions.aligned',), ('qc.visual',),
                                       ('qc.audio',))),
    Recipe('Historical documentary', (('render.h264',), ('script.manual', 'script.ai'), ('facts.evidence',),
                                      ('assets.licensed',), ('voice.manual', 'voice.tts'), ('captions.aligned',),
                                      ('qc.visual',), ('qc.audio',))),
    Recipe('Long-form documentary', (('render.long',), ('facts.evidence',), ('assets.licensed',),
                                     ('voice.manual', 'voice.tts'), ('captions.aligned',), ('qc.visual',), ('qc.audio',))),
    Recipe('Multilingual adaptation', (('render.h264',), ('translation.verified',), ('voice.tts', 'voice.manual'),
                                       ('captions.aligned',), ('qc.visual',), ('qc.audio',))),
)


def evaluate(recipe: Recipe, evidence: dict[str, Evidence], now: float) -> dict[str, object]:
    missing = [[{'capability': key,
                 'reason': evidence[key].reason if key in evidence and evidence[key].status != 'verified'
                 else 'Not tested or evidence expired'} for key in group]
               for group in recipe.requirements if not any(key in evidence and evidence[key].usable(now) for key in group)]
    return {'name': recipe.name, 'status': 'eligible_for_pilot' if not missing else 'locked',
            'missing_alternatives': missing, 'publication_authorized': False}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return ''


def _memory(proc: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in _read(proc / 'meminfo').splitlines():
        key, _, value = line.partition(':')
        if key in ('MemTotal', 'MemAvailable', 'SwapTotal'):
            try:
                out[key] = int(value.split()[0]) * 1024
            except (ValueError, IndexError):
                continue
    return out


def _cpu_model(proc: Path) -> str:
    for line in _read(proc / 'cpuinfo').splitlines():
        if line.startswith('model name'):
            return line.partition(':')[2].strip()
    return 'unknown'


def _gpus(sys_root: Path) -> list[str]:
    vendors = {'0x8086': 'Intel', '0x10de': 'NVIDIA', '0x1002': 'AMD'}
    found = {vendors.get(_read(card / 'device' / 'vendor'), 'other') for card in sorted((sys_root / 'class' / 'drm').glob('card[0-9]'))}
    return sorted(found)


def _battery(sys_root: Path) -> dict[str, object]:
    for bat in sorted((sys_root / 'class' / 'power_supply').glob('BAT*')):
        capacity = _read(bat / 'capacity')
        return {'status': _read(bat / 'status') or 'unknown', 'percent': int(capacity) if capacity.isdigit() else None}
    return {'status': 'none', 'percent': None}


def _max_temp_c(sys_root: Path) -> float | None:
    temps = [int(t) / 1000 for z in (sys_root / 'class' / 'thermal').glob('thermal_zone*')
             if (t := _read(z / 'temp')).lstrip('-').isdigit()]
    return max(temps) if temps else None       # unknown sensor = None, never "safe"


def inventory(workspace: Path, proc: Path = PROC, sys_root: Path = SYS) -> dict[str, object]:
    return {'cpu': _cpu_model(proc), 'logical_cpus': os.cpu_count(), 'memory_bytes': _memory(proc),
            'disk_free_bytes': shutil.disk_usage(workspace).free, 'gpus': _gpus(sys_root),
            'battery': _battery(sys_root), 'max_temp_c': _max_temp_c(sys_root),
            'tools': {name: bool(shutil.which(name)) for name in TOOLS}}


def _encode(ffmpeg: str, ffprobe: str, folder: Path, encoder: str, seconds: int) -> float:
    """Encode `seconds` of 1080x1920 test video, check it, decode it. Returns the encode time in seconds."""
    target = folder / f'{encoder}.mp4'
    head = [ffmpeg, '-nostdin', '-v', 'error']
    src = ['-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=30', '-t', str(seconds)]
    if encoder == 'h264_vaapi':
        cmd = head + ['-vaapi_device', '/dev/dri/renderD128'] + src + ['-vf', 'format=nv12,hwupload', '-c:v', encoder]
    elif encoder == 'h264_qsv':
        cmd = head + src + ['-c:v', encoder]
    else:
        cmd = head + src + ['-threads', '2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p']
    start = time.monotonic()
    subprocess.run(cmd + [str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, check=True)
    elapsed = time.monotonic() - start
    probe = subprocess.run([ffprobe, '-v', 'error', '-show_streams', '-of', 'json', str(target)],
                           capture_output=True, timeout=20, check=True)
    streams = json.loads(probe.stdout).get('streams', [])
    if not any(s.get('codec_name') == 'h264' and s.get('width') == 1080 and s.get('height') == 1920 for s in streams):
        raise ValueError('unexpected output')
    subprocess.run(head + ['-xerror', '-threads', '2', '-i', str(target), '-f', 'null', '-'],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=True)
    return elapsed


def probe_encoders(workspace: Path, seconds: int = 5) -> list[Evidence]:
    now = time.time()
    ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        return [Evidence('render.h264', 'locked', 'Install FFmpeg and FFprobe (owner approval needed).', now)]
    out = []
    with tempfile.TemporaryDirectory(prefix='factory-probe-', dir=workspace) as tmp:
        for encoder, cap in (('libx264', 'render.h264'), ('h264_vaapi', 'render.h264_vaapi'), ('h264_qsv', 'render.h264_qsv')):
            try:
                took = _encode(ffmpeg, ffprobe, Path(tmp), encoder, seconds)
                out.append(Evidence(cap, 'verified', f'{seconds} s of 1080x1920 encoded in {took:.1f} s and decoded back; '
                                    'a full production benchmark is still needed.', now,
                                    metrics=(('encode_seconds', round(took, 2)), ('realtime_factor', round(seconds / took, 2)))))
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
                hint = ('Install the Intel media driver (intel-media-va-driver) to use the graphics chip.'
                        if encoder != 'libx264' else 'Sample encode or decode failed; check the FFmpeg install.')
                out.append(Evidence(cap, 'degraded', f'{encoder} test failed. {hint}', now))
    return out


def scan(workspace: Path, benchmark: bool = False, proc: Path = PROC, sys_root: Path = SYS) -> dict[str, object]:
    info = inventory(workspace, proc, sys_root)
    now = time.time()
    tools = info['tools']
    have_ff = isinstance(tools, dict) and bool(tools.get('ffmpeg')) and bool(tools.get('ffprobe'))
    evidence = {'render.h264': Evidence('render.h264', 'installed' if have_ff else 'locked',
                                        'Run the optional benchmark to verify.', now)}
    if benchmark:
        memory = info['memory_bytes']
        free = info['disk_free_bytes']
        if isinstance(memory, dict) and isinstance(free, int) and free >= MIN_DISK and memory.get('MemAvailable', 0) >= MIN_RAM:
            evidence.update({e.capability: e for e in probe_encoders(workspace)})
        else:
            evidence['render.h264'] = Evidence('render.h264', 'degraded',
                                               'Benchmark deferred: less than 6 GiB free RAM or 30 GiB free disk.', now)
    return {'schema_version': 1, 'inventory': info, 'evidence': [asdict(e) for e in evidence.values()],
            'recipes': [evaluate(r, evidence, time.time()) for r in RECIPES]}


def _num(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def report(result: dict[str, object]) -> str:
    """Plain-words summary for the owner."""
    info = result.get('inventory')
    i: dict[str, object] = info if isinstance(info, dict) else {}
    raw_mem = i.get('memory_bytes')
    mem: dict[str, object] = raw_mem if isinstance(raw_mem, dict) else {}
    raw_gpus = i.get('gpus')
    gpus = ', '.join(str(g) for g in raw_gpus) if isinstance(raw_gpus, list) and raw_gpus else 'unknown'
    gib = 1024 ** 3
    lines = [f"Computer: {i.get('cpu')} ({i.get('logical_cpus')} threads), graphics: {gpus}",
             f"Memory: {_num(mem.get('MemAvailable')) / gib:.1f} GiB free of {_num(mem.get('MemTotal')) / gib:.1f} GiB; "
             f"disk: {_num(i.get('disk_free_bytes')) / gib:.0f} GiB free",
             f"Power: {i.get('battery')}; hottest sensor: {i.get('max_temp_c')} °C"]
    evidence = result.get('evidence')
    for e in evidence if isinstance(evidence, list) else []:
        if isinstance(e, dict):
            lines.append(f"{'OK ' if e.get('status') == 'verified' else '-- '} {e.get('capability')}: {e.get('reason')}")
    return '\n'.join(lines)
