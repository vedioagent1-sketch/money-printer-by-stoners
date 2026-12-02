"""A fresh checkout must import cleanly, and nothing may act on a placeholder channel."""
import pytest

import config


def test_fresh_checkout_imports_without_personal_settings(monkeypatch):
    monkeypatch.setattr(config, 'CONFIGURED', False)
    with pytest.raises(config.NotConnected, match='No channel connected'):
        config.require()


@pytest.mark.parametrize('channel', ['', 'YOUR_YOUTUBE_CHANNEL_ID (starts with UC...)', 'UC123'])
def test_placeholder_channel_ids_are_refused(monkeypatch, channel):
    monkeypatch.setattr(config, 'CONFIGURED', True)
    monkeypatch.setattr(config, 'CHANNEL', channel)
    with pytest.raises(config.NotConnected, match='channel ID'):
        config.require()


def test_settings_saved_by_notepad_still_load():
    """Windows Notepad and PowerShell save UTF-8 with a BOM; every reader of the owner-edited settings must accept it
    (a BOM made a pilot render crash on 21 Nov)."""
    from pathlib import Path
    repo = Path(config.__file__).resolve().parents[2]
    pattern = "settings.json').read_text(encoding=" + "'utf-8')"          # split so this file does not match itself
    bad = [str(p.relative_to(repo)) for p in repo.rglob('*.py') if '.venv' not in p.parts
           and pattern in p.read_text(encoding='utf-8', errors='replace')]
    assert not bad, f'read settings.json with utf-8-sig: {bad}'


def test_a_real_looking_channel_id_passes(monkeypatch):
    monkeypatch.setattr(config, 'CONFIGURED', True)
    monkeypatch.setattr(config, 'CHANNEL', 'UC' + 'a1B2c3D4e5F6g7H8i9J0k_')
    config.require()
