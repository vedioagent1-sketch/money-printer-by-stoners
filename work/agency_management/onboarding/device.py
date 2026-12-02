"""Scan the machine the factory runs on: hardware, free space, encoders, voices and the tools the pipeline uses.

The scan only *detects*; it never installs, downloads or benchmarks anything, and each probe is cheap and bounded by
a timeout so the scan is safe to run while production is busy. A detected tool is reported as present, which is not
the same as proven: the catalogue (``catalog.py``) only says "Works here" when a finished sample exists.

    python -m onboarding scan            # prints the profile as JSON
"""
from __future__ import annotations

import ctypes
import glob
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

from .models import Check, DeviceProfile

AGENCY = Path(__file__).resolve().parents[1]          # work/agency_management
PROJECT = AGENCY.parents[1]                           # repository root
WINDOWS = os.name == 'nt'
MAC = sys.platform == 'darwin'

Runner = Callable[[list[str]], str]

# Python packages the production pipeline can use, with the capability each one unlocks.
PACKAGES = {
    'chatterbox': 'Chatterbox voice (free, local narration)',
    'kokoro': 'Kokoro voice (free, light local narration)',
    'faster_whisper': 'Whisper captions (word-timed subtitles)',
    'torch': 'PyTorch (local AI models)',
    'transformers': 'Transformers (picture matching, depth for 2.5D moves)',
    'cv2': 'OpenCV (face checks, frame analysis)',
    'PIL': 'Pillow (cards, titles, motion graphics)',
    'rembg': 'rembg (cut-outs of people and objects)',
}   # Manim is not here: it lives in its own environment and is detected as the tool "tool:manim"
# Encoders worth knowing about: hardware ones speed up rendering a lot.
ENCODERS = {'libx264': 'H.264 (software)', 'h264_qsv': 'H.264 on Intel Quick Sync', 'h264_nvenc': 'H.264 on NVIDIA',
            'h264_amf': 'H.264 on AMD', 'h264_videotoolbox': 'H.264 on Apple', 'libx265': 'H.265 (software)'}


def _run(cmd: list[str], timeout: float = 20) -> str:
    """Run a probe and return its output ('' on any failure). Never opens a console window on Windows."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return (p.stdout or '') + (p.stderr or '')
    except (OSError, subprocess.SubprocessError):
        return ''


# ------------------------------------------------------------------------------------------------------- hardware
def cpu_name(run: Runner = _run) -> str:
    if WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as k:
                return winreg.QueryValueEx(k, 'ProcessorNameString')[0].strip()
        except OSError:
            pass
    if MAC:
        name = run(['sysctl', '-n', 'machdep.cpu.brand_string']).strip()
        if name:
            return name
    cpuinfo = Path('/proc/cpuinfo')
    if cpuinfo.exists():
        m = re.search(r'model name\s*:\s*(.+)', cpuinfo.read_text(errors='replace'))
        if m:
            return m.group(1).strip()
    return platform.processor() or 'unknown CPU'


def physical_cores(run: Runner = _run) -> int | None:
    try:
        import psutil  # optional
        return psutil.cpu_count(logical=False)
    except ImportError:
        pass
    if WINDOWS:
        out = run(['powershell', '-NoProfile', '-Command', '(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum'])
    elif MAC:
        out = run(['sysctl', '-n', 'hw.physicalcpu'])
    else:
        out = run(['nproc', '--all'])
    return int(out.strip()) if out.strip().isdigit() else None


def ram_gb(run: Runner = _run) -> float | None:
    if WINDOWS:
        class MemoryStatus(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong), ('ullTotalPhys', ctypes.c_ulonglong),
                        ('ullAvailPhys', ctypes.c_ulonglong), ('ullTotalPageFile', ctypes.c_ulonglong),
                        ('ullAvailPageFile', ctypes.c_ulonglong), ('ullTotalVirtual', ctypes.c_ulonglong),
                        ('ullAvailVirtual', ctypes.c_ulonglong), ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        stat = MemoryStatus(dwLength=ctypes.sizeof(MemoryStatus))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullTotalPhys / 2 ** 30, 1)
    if MAC:
        out = run(['sysctl', '-n', 'hw.memsize']).strip()
        return round(int(out) / 2 ** 30, 1) if out.isdigit() else None
    meminfo = Path('/proc/meminfo')
    if meminfo.exists():
        m = re.search(r'MemTotal:\s*(\d+)', meminfo.read_text())
        return round(int(m.group(1)) / 2 ** 20, 1) if m else None
    return None


def gpus(run: Runner = _run) -> list[str]:
    if WINDOWS:
        out = run(['powershell', '-NoProfile', '-Command', '(Get-CimInstance Win32_VideoController).Name'])
    elif MAC:
        out = '\n'.join(re.findall(r'"sppci_model"\s*:\s*"([^"]+)"', run(['system_profiler', 'SPDisplaysDataType', '-json'], 40)))
    else:
        out = '\n'.join(line.split(': ', 1)[-1] for line in run(['lspci']).splitlines() if re.search(r'VGA|3D|Display', line))
    return [g.strip() for g in out.splitlines() if g.strip()]


def has_cuda_gpu(gpu_names: list[str]) -> bool:
    """A CUDA-capable GPU is the gate for most local AI-video models. Decided from the hardware name, so the scan does
    not have to import torch (slow); `torch.cuda` is only a stronger signal, and is checked by the benchmark later."""
    return any('nvidia' in g.lower() for g in gpu_names)


# --------------------------------------------------------------------------------------------------------- tools
def media_settings() -> dict:
    """The video helpers' settings.json (paths to ffmpeg, fonts, models). Empty if this is a fresh checkout."""
    for path in sorted(glob.glob(str(PROJECT / 'plugins' / '*' / 'settings.json'))):
        try:
            return json.loads(Path(path).read_text(encoding='utf-8-sig'))
        except (OSError, json.JSONDecodeError):
            continue
    return {}


