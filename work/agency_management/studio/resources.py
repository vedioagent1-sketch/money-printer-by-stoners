"""Things a stage needs that are not the video's fault when missing: the phone, the browser, the CPU, the AI quota.

Rule (patched by hand three times in one week): a missing resource makes the stage WAIT. It never uses up a try.
"""
import csv
import glob
import io
import re
import socket
import subprocess
import sys
import time
from pathlib import Path


class Wait(Exception):
    """Raised by a step when it cannot run yet (phone unplugged, browser down, narration not recorded...)."""


# error texts from the old scripts that mean "a resource is missing", not "the video is broken"
WAIT_RX = re.compile(r'phone not connected|no devices/emulators|device offline|device unauthorized|'
                     r'127\.0\.0\.1:9010.*(?:refused|actively refused|timed out)|'
                     r'(?:refused|actively refused).*127\.0\.0\.1:9010|WinError 10061|'
                     # the network itself is down (27 Nov audit): wait for it instead of spending the stage's tries
                     r'Temporary failure in name resolution|Name or service not known|Network is unreachable|'
                     r'No route to host|getaddrinfo failed|Connection reset by peer', re.I | re.S)


def is_wait(text):
    return bool(WAIT_RX.search(text or ''))


def pid_alive(pid, names=('python', 'ffmpeg', 'ffprobe')):
    from sections.common import pid_alive as check_process
    return check_process(pid, names)


def port_open(host, port, timeout=2):
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


# ---- the checks (each returns None when free, or the reason to wait) ----
def check_browser():
    return None if port_open('127.0.0.1', 9010) else 'browser (BrowserOS neo) is not running'


def check_phone():
    from . import legacy
    try:
        return None if legacy.adb().device() else 'phone not connected'
    except Exception as e:
        return f'phone check failed: {str(e)[:80]}'


GIB = 1024 ** 3
MEMORY_DEFER_GIB = 6.0      # measured 26 Nov: Chatterbox voice peaks at 6.6-6.9 GB RSS (EN/DE) - plus the OS
DISK_BLOCK_GB = 30.0        # decimal GB, like `df -H`


def available_memory():
    """MemAvailable in bytes, or None when the platform cannot tell (never a reason to block)."""
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    if sys.platform == 'win32':
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong), ('ullTotalPhys', ctypes.c_ulonglong),
                        ('ullAvailPhys', ctypes.c_ulonglong), ('ullTotalPageFile', ctypes.c_ulonglong),
                        ('ullAvailPageFile', ctypes.c_ulonglong), ('ullTotalVirtual', ctypes.c_ulonglong),
                        ('ullAvailVirtual', ctypes.c_ulonglong), ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        st = MemoryStatus()
        st.dwLength = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):     # type: ignore[attr-defined]
            return int(st.ullAvailPhys)
    return None


def check_admission(cfg, memory=None, disk=None):
    """New heavy work waits while free memory or disk is too low (a running job is never stopped)."""
    import shutil
    mem = available_memory() if memory is None else memory
    if mem is not None and mem < MEMORY_DEFER_GIB * GIB:
        return f'waiting for free memory: {mem / GIB:.1f} GiB available, heavy work needs {MEMORY_DEFER_GIB:.0f} GiB'
    try:
        free = shutil.disk_usage(str(cfg.root)).free if disk is None else disk
    except OSError:
        free = None
    if free is not None and free < DISK_BLOCK_GB * 1e9:
        return f'waiting for disk space: {free / 1e9:.0f} GB free, new work needs {DISK_BLOCK_GB:.0f} GB'
    return None


def check_cpu(cfg):
    """Busy while the OLD factory renders (its render.lock pids): the shadow run must never slow live posting.
    Also waits (never fails) while free memory or disk is below the admission limits."""
    why = check_admission(cfg)
    if why:
        return why
    for pattern in cfg.foreign_locks or []:
        for lock in glob.glob(pattern):
            try:
                pid = Path(lock).read_text(encoding='utf-8').strip()
            except OSError:
                continue
            if pid_alive(pid):
                return f'live factory is rendering ({Path(lock).parent.name})'
    return None


def check_ai(cfg):
    from .state import read_json
    import datetime as dt
    lim = read_json(cfg.studio_dir / 'limits.json', {}) or {}
    until = lim.get('until')
    if until and dt.datetime.fromisoformat(until) > dt.datetime.now():
        return f"usage limit ({lim.get('host', 'AI')}) until {until[:16].replace('T', ' ')}"
    return None


# ---- the internet: checked by the system itself, never guessed from a failed picture or AI call ----
ONLINE_HOSTS = (('chatgpt.com', 443), ('api.anthropic.com', 443), ('1.1.1.1', 443))
ONLINE_NEEDS = {'browser', 'ai', 'net'}     # stages that need these also need the internet
OFFLINE = 'no internet connection - online work waits and continues by itself when the connection is back'
_online: dict = {'at': -1e9, 'why': None}


def check_internet(cache_seconds=15):
    """None when the internet is reachable (any of ONLINE_HOSTS answers), else the reason to wait. Cached briefly so
    a tick or a burst of picture requests asks the network once."""
    now = time.monotonic()
    if now - _online['at'] >= cache_seconds:
        ok = any(port_open(host, port, timeout=3) for host, port in ONLINE_HOSTS)
        _online.update(at=now, why=None if ok else OFFLINE)
    return _online['why']


def check(name, cfg, checks=None):
    """Reason the resource is unavailable, or None. `checks` lets tests swap the hardware checks for fakes."""
    checks = checks or {}
    if name in ONLINE_NEEDS:
        why = checks['internet']() if 'internet' in checks else check_internet()
        if why:
            return why
    if name in checks:
        return checks[name]()
    if name == 'browser':
        return check_browser()
    if name == 'phone':
        return check_phone()
    if name == 'cpu':
        return check_cpu(cfg)
    if name == 'ai':
        return check_ai(cfg)
    return None
