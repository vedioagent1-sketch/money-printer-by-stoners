"""Execution entry points for the edit section."""
from pathlib import Path
import subprocess
from sections.engine.context import Ctx, _tail
from studio import legacy
from studio.state import write_json


def effective_job(ctx: Ctx) -> Path:
    """The job as make_video.py should see it: our folder, and the narration from the voice stage."""
    job = ctx.job()
    job['out_dir'] = str(ctx.dir.parent)
    job['id'] = ctx.dir.name
    wav = ctx.dir / 'narration.wav'
    if not job.get('narration') and wav.exists():
        job['narration'] = str(wav)
    # the old dashboard shows every running make_video.py as a card named after its job file: a practice (shadow) run
    # is named SHADOW_<id> so it can't be mistaken for live work
    name = f'SHADOW_{ctx.dir.name}.json' if not ctx.cfg.on('publish') else f'{ctx.dir.name}.json'
    path = ctx.dir / name
    write_json(path, job)
    return path


def refresh_media_probe(folder: Path) -> dict[str, object]:
    """After FFmpeg finished: measure the fresh MP4 into media_probe.json for the edit gate. The older probe is removed
    first, so a failed measurement can never leave a previous render's probe behind. Raises like write_media_probe
    (FileNotFoundError when FFprobe cannot be started)."""
    from sections.common import settings
    from sections.edit.probe import write_media_probe
    (folder / 'media_probe.json').unlink(missing_ok=True)
    return write_media_probe(folder / 'video.mp4', str(settings().get('ffprobe') or 'ffprobe'))


def render(ctx: Ctx) -> str:
    for f in ('qc.json', 'upload.json'):
        (ctx.dir / f).unlink(missing_ok=True)      # never let an older try's result pass for this one
    job = effective_job(ctx)
    py = ctx.cfg.get('python') or str(legacy.venv_python())
    p = subprocess.run([py, '-W', 'ignore', str(legacy.MAKE_VIDEO), str(job)], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', cwd=str(legacy.HELPERS))
    ctx.log('render.make.log', f'$ make_video.py {job}\n--- stdout\n{p.stdout}\n--- stderr\n{p.stderr}\n[exit {p.returncode}]\n')
    if p.returncode:
        raise RuntimeError('make_video.py failed: ' + _tail(p.stderr, 800))
    return _tail(p.stdout, 300)


def render_pro(ctx: Ctx, module: str = 'studio.pro.render') -> str:
    """module: studio.pro.render (legacy pro look) or studio.pro.render_v2 (documentary_v2 timeline, Phase 8.3)."""
    for f in ('qc.json', 'upload.json'):
        (ctx.dir / f).unlink(missing_ok=True)
    py = ctx.cfg.get('python') or str(legacy.venv_python())
    p = subprocess.run([py, '-W', 'ignore', '-m', module, str(ctx.dir)], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', cwd=str(legacy.AGENCY))
    ctx.log('render.make.log', f'--- stdout\n{p.stdout}\n--- stderr\n{p.stderr}\n[exit {p.returncode}]\n')
    if p.returncode:
        raise RuntimeError('pro render failed: ' + (p.stderr or p.stdout)[-800:])
    return p.stdout.strip().splitlines()[-1][:300] if p.stdout.strip() else 'rendered'
