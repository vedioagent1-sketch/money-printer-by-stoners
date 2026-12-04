"""One character-animation clip from an episode picture via Codex image_generation_animation (the owner's ChatGPT
plan, per-call --enable, no config change). Receipt in <ep>/animation-test/receipt-<key>.json; the GIF becomes
<ep>/animation-test/mp4/<key>.mp4 (30 fps, 8 s; the whole clip fitted, never cropped; sharpened).

  animate(ep, key, action, mode='loop'|'hold', ledger=None) -> receipt
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

LIMIT = re.compile(r"usage limit|hit your .{0,20}limit|try again at", re.I)


def fit_filter(width: int, height: int) -> str:
    """Owner rule: heads are never cut. The whole clip always fits inside the frame; only a blurred, darkened copy
    of it fills the leftover sides. A clip whose shape differs from the frame (Codex often returns portrait) is
    never zoomed and cropped to fill."""
    return (f'fps=30,split=2[bg][fg];'
            f'[bg]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},'
            f'gblur=sigma=30,eq=brightness=-0.12[bg];'
            f'[fg]scale={width}:{height}:force_original_aspect_ratio=decrease,unsharp=5:5:0.8[fg];'
            f'[bg][fg]overlay=(W-w)/2:(H-h)/2')


def to_mp4(gif: Path, out: Path, mode: str = 'loop', width: int = 1080, height: int = 1620) -> None:
    vf = fit_filter(width, height)
    out.parent.mkdir(parents=True, exist_ok=True)
    if mode == 'loop':
        cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-stream_loop', '-1', '-i', str(gif), '-vf', f'{vf},format=yuv420p']
    else:
        cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(gif), '-vf',
               f'{vf},tpad=stop_mode=clone:stop_duration=10,format=yuv420p']
    subprocess.run(cmd + ['-frames:v', '240', '-an', '-c:v', 'libx264', '-crf', '15', str(out)], check=True)


def animate(ep, key, action, mode='loop', ledger=None, landscape=False):
    ep = Path(ep)
    d = ep / 'animation-test'
    d.mkdir(parents=True, exist_ok=True)
    prompt = ("Using your image generation / animation capability, animate the attached illustration into a SHORT "
              f"ANIMATED CLIP (about 2-4 seconds, animated GIF): {action}. Keep the exact art style, characters, framing "
              f"and colours. No text. Save it as {key}.gif in the current working directory. If you cannot produce "
              "animation, say so plainly.")
    if landscape:
        prompt += (" Keep the illustration's full LANDSCAPE frame (wider than tall, as attached): do not crop it to "
                   "portrait or square, and keep every head and both feet inside the frame.")
    env = {a: b for a, b in os.environ.items() if not a.startswith(('OPENAI_', 'ANTHROPIC_', 'CLAUDE_CODE_'))}
    t0, saved, out, err = time.time(), [], '', ''
    with tempfile.TemporaryDirectory(prefix=f'anim-{key}-') as s:
        cmd = ['codex', '-a', 'never', 'exec', '--ignore-user-config', '--ephemeral', '--skip-git-repo-check', '-s',
               'workspace-write', '--enable', 'image_generation_animation', '-c', 'model_provider="openai"',
               '--output-last-message', f'{s}/r', '-i', str(ep / 'art' / 'inbox' / f'{key}.png'), '-']
        try:
            p = subprocess.run(cmd, input=prompt, cwd=s, env=env, capture_output=True, text=True, timeout=1800)
            err = p.stderr[-1500:]
        except (OSError, subprocess.TimeoutExpired) as exc:
            err = str(exc)
        out = Path(f'{s}/r').read_text() if Path(f'{s}/r').exists() else ''
        for f in Path(s).rglob('*.gif'):
            shutil.copy2(f, d / f'{key}.gif')
            saved.append({'file': f'{key}.gif', 'sha256': hashlib.sha256(f.read_bytes()).hexdigest()})
            break
    limit = not saved and bool(LIMIT.search(err + out))
    rec = {'stem': time.strftime('%Y%m%d-%H%M%S') + f'-anim-{key}', 'host': 'codex-chatgpt-subscription', 'key': key,
           'purpose': f'{ep.name} character animation {key}', 'seconds': round(time.time() - t0, 1),
           'files': saved, 'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(), 'limit': limit,
           'sent': not limit, 'response': out[:600], 'stderr': err[-600:]}
    if saved:
        w, h = (1620, 1080) if landscape else (1080, 1620)
        to_mp4(d / f'{key}.gif', d / 'mp4' / f'{key}.mp4', mode, w, h)
    (d / f'receipt-{key}.json').write_text(json.dumps(rec, indent=1))
    if ledger:
        with Path(ledger).open('a') as f:
            f.write(json.dumps({k: v for k, v in rec.items() if k not in ('response', 'stderr')}) + '\n')
    return rec