def ffmpeg_path(settings: dict) -> str | None:
    configured = settings.get('ffmpeg')
    if configured and Path(configured).exists():
        return configured
    return shutil.which('ffmpeg')


HARDWARE_VENDOR = {'h264_qsv': 'intel', 'h264_nvenc': 'nvidia', 'h264_amf': 'amd', 'h264_videotoolbox': 'apple'}


def encoders(ffmpeg: str | None, gpu_names: list[str], run: Runner = _run) -> dict[str, str]:
    """Encoder -> status. FFmpeg builds *list* hardware encoders whether or not the hardware exists, so a hardware
    encoder only counts after a 0.1-second test encode succeeds (cheap, and it proves the driver works)."""
    if not ffmpeg:
        return {}
    listing = run([ffmpeg, '-hide_banner', '-encoders'])
    gpu_text = ' '.join(gpu_names).lower() + (' apple' if MAC else '')
    status = {}
    for name in ENCODERS:
        if not re.search(rf'\s{re.escape(name)}\s', listing):
            continue
        vendor = HARDWARE_VENDOR.get(name)
        if vendor is None:
            status[name] = 'ok'
        elif vendor not in gpu_text:
            status[name] = f'listed by FFmpeg, but no {vendor.upper() if vendor == "amd" else vendor.title()} GPU'
        else:
            out = run([ffmpeg, '-hide_banner', '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=256x256:d=0.1',
                       '-c:v', name, '-f', 'null', '-'], 30)
            status[name] = 'ok' if not out.strip() else 'test encode failed: ' + out.strip().splitlines()[-1][:120]
    return status


def installed_packages(python: str | None, run: Runner = _run) -> dict[str, bool]:
    """Which PACKAGES the *media* interpreter can import. The dashboard may run on a different Python than the video
    tools, so ask that interpreter (settings ``python_media``) instead of looking at our own ``sys.path``."""
    if python and Path(python).exists() and Path(python).resolve() != Path(sys.executable).resolve():
        probe = ('import importlib.util as u, json; print(json.dumps({m: u.find_spec(m) is not None for m in %r}))'
                 % list(PACKAGES))
        out = run([python, '-c', probe], 60)
        m = re.search(r'\{.*\}', out)
        if m:
            return json.loads(m.group(0))
    found = {}
    for module in PACKAGES:
        try:
            found[module] = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found[module] = False
    return found


def package_checks(found: dict[str, bool]) -> list[Check]:
    return [Check(f'pkg:{m}', what, bool(found.get(m)), 'installed' if found.get(m) else 'not installed')
            for m, what in PACKAGES.items()]


def cli_checks(run: Runner = _run) -> list[Check]:
    try:
        from platform_paths import binaries
        from adb_ui import ADB as adb           # the same lookup the TikTok poster uses (single source of truth)
        bins = binaries()
    except Exception:          # a broken optional lookup must not break the scan
        bins, adb = {}, shutil.which('adb')
    adb = adb if adb and (Path(adb).exists() or shutil.which(adb)) else None
    # Manim lives in its own environment (it needs newer numpy than the media venv): work/manim_env
    manim_env = AGENCY.parent / 'manim_env' / ('Scripts/manim.exe' if WINDOWS else 'bin/manim')
    manim = str(manim_env) if manim_env.exists() else shutil.which('manim')
    return [
        Check('tool:manim', 'Manim (animated diagrams)', bool(manim), manim or 'not installed'),
        Check('cli:claude', 'Claude Code (writing, checks)', bool(bins.get('claude')), 'signed-in CLI found' if bins.get('claude') else 'not found'),
        Check('cli:codex', 'Codex (writing, AI images)', bool(bins.get('codex')), 'CLI found' if bins.get('codex') else 'not found'),
        Check('cli:adb', 'Android phone link (TikTok posting)', bool(adb), 'adb found' if adb else 'not found'),
    ]


VCREDIST_HINT = ('install Microsoft "Visual C++ Redistributable" (x64) from microsoft.com - a free runtime the AI '
                 'packages need; a PC that has only the x86 one cannot start them')


