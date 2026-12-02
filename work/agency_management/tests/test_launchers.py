"""One install and one start script per system at the top of the repo, and nothing else (owner, 3 Dec 2026: no mess
for new users). Unix scripts must keep LF line endings (a CRLF script does not run on a Mac); Windows ones CRLF."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
UNIX = ['install.sh', 'start.sh', 'Install.command', 'Start.command']
WINDOWS = ['Install.bat', 'Start.bat']


def test_exactly_one_install_and_one_start_script_per_system():
    scripts = sorted(p.name for p in ROOT.iterdir() if p.suffix in ('.sh', '.command', '.bat'))
    assert scripts == sorted(UNIX + WINDOWS)
    assert not list((ROOT / 'work' / 'agency_management').glob('*.command'))
    assert not list((ROOT / 'work' / 'agency_management').glob('*.bat'))


def test_line_endings_are_fixed_per_system():
    rules = (ROOT / '.gitattributes').read_text()
    assert '*.sh text eol=lf' in rules and '*.command text eol=lf' in rules and '*.bat text eol=crlf' in rules
    for name in UNIX:
        text = (ROOT / name).read_bytes()
        assert text.startswith(b'#!') and b'\r' not in text, name


@pytest.mark.skipif(sys.platform == 'win32', reason='bash scripts')
@pytest.mark.parametrize('name', UNIX)
def test_unix_scripts_parse(name):
    assert subprocess.run(['bash', '-n', str(ROOT / name)]).returncode == 0


def test_mac_double_click_files_run_the_shared_scripts():
    assert 'install.sh' in (ROOT / 'Install.command').read_text()
    assert 'start.sh' in (ROOT / 'Start.command').read_text()
    assert 'Start.bat' in (ROOT / 'Install.bat').read_text()


@pytest.mark.skipif(sys.platform == 'win32', reason='bash scripts')
def test_start_without_install_says_what_to_do(tmp_path):
    (tmp_path / 'work' / 'agency_management').mkdir(parents=True)
    script = tmp_path / 'start.sh'
    script.write_bytes((ROOT / 'start.sh').read_bytes())
    p = subprocess.run(['bash', str(script)], capture_output=True, text=True, env={**os.environ, 'NO_OPEN': '1'})
    assert p.returncode == 1 and 'run ./install.sh first' in p.stdout
