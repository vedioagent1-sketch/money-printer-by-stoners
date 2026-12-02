"""The voice library needs pkuseg, which builds from source on Python 3.12: its build needs numpy and Cython installed
first and visible (no isolated build). Both installers must do that before the main requirements (found 26 Nov 2026:
a fresh install on Python 3.12 stopped with 'No module named numpy' while building pkuseg)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def lines(name):
    return [line for line in (ROOT / name).read_text(encoding='utf-8').splitlines() if 'pip install' in line]


def order(name):
    found = lines(name)
    build = next(i for i, line in enumerate(found) if 'cython' in line and 'numpy' in line)
    pkuseg = next(i for i, line in enumerate(found) if 'pkuseg' in line)
    reqs = next(i for i, line in enumerate(found) if '-r requirements.txt' in line)
    assert build < pkuseg < reqs, found
    assert '--no-build-isolation' in found[pkuseg]


def test_linux_and_mac_installer_builds_pkuseg_before_the_requirements():
    order('install.sh')


def test_windows_installer_builds_pkuseg_before_the_requirements():
    order('Install.bat')