def runtime_check(python: str | None, run: Runner = _run) -> Check:
    """Installed is not enough: the AI runtime must START (22 Nov sandbox: torch was installed but could not load
    on a PC without the 64-bit Visual C++ runtime, while this scan said "installed")."""
    py = python if python and Path(python).exists() else sys.executable
    out = run([py, '-c', 'import torch, onnxruntime; from perth.perth_net.perth_net_implicit.perth_watermarker import PerthImplicitWatermarker; print("AI-RUNTIME-OK", torch.__version__)'], 180) or ''
    if 'AI-RUNTIME-OK' in out:
        return Check('runtime:ai', 'AI runtime starts (PyTorch, ONNX)', True, out.split('AI-RUNTIME-OK', 1)[1].strip()[:40])
    hint = VCREDIST_HINT if WINDOWS and ('193' in out or 'DLL' in out or 'Visual C++' in out) else (out.strip()[-120:] or 'did not start')
    return Check('runtime:ai', 'AI runtime starts (PyTorch, ONNX)', False, hint)


def model_checks() -> list[Check]:
    """Every model the editor uses (install_assets.py downloads and verifies them)."""
    try:
        import install_assets
        rows = install_assets.status()
    except Exception as exc:          # a broken check must never break the scan
        return [Check('models', 'AI models', False, f'could not check: {exc}'[:120])]
    return [Check(f'asset:{name}', what[:1].upper() + what[1:], have,
                  'installed' if have else ('not installed - run install_assets.py' if need else 'optional - not installed'))
            for name, what, need, have in rows if name != 'ffmpeg']


# ---------------------------------------------------------------------------------------------------------- scan
def _real_key(value) -> bool:
    """True for a real-looking stock key, False for a missing one or a placeholder text."""
    import re
    return bool(re.fullmatch(r'[A-Za-z0-9_-]{16,100}', str(value or '').strip()))


def scan(disk_path: str | os.PathLike | None = None, run: Runner = _run, settings: dict | None = None) -> DeviceProfile:
    """Detect the machine. Every probe has a fallback, so a missing tool shows up as a failed check, not a crash."""
    settings = media_settings() if settings is None else settings
    disk_path = Path(disk_path or settings.get('workspace') or PROJECT)
    if not disk_path.exists():
        disk_path = PROJECT
    free = round(shutil.disk_usage(disk_path).free / 2 ** 30, 1)
    gpu_list = gpus(run)
    cuda = has_cuda_gpu(gpu_list)
    ram = ram_gb(run)
    ff = ffmpeg_path(settings)
    enc = encoders(ff, gpu_list, run)

    checks = [
        Check('ram', 'Memory', None if ram is None else ram >= 8, f'{ram} GB' if ram else 'unknown', ram),
        Check('disk', 'Free disk space', free >= 20, f'{free} GB free on {disk_path.anchor or disk_path}', free),
        Check('gpu:cuda', 'NVIDIA GPU (CUDA)', cuda, ', '.join(gpu_list) or 'no GPU reported'),
        Check('ffmpeg', 'FFmpeg (video encoding)', bool(ff), ff or 'not found - install FFmpeg'),
        *[Check(f'enc:{name}', label, enc.get(name) == 'ok',
                ('works (test encode passed)' if name in HARDWARE_VENDOR else 'available') if enc.get(name) == 'ok'
                else enc.get(name, 'not in this FFmpeg build' if ff else 'needs FFmpeg')) for name, label in ENCODERS.items()],
        Check('whisper_model', 'Whisper model files', bool(settings.get('whisper_model') and Path(settings['whisper_model']).exists()),
              'downloaded' if settings.get('whisper_model') else 'not configured'),
        Check('model:cutout', 'Cut-out model (pop-out effect)',
              (PROJECT / 'work' / 'comic_pipeline' / 'models' / 'rembg' / 'isnet-general-use.onnx').exists(),
              'installed' if (PROJECT / 'work' / 'comic_pipeline' / 'models' / 'rembg' / 'isnet-general-use.onnx').exists()
              else 'not installed - those shots use a normal camera move instead'),
        Check('font', 'Caption font', bool(settings.get('font') and Path(settings['font']).exists()), settings.get('font') or 'not configured'),
        Check('stock_key', 'Free stock-footage key (Pexels/Pixabay)', bool(_real_key(settings.get('pexels_key')) or _real_key(settings.get('pixabay_key'))),
              'configured' if (_real_key(settings.get('pexels_key')) or _real_key(settings.get('pixabay_key'))) else 'not configured'),
        *package_checks(installed_packages(settings.get('python_media'), run)),
        runtime_check(settings.get('python_media'), run),
        *model_checks(),
        *cli_checks(run),
    ]
    return DeviceProfile(os=f'{platform.system()} {platform.release()}', cpu=cpu_name(run), cores=physical_cores(run),
                         threads=os.cpu_count(), ram_gb=ram, gpus=gpu_list, cuda=cuda, disk_free_gb=free,
                         disk_path=str(disk_path), checks=checks)
