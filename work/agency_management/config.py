"""Personal settings live in config.local.json (never committed). See config.example.json for the fields.

A fresh checkout has no config.local.json yet. Everything that does not act on a real channel - tests, the dashboard,
channel setup, pilots - still works (``CONFIGURED`` is False). Code that would act on the owner's channel (upload,
analytics) calls ``require()`` first, which stops with clear instructions instead of using placeholder values.
"""
import json
import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_LOCAL = _HERE / 'config.local.json'

_KEYS = {'CHANNEL': ('youtube_channel_id', ''), 'TIKTOK_HANDLE': ('tiktok_handle', ''),
         'CHANNEL_NAME': ('channel_name', 'My Channel'), 'VOICE_NAME': ('elevenlabs_voice', '')}


def _read_local():
    if not _LOCAL.is_file():
        return {}
    return json.loads(_LOCAL.read_text(encoding='utf-8-sig'))


def __getattr__(name):
    if name == 'CONFIGURED':
        return _LOCAL.is_file()
    if name == 'CFG':
        return _read_local()
    if name in _KEYS:
        field, fallback = _KEYS[name]
        return _current('CFG').get(field, fallback)
    raise AttributeError(name)


def _current(name):
    return globals()[name] if name in globals() else __getattr__(name)


class NotConnected(RuntimeError):
    """No real channel is connected yet. A normal exception, so callers that can carry on without the channel
    (e.g. the writer asking for past views) catch it; a script run on its own still stops with this message."""


def require() -> None:
    """Refuse unless a real channel is connected (an ID that YouTube issues always looks like UC + 22 characters)."""
    if not _current('CONFIGURED'):
        raise NotConnected(f'No channel connected: copy config.example.json to {_LOCAL.name} and fill in your values.')
    if not re.fullmatch(r'UC[\w-]{22}', _current('CHANNEL') or ''):
        raise NotConnected(f'{_LOCAL.name}: youtube_channel_id must be your channel ID (starts with UC, 24 characters).')
