"""Worker-only media inspection; never import this from a gate."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile


def _hash(path: Path) -> str:
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def write_media_probe(video: Path, ffprobe: str) -> dict[str, object]:
    video = video.resolve(strict=True)
    original = video.stat()
    fingerprint = _hash(video)
    response = subprocess.run(
        [ffprobe, '-v', 'error', '-show_entries',
         'format=duration,size:stream=codec_type,codec_name,width,height',
         '-of', 'json', str(video)],
        capture_output=True, text=True, check=True, timeout=15,
    )
    detail: object = json.loads(response.stdout)
    if not isinstance(detail, dict):
        raise ValueError('Invalid FFprobe result')
    info, streams = detail.get('format'), detail.get('streams')
    if not isinstance(info, dict) or not isinstance(streams, list):
        raise ValueError('Missing media details')
    raw_duration = info.get('duration')
    raw_size = info.get('size')
    if not isinstance(raw_duration, (str, float, int)) or isinstance(raw_duration, bool):
        raise ValueError('Invalid duration')
    if not isinstance(raw_size, (str, int)) or isinstance(raw_size, bool):
        raise ValueError('Invalid size')
    duration, size = float(raw_duration), int(raw_size)
    if not math.isfinite(duration) or duration <= 0 or size <= 0 or size != original.st_size:
        raise ValueError('Invalid media duration or size')
    width = height = 0
    output_streams: list[dict[str, str]] = []
    for stream in streams:
        if not isinstance(stream, dict):
            raise ValueError('Invalid media stream')
        kind, codec = stream.get('codec_type'), stream.get('codec_name')
        if kind not in ('video', 'audio'):
            continue
        if not isinstance(kind, str) or not isinstance(codec, str) or not codec.strip():
            raise ValueError('Missing stream codec')
        output_streams.append({'codec_type': kind, 'codec_name': codec})
        if kind == 'video' and not width:
            w, h = stream.get('width'), stream.get('height')
            if type(w) is not int or type(h) is not int or w <= 0 or h <= 0:
                raise ValueError('Invalid video dimensions')
            width, height = w, h
    if not width or not height or {s['codec_type'] for s in output_streams} != {'video', 'audio'}:
        raise ValueError('Missing required media streams')
    current = video.stat()
    if (current.st_size, current.st_mtime_ns, current.st_ino) != (original.st_size, original.st_mtime_ns, original.st_ino) or _hash(video) != fingerprint:
        raise ValueError('Video changed during media inspection')
    result: dict[str, object] = {'video_sha256': fingerprint, 'duration_s': duration,
                                 'size_bytes': size, 'width': width, 'height': height,
                                 'streams': output_streams}
    temp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=video.parent,
                                         prefix='.media_probe-', suffix='.tmp', delete=False) as f:
            temp = Path(f.name)
            json.dump(result, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(video.parent / 'media_probe.json')
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return result
