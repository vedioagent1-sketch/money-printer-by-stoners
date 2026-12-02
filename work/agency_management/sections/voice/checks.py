import struct
from pathlib import Path

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT


def _wav(path: Path) -> tuple[float, int]:
    with path.open('rb') as f:
        header = f.read(12)
        if len(header) != 12:
            raise ValueError('short header')
        riff, size, wave = struct.unpack('<4sI4s', header)
        end = size + 8
        if riff != b'RIFF' or wave != b'WAVE' or end < 12 or end > path.stat().st_size:
            raise ValueError('invalid RIFF')
        fmt: tuple[int, int, int, int, int, int] | None = None
        data_size: int | None = None
        while f.tell() + 8 <= end:
            chunk, length = struct.unpack('<4sI', f.read(8))
            start = f.tell()
            next_pos = start + length + (length & 1)
            if next_pos > end:
                raise ValueError('truncated chunk')
            if chunk == b'fmt ':
                if length < 16 or fmt is not None:
                    raise ValueError('invalid format')
                fmt = struct.unpack('<HHIIHH', f.read(16))
            elif chunk == b'data':
                if data_size is not None:
                    raise ValueError('duplicate data')
                data_size = length
            f.seek(next_pos)
        if f.tell() != end or fmt is None or not data_size:
            raise ValueError('missing audio')
        tag, channels, rate, byte_rate, align, bits = fmt
        if (tag, bits) not in ((1, 8), (1, 16), (1, 24), (1, 32), (3, 32), (3, 64)):
            raise ValueError('unsupported audio format')
        if not channels or not rate or align != channels * (bits // 8) or byte_rate != rate * align or data_size % align:
            raise ValueError('invalid audio geometry')
        return data_size / byte_rate, channels


def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage not in (None, 'voice') or (ctx.stage is None and not (ctx.folder / 'narration.wav').is_file()):
        return result
    try:
        duration, channels = _wav(ctx.folder / 'narration.wav')
    except (OSError, ValueError, struct.error):
        issues.append(Problem('error', 'The narration is not a readable WAV with audio data', 'Generate the narration again as PCM or float WAV.'))
    else:
        if duration < 1:
            issues.append(Problem('error', 'The narration is shorter than one second', 'Generate the full spoken narration.'))
        job = ctx.record('pro_job.json')
        script = job.get('script')
        if isinstance(script, str) and duration > 0:
            pace = len(script.split()) / duration
            if not 1.6 <= pace <= 3.8:
                issues.append(Problem('warning', 'The narration may be too fast or too slow', 'Listen to the speech and check its pacing.'))
        if job.get('format') == 'short' and duration > 180:
            issues.append(Problem('hold', 'The Short narration exceeds 180 seconds', 'Shorten the script and regenerate the voice.'))
        if channels > 2:
            issues.append(Problem('warning', 'The narration has more than two audio channels', 'Use mono or stereo narration.'))
    return CheckResult(result.section, tuple(issues))
