import subprocess
import sys

from studio.runner_lock import exclusive_runner


def test_runner_guard_excludes_a_second_process_and_releases_on_close(tmp_path):
    command = [
        sys.executable, '-c',
        'import sys\nfrom pathlib import Path\nfrom studio.runner_lock import exclusive_runner\n'
        'with exclusive_runner(Path(sys.argv[1])):\n    pass',
        str(tmp_path),
    ]
    with exclusive_runner(tmp_path):
        blocked = subprocess.run(command, capture_output=True, text=True, timeout=10)
        assert blocked.returncode != 0
        assert 'another studio runner owns this data directory' in blocked.stderr
    assert subprocess.run(command, capture_output=True, timeout=10).returncode == 0
