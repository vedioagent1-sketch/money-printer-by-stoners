"""Utilities shared by the factory sections."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING, Any, Callable, cast

if TYPE_CHECKING:
    from PIL.Image import Image

# FACTORY_SETTINGS points at another settings file (the automatic tests use their own, never the owner's)
SETTINGS_PATH = Path(os.environ.get('FACTORY_SETTINGS')
                     or Path(__file__).resolve().parents[3] / 'plugins/video-factory/settings.json')


def settings(path: Path | None = None) -> dict[str, object]:
    """Read the current local settings only when a caller needs them."""
    try:
        return cast(dict[str, object], json.loads((path or SETTINGS_PATH).read_text(encoding='utf-8-sig')))
    except FileNotFoundError:
        return {}


def write_private_text(path: Path, data: str) -> None:
    """Replace a credential file atomically with an owner-only file on POSIX."""
    file = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                       prefix=f'.{path.name}.', delete=False)
    temporary = Path(file.name)
    try:
        with file:
            file.write(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def slug(text: str, *, separator: str = '_', limit: int = 60, fallback: str = '',
         trim_after_cut: bool = False) -> str:
    value = re.sub(r'[^a-z0-9]+', separator, text.lower())
    value = value[:limit].strip(separator) if trim_after_cut else value.strip(separator)[:limit]
    return value or fallback


def duration(path: str | Path, ffprobe: str = 'ffprobe', *, invalid: float | None = None) -> float:
    result = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration',
                             '-of', 'csv=p=0', str(path)], capture_output=True, text=True)
    try:
        return float(result.stdout.strip())
    except ValueError:
        if invalid is None:
            raise
        return invalid


def pid_alive(pid: object, names: tuple[str, ...] = ('python', 'ffmpeg', 'ffprobe')) -> bool:
    try:
        process = int(str(pid))
    except (TypeError, ValueError):
        return False
    if process <= 0:
        return False
    if sys.platform == 'win32':
        result = subprocess.run(['tasklist', '/FI', f'PID eq {process}', '/FO', 'CSV', '/NH'],
                                capture_output=True, text=True)
        return any(len(row) > 1 and row[1] == str(process) and
                   (not names or any(name in row[0].lower() for name in names))
                   for row in csv.reader(io.StringIO(result.stdout)))
    try:
        os.kill(process, 0)
        return True
    except OSError:
        return False


def ahash(image: Image, size: int = 16) -> tuple[bool, ...]:
    pixels = tuple(image.convert('L').resize((size, size)).getdata())
    mean = sum(pixels) / len(pixels)
    return tuple(pixel > mean for pixel in pixels)


class AIOutputError(RuntimeError):
    """The AI answered, but not with valid JSON of the required shape (after one corrective retry)."""


def ask_json(prompt: str, validate: Callable[[Any], list[str]], *, ask: Callable[..., Any] | None = None,
             **options: Any) -> Any:
    """One AI call through the owner's approved CLI wrapper (studio.pro.ai.ask: quota limits become waits there),
    strict validation of the parsed JSON, and at most ONE corrective retry that quotes the problems. Never invents a
    result: a second invalid answer raises AIOutputError (the stage's normal retry / hold rules apply)."""
    if ask is None:
        from studio.pro import ai
        ask = ai.ask
    data: Any = None
    problems: list[str] = []
    for attempt in range(2):
        text = prompt if attempt == 0 else (
            prompt + '\n\nYOUR PREVIOUS ANSWER WAS INVALID. Fix exactly these problems and resend the complete JSON:\n- '
            + '\n- '.join(problems[:12]))
        try:
            data = ask(text, **options)
        except RuntimeError as exc:
            if 'bad JSON' not in str(exc) or attempt:
                raise
            problems = [f'the answer was not valid JSON ({str(exc)[:160]})']
            continue
        problems = validate(data)
        if not problems:
            return data
    raise AIOutputError('AI answer invalid after one corrective retry: ' + '; '.join(problems[:6]))
