"""Cross-platform tool lookup (Windows + macOS + Linux). Bundled Windows tools win when present; otherwise the
system install is used (macOS: `brew install ffmpeg android-platform-tools`)."""
import glob
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

WINDOWS = os.name == 'nt'


def venv_python(venv):
    """Interpreter inside a virtualenv folder, or the current interpreter if that venv does not exist."""
    p = Path(venv) / ('Scripts/python.exe' if WINDOWS else 'bin/python')
    return p if p.exists() else Path(sys.executable)


def tool(name, bundled=None):
    """Path to an executable: the bundled one if it exists, else whatever is on PATH, else the bare name."""
    if bundled and Path(bundled).exists():
        return str(bundled)
    return shutil.which(name) or name


def bundled_ffmpeg(name='ffmpeg'):
    """The ffmpeg/ffprobe that install_assets.py placed in work/comic_pipeline/tools (any version folder), or None.
    (The version folder used to be written into the code - a fresh install with a newer ffmpeg found nothing.)"""
    root = Path(__file__).resolve().parents[1] / 'comic_pipeline' / 'tools' / 'ffmpeg'
    found = sorted(root.glob(f'*/bin/{name}' + ('.exe' if WINDOWS else '')))
    return str(found[-1]) if found else None


def _newest(pattern):
    found = sorted(glob.glob(pattern), key=os.path.getmtime)
    return found[-1] if found else None


def binaries():
    """Paths to the signed-in writer CLIs (Claude Code, Codex): known app installs first, then PATH."""
    here = Path(__file__).resolve().parent
    codex_store = os.environ.get('CODEX_STORAGE', str(here.parents[3] / 'CodexStorage'))
    return {
        # Windows Store (MSIX) installs keep the real binary under Packages\...\LocalCache; the app has moved it
        # between updates, so check every known home (newest wins).
        'claude': _newest(os.path.expandvars(r'%LOCALAPPDATA%\Claude-Data\anthropicpbc.claude_*\claude-code\*\*\claude.exe'))
                  or _newest(os.path.expandvars(r'%LOCALAPPDATA%\Packages\AnthropicPBC.Claude_*\LocalCache\Roaming\Claude\claude-code\*\*\claude.exe'))
                  or _newest(os.path.expandvars(r'%APPDATA%\Claude\claude-code\*\*\claude.exe'))
                  or _newest(os.path.expanduser('~/Library/Application Support/Claude/claude-code/*/*/claude'))   # macOS app
                  or shutil.which('claude'),
        'codex': _newest(os.path.join(codex_store, 'OpenAI-Codex', 'bin', '*', 'codex.exe'))
                 or _newest(os.path.expandvars(r'%USERPROFILE%\.codex\.sandbox-bin\codex.exe'))
                 or shutil.which('codex'),
    }


def kill_tree(proc):
    """Force-stop a hung child process and its children, then reap it (Windows: taskkill /T; else its process group)."""
    if WINDOWS:
        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)   # the child must be started with start_new_session=True
        except (ProcessLookupError, PermissionError):
            proc.kill()
    proc.wait()
