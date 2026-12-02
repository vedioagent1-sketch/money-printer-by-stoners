import os

import pytest

from studio.pro import render_scratch


def test_failed_job_releases_only_its_own_scratch(tmp_path):
    output = tmp_path / 'approved.mp4'
    output.write_text('evidence')
    with pytest.raises(ValueError, match='fixture failure'):
        with render_scratch.allocate(tmp_path) as (scratch, _):
            assert scratch.parent == tmp_path.resolve()
            (scratch / 'silent.mp4').write_text('temporary')
            if os.name == 'posix':
                assert render_scratch.reclaimable(tmp_path, minimum_age=0) == []
            raise ValueError('fixture failure')
    assert not scratch.exists()
    assert output.read_text() == 'evidence'


def test_storage_admission_creates_no_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(render_scratch.shutil, 'disk_usage', lambda _: type('Space', (), {'free': 1024})())
    with pytest.raises(RuntimeError, match='scratch admission'):
        with render_scratch.allocate(tmp_path):
            pytest.fail('admitted under the reserve')
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name != 'posix', reason='requires POSIX render lease')
def test_recovery_inventory_excludes_unmarked_and_symlinked_dirs(tmp_path):
    owned = tmp_path / '.v2-scratch-old'
    owned.mkdir(mode=0o700)
    (owned / render_scratch.LEASE).touch()
    link = tmp_path / '.v2-scratch-link'
    link.symlink_to(owned, target_is_directory=True)
    foreign = tmp_path / '.v2-scratch-unmarked'
    foreign.mkdir(mode=0o700)
    assert render_scratch.reclaimable(tmp_path, minimum_age=0) == [owned]
    assert owned.is_dir() and foreign.is_dir() and link.is_symlink()
