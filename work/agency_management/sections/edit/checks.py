import hashlib
import math
import re

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT


def _positive(value: object) -> bool:
    if type(value) not in (float, int):
        return False
    try:
        return isinstance(value, (int, float)) and math.isfinite(value) and value > 0
    except OverflowError:
        return False


def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    video = ctx.folder / 'video.mp4'
    if not video.is_file():
        if 'video.mp4' in ctx.declared_outputs or ctx.stage in ('edit', 'render'):
            issues.append(Problem('error', 'The rendered MP4 is missing', 'Render the video again.'))
        return CheckResult(result.section, tuple(issues))
    if not (ctx.folder / 'media_probe.json').is_file():
        issues.append(Problem('warning' if ctx.stage is None else 'error', 'The MP4 has no saved media probe', 'Run the render worker media check again.'))
        return CheckResult(result.section, tuple(issues))
    probe = ctx.record('media_probe.json')
    duration, size = probe.get('duration_s'), probe.get('size_bytes')
    if not _positive(duration) or type(size) is not int or size <= 0:
        issues.append(Problem('error', 'The MP4 has no valid duration or size', 'Render the video again from the storyboard.'))
    for key in ('width', 'height'):
        value = probe.get(key)
        if type(value) is not int or value <= 0:
            issues.append(Problem('error', 'The MP4 has invalid picture dimensions', 'Render the video with valid dimensions.'))
            break
    streams = probe.get('streams')
    types: set[str] = set()
    if isinstance(streams, list):
        for stream in streams:
            if isinstance(stream, dict):
                kind, codec = stream.get('codec_type'), stream.get('codec_name')
                if isinstance(kind, str) and isinstance(codec, str) and codec.strip():
                    types.add(kind)
    for required in ('video', 'audio'):
        if required not in types:
            issues.append(Problem('error', f'The MP4 has no valid {required} stream', f'Render again and include the {required} stream.'))
    expected = probe.get('video_sha256')
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        issues.append(Problem('error', 'The media probe has no valid video fingerprint', 'Run the media probe again.'))
    else:
        try:
            with video.open('rb') as stream_file:
                actual = hashlib.file_digest(stream_file, 'sha256').hexdigest()
            if expected != actual or (type(size) is int and size != video.stat().st_size):
                issues.append(Problem('error', 'The saved media probe belongs to an older render', 'Probe the current MP4 again.'))
        except OSError:
            issues.append(Problem('error', 'The MP4 cannot be read', 'Check the rendered file and rerender if needed.'))
    return CheckResult(result.section, tuple(issues))
