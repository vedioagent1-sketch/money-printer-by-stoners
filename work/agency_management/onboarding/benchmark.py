"""Benchmark one representative task in isolation and record what it really costs on this machine.

Each run measures elapsed time, peak memory of the task process, temporary disk used, and whether the output is
valid. It runs at below-normal priority in its own temporary folder, and refuses to start while this installation is
rendering (production always comes first). A short sample proves a capability exists; ``minutes_per_video`` comes
from a full representative job (a pilot), which the evidence registry records separately.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from .device import ffmpeg_path, media_settings
from .models import now_iso


class Busy(RuntimeError):
    pass


def _peak_mb(proc: subprocess.Popen) -> float | None:
    """Peak working set of a finished child (Windows: GetProcessMemoryInfo on its still-open handle)."""
    if os.name == 'nt':
        class PMC(ctypes.Structure):
            _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong), ('PeakWorkingSetSize', ctypes.c_size_t),
                        ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaPagedPoolUsage', ctypes.c_size_t), ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaNonPagedPoolUsage', ctypes.c_size_t), ('PagefileUsage', ctypes.c_size_t),
                        ('PeakPagefileUsage', ctypes.c_size_t)]
        pmc = PMC(cb=ctypes.sizeof(PMC))
        try:
            if ctypes.windll.psapi.GetProcessMemoryInfo(int(proc._handle), ctypes.byref(pmc), pmc.cb):
                return round(pmc.PeakWorkingSetSize / 2 ** 20, 1)
        except (AttributeError, OSError):
            return None
        return None
    import resource
    return round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / (1024 if sys.platform != 'darwin' else 2 ** 20), 1)


def _du(folder: Path) -> float:
    return round(sum(p.stat().st_size for p in folder.rglob('*') if p.is_file()) / 2 ** 20, 1)


def measure(cmd: list[str], workdir: Path, check: Callable[[Path], bool], timeout: float = 900) -> dict:
    flags = (subprocess.BELOW_NORMAL_PRIORITY_CLASS | getattr(subprocess, 'CREATE_NO_WINDOW', 0)) if os.name == 'nt' else 0
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, cwd=str(workdir), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=flags)
    except OSError:                                  # the tool is not installed: a result, not a crash
        return {'ok': False, 'error': f'{Path(cmd[0]).name} not found - install it first', 'seconds': 0.0}
    try:
        _, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        _, err = proc.communicate()
        return {'ok': False, 'error': f'timed out after {timeout:.0f} s', 'seconds': round(time.time() - t0, 1)}
    result = {'ok': proc.returncode == 0 and check(workdir), 'seconds': round(time.time() - t0, 1),
              'peak_ram_mb': _peak_mb(proc), 'temp_disk_mb': _du(workdir)}
    if proc.returncode:
        result['error'] = (err or b'').decode('utf-8', 'replace').strip().splitlines()[-1:][0][:200] if err else f'exit {proc.returncode}'
    return result


def _encode(codec: str) -> Callable[[Path], tuple[list[str], Callable[[Path], bool]]]:
    def task(workdir: Path):
        ff = ffmpeg_path(media_settings()) or 'ffmpeg'
        out = workdir / 'out.mp4'
        cmd = [ff, '-hide_banner', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=30:duration=10',
               '-c:v', codec, '-pix_fmt', 'yuv420p', '-y', str(out)]
        return cmd, lambda d: out.exists() and out.stat().st_size > 50_000
    return task


# Representative tasks: what a vertical Short's render does most - encode 10 s of 1080x1920 video.
TASKS = {
    'encode_h264_software': ('10 s of 1080x1920 video, H.264 software', _encode('libx264')),
    'encode_h264_quicksync': ('10 s of 1080x1920 video, H.264 Intel Quick Sync', _encode('h264_qsv')),
    'encode_h264_nvenc': ('10 s of 1080x1920 video, H.264 NVIDIA', _encode('h264_nvenc')),
}


def run(task_id: str, results_file: Path, production_busy: Callable[[], bool] = lambda: False) -> dict:
    if task_id not in TASKS:
        raise KeyError(task_id)
    if production_busy():
        raise Busy('production is rendering - benchmarks wait so they never slow a real video')
    what, build = TASKS[task_id]
    workdir = Path(tempfile.mkdtemp(prefix='bench_'))
    try:
        cmd, check = build(workdir)
        result = {'task': task_id, 'what': what, 'at': now_iso(), **measure(cmd, workdir, check)}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    saved = json.loads(results_file.read_text(encoding='utf-8')) if results_file.exists() else {}
    saved.setdefault(task_id, []).append(result)
    results_file.parent.mkdir(parents=True, exist_ok=True)
    results_file.write_text(json.dumps(saved, indent=1), encoding='utf-8')
    return result


def production_busy(data_root: Path) -> bool:
    """True while this installation's engine holds the CPU (studio/runner.py writes cpu_busy.lock)."""
    lock = Path(data_root) / '_studio' / 'cpu_busy.lock'
    if not lock.exists():
        return False
    try:
        pid = int(lock.read_text().strip())
    except ValueError:
        return False
    if os.name == 'nt':
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False
