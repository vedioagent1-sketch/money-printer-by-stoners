"""Execution entry points for the voice section."""
import subprocess
from pathlib import Path

from sections.engine.context import Ctx, _pro_job
from sections.platform.paths import add_import_paths
from studio import legacy
from studio.resources import Wait
from studio.state import write_json


def voice(ctx: Ctx) -> str:
    """Narration with the free local voice (Chatterbox, German for TikTok copies): make_video.narrate()."""
    job = ctx.job()
    if job.get('narration'):
        if not Path(job['narration']).exists():
            raise RuntimeError(f"recorded narration missing: {job['narration']}")
        return 'uses the recorded narration'
    if job.get('format') == 'long' and job.get('voice') not in (None, '', 'chatterbox'):
        raise Wait('waiting for explicitly requested narration')
    out = ctx.dir / 'narration.wav'
    out.unlink(missing_ok=True)                     # a half-written file from a killed try
    legacy.make_video().narrate(job, ctx.dir)
    if not out.exists() or out.stat().st_size < 10_000:
        raise RuntimeError('narration.wav was not written')
    return f'narration.wav {out.stat().st_size // 1024} KB'


def voice_pro(ctx: Ctx) -> str:
    """Chatterbox narration (old code), then cut the silence at the start: the voice must begin at once (item 1)."""
    job = _pro_job(ctx)
    path = ctx.dir / 'pro_job.json'
    if not path.exists():
        write_json(path, job)
    ctx.st['job'] = str(path)
    wav = ctx.dir / 'narration.wav'
    if job.get('format') == 'long' and job.get('voice') == 'elevenlabs' and not job.get('narration'):
        dw = legacy.daily_writer()
        # Commit the free fallback first: a crashed worker must never submit the same paid generation twice.
        job['voice'] = 'chatterbox'
        write_json(path, job)
        if ctx.dir.is_relative_to(dw.ROOT / 'outputs' / 'Daily') and not (dw.HERE / 'ElevenLabs_PAUSED').exists():
            try:
                take, left = dw.record_long(job['script'], str(ctx.dir / 'elevenlabs.mp3'))
                secs = dw.duration(take)
                if not 300 <= secs <= 480:
                    raise RuntimeError(f'narration {secs:.0f}s outside 5-8 min')
                job.update(narration=take, voice='elevenlabs')
                write_json(path, job)
                dw.log(event='intake', id=f'{ctx.dir.name}: ElevenLabs narration ready, {left} credits left')
            except Exception as exc:
                dw.log(event='writer_error', step='elevenlabs', error=str(exc)[:250])
    note = voice(ctx)
    if job.get('narration') and Path(job['narration']).resolve() != wav.resolve():
        add_import_paths()
        import comic_video as cv
        subprocess.run([cv.FF, '-v', 'error', '-i', job['narration'], '-vn', '-c:a', 'pcm_s16le',
                        '-y', str(wav)], check=True)
    if wav.exists():
        add_import_paths()
        import comic_video as cv
        tmp = ctx.dir / 'narration.trim.wav'
        subprocess.run([cv.FF, '-v', 'error', '-i', str(wav), '-af',
                        'silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.06', '-y', str(tmp)], check=True)
        lead = cv.duration(str(wav)) - cv.duration(str(tmp))
        tmp.replace(wav)
        note += f', {lead:.2f} s silence cut at the start'
    return note


def narration_v2(ctx: Ctx, command: str) -> dict[str, object]:
    """documentary_v2 (Phase 8.5): run studio.pro.narration_v2 <command> in the factory runtime; returns its report."""
    import json
    py = ctx.cfg.get('python') or str(legacy.venv_python())
    p = subprocess.run([py, '-W', 'ignore', '-m', 'studio.pro.narration_v2', command, str(ctx.dir)], capture_output=True,
                       text=True, encoding='utf-8', errors='replace', cwd=str(legacy.AGENCY))
    ctx.log(f'{command}.narration.log', f'--- stdout\n{p.stdout}\n--- stderr\n{p.stderr}\n[exit {p.returncode}]\n')
    if p.returncode:
        tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or ['']
        raise RuntimeError(f'narration_v2 {command} failed: {tail[0][:400]}')
    lines = p.stdout.strip().splitlines()
    return json.loads(lines[-1]) if lines else {}
