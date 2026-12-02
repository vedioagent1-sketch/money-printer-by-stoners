"""Make ONE local pilot from a checked pitch - never posted.

Flow: refuse early when an essential ingredient is missing -> download the checked pictures (licence kept next to
each) or take the owner's footage -> write the script from the pitch's facts -> render with the same helper the
factory uses, at low CPU priority so a production render keeps the machine first -> record the finished file in the
evidence registry, which is what turns a format's label into "Works here".
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from . import archive, script as script_mod
from .catalog import BY_ID as FORMATS
from .device import PROJECT, media_settings
from .models import Answers, ChannelProfile
from .pitch import Pitch
from .store import Store

VIDEO_EXT = {'.mp4', '.mov', '.mkv', '.m4v', '.webm'}
HELPERS = sorted((PROJECT / 'plugins').glob('*/helpers/make_video.py'))


class MissingIngredient(RuntimeError):
    """The pilot cannot be made honestly without something only the owner can supply."""


def owner_clips(answers: Answers, limit: int = 24) -> list[str]:
    folder = Path(answers.footage_dir) if answers.footage_dir else None
    if not folder or not folder.is_dir():
        return []
    return [str(p) for p in sorted(folder.rglob('*')) if p.suffix.lower() in VIDEO_EXT and p.stat().st_size > 50_000][:limit]


def ingredients(format_id: str, answers: Answers) -> None:
    fmt = FORMATS[format_id]
    if fmt.needs_owner and not owner_clips(answers):
        raise MissingIngredient(
            f'{fmt.name} needs {fmt.needs_owner}. Put a few recordings in a folder and choose it under '
            '"Your footage" - the factory will not invent a demonstration it has not seen.')


def _wrap(text: str, width: int = 18) -> list[str]:
    lines, line = [], ''
    for word in text.upper().split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f'{line} {word}'.strip()
    return (lines + [line])[:6] if line else lines[:6]


def draw_card(text: str, path: Path, ffmpeg: str | None = None, run=subprocess.run, backdrop: str | None = None) -> Path:
    """An original explainer card for a diagram shot: the shot's words, in the channel's font, over a heavily blurred
    and darkened photo from the same episode (like the factory's evidence cards). Drawn with FFmpeg so the dashboard
    needs no imaging library. Recorded as the factory's own artwork.

    Why a photo backdrop: a flat or grainy fill is "dead space" to the factory's visual QC (near-uniform rows at the
    frame edges; fine grain is averaged away by scaling and encoding) - a flat card failed a pilot's check on 21 Nov."""
    settings = media_settings()
    ff = ffmpeg or settings.get('ffmpeg') or 'ffmpeg'
    font = (settings.get('font') or '').replace('\\', '/').replace(':', r'\:')
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = _wrap(text)
    size, gap = 96, 120
    top = 960 - gap * len(lines) / 2
    draws = [f"drawbox=x=120:y={int(top) - 70}:w=840:h=10:color=0xffd60a:t=fill"]
    for k, line in enumerate(lines):
        safe = line.replace('\\', '').replace("'", '').replace(':', ' ').replace('%', ' percent')
        draws.append(f"drawtext=text='{safe}':fontcolor=white:fontsize={size}:x=(w-text_w)/2:y={int(top + gap * k)}"
                     + (f":fontfile='{font}'" if font else ''))
    if backdrop and Path(backdrop).is_file():
        source = ['-i', str(backdrop)]
        base = ['scale=1080:1920:force_original_aspect_ratio=increase', 'crop=1080:1920', 'boxblur=14:2',
                'eq=brightness=-0.08:saturation=0.7']
    else:                                       # no photo yet: a lit gradient with large-scale structure
        source = ['-f', 'lavfi', '-i', 'gradients=s=1080x1920:c0=0x3a4258:c1=0x12141c:x0=0:y0=0:x1=1080:y1=1920:speed=0']
        base = []
    run([ff, '-hide_banner', '-v', 'error', *source, '-frames:v', '1', '-vf', ','.join(base + draws), '-y', str(path)],
        check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    path.with_suffix('.json').write_text(json.dumps({'source': 'factory', 'title': text, 'licence': 'original artwork (drawn by the factory)',
                                                     'credit': 'this channel'}, indent=1), encoding='utf-8')
    return path


def brightness(path: str, ffmpeg: str | None = None) -> float:
    """Mean luma 0-255 (FFmpeg signalstats). Archive photos that are mostly black sky read as dead space on screen
    and in the factory's QC, so among candidates the better-lit ones are kept. Unknown -> 128 (neutral)."""
    ff = ffmpeg or media_settings().get('ffmpeg') or 'ffmpeg'
    try:
        out = subprocess.run([ff, '-hide_banner', '-v', 'error', '-i', path, '-vf', 'signalstats,metadata=print:file=-',
                              '-f', 'null', '-'], capture_output=True, text=True, errors='replace', timeout=30,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        import re as _re
        m = _re.search(r'lavfi\.signalstats\.YAVG=([\d.]+)', out)
        return float(m.group(1)) if m else 128.0
    except (OSError, subprocess.SubprocessError):
        return 128.0


def still_from(clip: str, out: Path, at: float = 1.0) -> str | None:
    """One frame of the owner's clip (card backdrop for formats built on their footage)."""
    ff = media_settings().get('ffmpeg') or 'ffmpeg'
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run([ff, '-hide_banner', '-v', 'error', '-ss', str(at), '-i', clip, '-frames:v', '1', '-y', str(out)],
                       check=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return str(out) if out.exists() else None
    except (OSError, subprocess.SubprocessError):
        return None


def gather_pictures(p: Pitch, folder: Path, per_shot: int = 2, find=archive.find, fetch=None, card=draw_card,
                    light=brightness, spare: int = 2, backdrop: str | None = None) -> list[str]:
    """The pictures each shot needs, in shot order: archive downloads for evidence and illustration shots (licence
    record next to each file; the best-lit of a few candidates are kept), an original explainer card per diagram shot."""
    prefer_nasa = archive.is_space_topic(f'{p.title} {p.claim}')
    by_shot: dict[int, list[str]] = {}
    for i, s in enumerate(p.shots):                       # pass 1: real pictures
        if s.role == 'diagram' or not s.found:
            continue
        got = []
        for k, asset in enumerate(find(s.query, prefer_nasa=prefer_nasa, limit=per_shot + spare)):
            try:
                got.append(str(archive.download(asset, folder, f'shot{i + 1:02d}_{k + 1}', fetch)))
            except Exception as exc:                      # one broken file must not sink the pilot
                print('asset skipped:', asset.url, exc, file=sys.stderr)
        ranked = sorted(got, key=lambda f: -light(f))
        for extra in ranked[per_shot:]:                   # unused candidates leave no files behind
            Path(extra).unlink(missing_ok=True)
            Path(extra).with_suffix('.json').unlink(missing_ok=True)
        if ranked[:per_shot]:
            by_shot[i] = [f for f in got if f in ranked[:per_shot]]   # keep archive order among the kept ones
    photos = sorted((f for files in by_shot.values() for f in files), key=lambda f: -light(f))   # best-lit first
    for i, s in enumerate(p.shots):                       # pass 2: cards, over the episode's own first photo
        if s.role == 'diagram':
            try:
                by_shot[i] = [str(card(s.what, folder / f'shot{i + 1:02d}_card.png', backdrop=photos[0] if photos else backdrop))]
            except Exception as exc:
                print('card skipped:', s.what, exc, file=sys.stderr)
    return [f for i in sorted(by_shot) for f in by_shot[i]]   # shot order


def render(job_path: Path, log_path: Path, timeout: float = 3 * 3600) -> int:
    """Run the factory's renderer on the job in the media interpreter, at below-normal priority."""
    python = media_settings().get('python_media') or sys.executable
    if not HELPERS:
        raise RuntimeError('make_video.py not found under plugins/*/helpers')
    flags = 0
    if os.name == 'nt':
        flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS | getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    job = json.loads(job_path.read_text(encoding='utf-8'))
    film = bool(job.get('recipe_id')) or job.get('pitch', {}).get('format_id') == 'film_commentary'
    args = ['-m', 'onboarding.film_pilot'] if film else [str(HELPERS[0])]
    cwd = Path(__file__).resolve().parent.parent if film else HELPERS[0].parent
    with log_path.open('w', encoding='utf-8') as log:
        p = subprocess.run([python, '-W', 'ignore', *args, str(job_path.resolve())], stdout=log, stderr=subprocess.STDOUT,
                           timeout=timeout, creationflags=flags, cwd=str(cwd))
    return p.returncode


def build(store: Store, key: str, pitch_index: int = 0, ask: Callable[[str], dict] | None = None,
          renderer: Callable[[Path, Path], int] = render, find=archive.find, fetch=None) -> dict:
    profile: ChannelProfile = store.channel(key)
    answers = store.answers(key)
    rec = store.recommendation(key)
    pitches = store.pitches(key)
    if profile is None or rec is None or not pitches:
        raise RuntimeError('make the plan, the recommendation and the pitches first')
    p = pitches[pitch_index]
    if p.series_name:
        from .recipes import for_series
        series = next((s for s in profile.series if s.name == p.series_name), None)
        if not series or for_series(series, profile, rec.start_with) != p.format_id:
            raise MissingIngredient("The series recipe changed. Request new pitches for this series.")
    if p.verdict == 'reject':
        raise RuntimeError('this pitch failed its checks: ' + '; '.join(p.reasons))
    ingredients(p.format_id, answers)

    for previous in store.pilots(key):
        if previous.get('ok') or previous.get('video') or previous.get('opening_hold'):
            continue
        folder = store.channel_dir(key) / 'pilots' / previous['id']
        if (folder / 'video.mp4').exists():
            continue
        job_path = folder / 'job.json'
        job = json.loads(job_path.read_text(encoding='utf-8'))
        if job.get('pilot') is True and job.get('post') is False and job.get('pitch') == p.to_dict():
            return finish(store, job_path, job, renderer, time.time())

    pid = 'P' + dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    folder = store.channel_dir(key) / 'pilots' / pid
    t0 = time.time()
    own = bool(FORMATS[p.format_id].needs_owner)
    clips = owner_clips(answers) if own else []
    # a format built on the owner's recordings shows THEIR footage; archives only for formats built on archives
    backdrop = still_from(clips[0], folder / 'assets' / 'backdrop.jpg') if clips else None
    images = gather_pictures(p, folder / 'assets', find=(lambda *a, **k: []) if own else find, fetch=fetch, backdrop=backdrop)
    if not images and not clips and p.format_id not in ('motion_graphics', 'animated_diagram', 'ai_image_story'):
        raise MissingIngredient('none of the pitch pictures could be downloaded - pick another pitch')
    written = script_mod.write(profile, p, ask)
    job = {'id': pid, 'format': 'long' if FORMATS[p.format_id].length == 'long' else 'short', 'lang': (profile.languages or ['en'])[0],
           'script': written['script'], 'title': written['title'], 'hook_text': written['hook_text'],
           'description': written['description'], 'tags': written['tags'], 'images': images, 'clips': clips,
           'look': 'archive', 'out_dir': str(folder.parent), 'pilot': True, 'post': False, 'pitch': p.to_dict()}
    from .recipes import RECIPES
    job['recipe_id'] = p.format_id
    job['series'] = p.series_name
    job['footage_dir'] = answers.footage_dir if own else None
    recipe = RECIPES[p.format_id]
    if recipe.look != 'automatic':
        job['look'] = recipe.look
    job_path = folder / 'job.json'
    folder.mkdir(parents=True, exist_ok=True)
    job_path.write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding='utf-8')
    return finish(store, job_path, job, renderer, t0)


def finish(store, job_path, job, renderer, t0):
    folder = job_path.parent
    pid = folder.name
    format_id = job['pitch']['format_id']
    code = renderer(job_path, folder / 'render.log')
    video = folder / 'video.mp4'
    qc = json.loads((folder / 'qc.json').read_text(encoding='utf-8')) if (folder / 'qc.json').exists() else {}
    opening_hold = code != 0 and not video.exists() and 'Hold: Opening picture unavailable:' in (
        (folder / 'render.log').read_text(encoding='utf-8', errors='replace') if (folder / 'render.log').is_file() else '')
    minutes = round((time.time() - t0) / 60, 1)
    result = {'id': pid, 'ok': code == 0 and video.exists(), 'video': str(video) if video.exists() else None,
              'qc_pass': qc.get('pass'), 'qc_fails': qc.get('fail_reasons', []), 'minutes': minutes,
              'title': job['title'], 'script': job['script'], 'format_id': format_id,
              'pictures': len(job['images']), 'clips': len(job['clips']), 'made_at': dt.datetime.now().isoformat(timespec='seconds')}
    if opening_hold:
        result['opening_hold'] = True
    if result['ok'] and result['qc_pass']:            # only a sample that passed the factory's own QC proves a format
        store.evidence.add(format_id, video, minutes, note=f'pilot {pid}: {job["title"]}')
    (folder / 'pilot.json').write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding='utf-8')
    return result
