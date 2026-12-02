"""The German voice files the installer downloads must be the ones the pinned chatterbox-tts loads (26 Nov 2026: the
installer fetched the v2 files t3_mtl23ls_v2 + grapheme table while pip resolved 0.1.3, which loads t3_23lang +
mtl_tokenizer.json, so every German narration failed). Also: every voice file is SHA-256 pinned to a fixed revision."""
import importlib.util
import re
from pathlib import Path

import install_assets

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / 'plugins' / 'video-factory' / 'helpers' / 'tts_chatterbox.py'
LOADED_BY_0_1_3 = {'ve.pt', 't3_23lang.safetensors', 's3gen.pt', 'mtl_tokenizer.json', 'conds.pt', 'Cangjie5_TC.json'}


def files():
    return install_assets.ASSETS['voice_multi'][2]


def test_requirements_pin_the_voice_package_the_files_belong_to():
    req = (ROOT / 'requirements.txt').read_text(encoding='utf-8')
    assert re.search(r'^chatterbox-tts==0\.1\.3\b', req, re.M)
    assert {d.name for _u, d, _h in files()} == LOADED_BY_0_1_3


def test_voice_files_are_pinned_to_a_revision_and_hash():
    for url, _d, sha in files():
        assert f'/resolve/{install_assets.CHATTERBOX_REV}/' in url and re.fullmatch(r'[0-9a-f]{40}', install_assets.CHATTERBOX_REV)
        assert sha and re.fullmatch(r'[0-9a-f]{64}', sha), url


def test_helper_checks_for_a_file_the_installer_downloads():
    checked = re.search(r"local / '([^']+)'\)\.exists\(\)", HELPER.read_text(encoding='utf-8')).group(1)
    assert checked in {d.name for _u, d, _h in files()}


def test_installed_package_loads_exactly_these_files():
    """Where the voice package is installed (the factory's own environment), read what it really loads."""
    spec = importlib.util.find_spec('chatterbox')
    if spec is None:
        import pytest
        pytest.skip('chatterbox-tts not installed in this environment')
    src = (Path(spec.origin).parent / 'mtl_tts.py').read_text(encoding='utf-8')
    loaded = set(re.findall(r'ckpt_dir / "([^"]+)"', src))
    assert loaded <= LOADED_BY_0_1_3, loaded - LOADED_BY_0_1_3
