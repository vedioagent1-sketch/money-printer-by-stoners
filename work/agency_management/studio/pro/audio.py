"""Item 4 - mood music, made-here sound effects, ducking.

- SFX are synthesised here (numpy): whoosh, boom, riser, stamp, typewriter, pop - 3 variants each, no licence risk.
  They sit only on real visual events: cuts (light whoosh), impacts (boom), card stamps (stamp + typewriter),
  the final payoff (riser into it).
- Music: work/music/<mood>/*.mp3 (YouTube Audio Library, YouTube only) with library.json; least-recently-used track of
  the video's mood, so no song repeats until the mood's list is used up. TikTok copies (and any mood with no track)
  get a bed made here (made/<mood>.wav), because Audio Library tracks are licensed for YouTube only.
- Mix: voice on top, music about -20 dB and ducked a further ~8 dB while the voice speaks, master -14 LUFS / -2 dBTP.
"""
import json
import subprocess
import time
from pathlib import Path

import numpy as np

from .. import legacy

SR = 48000
SFX_DIR = legacy.PROJECT / 'work' / 'sfx'
MUSIC = legacy.PROJECT / 'work' / 'music'
MOOD_LEVEL = {'tense': .20, 'mystery': .19, 'epic': .22, 'dark': .20, 'sad': .17, 'uplifting': .19}


# ---------------- sound effects (made here) ----------------
def _env(n, a, r):
    e = np.ones(n)
    a, r = int(a * SR), int(r * SR)
    if a:
        e[:a] = np.linspace(0, 1, a)
    if r:
        e[-r:] *= np.exp(-np.linspace(0, 6, r))
    return e


def _lp(x, cut):
    """One-pole low-pass with a cutoff per sample (Hz)."""
    a = np.exp(-2 * np.pi * np.asarray(cut) / SR) * np.ones(len(x))
    y = np.zeros_like(x); s = 0.0
    for i in range(len(x)):
        s = (1 - a[i]) * x[i] + a[i] * s
        y[i] = s
    return y


def make_sfx(kind, seed):
    rng = np.random.default_rng(seed)
    if kind == 'whoosh':
        d = rng.uniform(.38, .55); n = int(d * SR); t = np.linspace(0, 1, n)
        sweep = 300 + 5200 * np.sin(np.pi * t) ** 2
        x = _lp(rng.standard_normal(n), sweep) - _lp(rng.standard_normal(n), sweep * .25) * .6
        x *= np.sin(np.pi * t) ** 1.5
        pan = t if seed % 2 else 1 - t
        return np.stack([x * (1 - pan * .7), x * (.3 + pan * .7)], 1)
    if kind == 'boom':
        d = rng.uniform(.9, 1.3); n = int(d * SR); t = np.arange(n) / SR
        f = 58 * np.exp(-t * 2.2) + 32
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.2)
        x += _lp(rng.standard_normal(n), 900) * np.exp(-t * 28) * 1.5
        return np.stack([x, x], 1)
    if kind == 'riser':
        d = rng.uniform(1.1, 1.5); n = int(d * SR); t = np.linspace(0, 1, n)
        f = 180 + 900 * t ** 2
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * .4 + _lp(rng.standard_normal(n), 400 + 6000 * t) * .8
        x *= t ** 2.2 * _env(n, 0, .04)
        return np.stack([x, x], 1)
    if kind == 'stamp':
        n = int(.5 * SR); t = np.arange(n) / SR
        x = np.sin(2 * np.pi * 70 * t) * np.exp(-t * 14) + _lp(rng.standard_normal(n), 2500) * np.exp(-t * 60) * 1.4
        return np.stack([x, x], 1)
    if kind == 'typewriter':
        n = int(.8 * SR); x = np.zeros(n)
        for k in range(rng.integers(6, 10)):
            at = int(rng.uniform(0, .72) * SR); m = int(.025 * SR)
            x[at:at + m] += _lp(rng.standard_normal(m), 6000) * np.exp(-np.linspace(0, 8, m)) * rng.uniform(.6, 1)
        return np.stack([x, x], 1)
    if kind == 'pop':
        n = int(.09 * SR); t = np.arange(n) / SR
        x = np.sin(2 * np.pi * (700 + rng.uniform(0, 300)) * t * (1 + t * 4)) * np.exp(-t * 45)
        return np.stack([x, x], 1)
    raise ValueError(kind)


KINDS = ('whoosh', 'boom', 'riser', 'stamp', 'typewriter', 'pop')


def sfx(kind, variant):
    from scipy.io import wavfile
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    f = SFX_DIR / f'{kind}_{variant % 3}.wav'
    if not f.exists():
        x = make_sfx(kind, 101 + variant % 3 * 17 + KINDS.index(kind))
        x = x / (np.abs(x).max() + 1e-9) * .9
        wavfile.write(f, SR, (x * 32767).astype(np.int16))
    sr, a = wavfile.read(f)
    return a.astype(np.float32) / 32767


# ---------------- music ----------------
def library():
    f = MUSIC / 'library.json'
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else []


def made_bed(mood, secs=150):
    """A simple original ambient bed per mood (for TikTok copies, or a mood with no licensed track yet)."""
    from scipy.io import wavfile
    out = MUSIC / 'made' / f'{mood}.wav'
    if out.exists():
        return str(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    roots = {'tense': (55.0, [0, 1, 7]), 'mystery': (58.27, [0, 3, 7, 14]), 'epic': (49.0, [0, 7, 12, 19]),
             'dark': (46.25, [0, 3, 6]), 'sad': (61.74, [0, 3, 7, 10]), 'uplifting': (65.41, [0, 4, 7, 12])}
    root, iv = roots.get(mood, roots['mystery'])
    n = secs * SR; t = np.arange(n) / SR
    rng = np.random.default_rng(len(mood))
    x = np.zeros(n)
    for k, s in enumerate(iv):
        f = root * 2 ** (s / 12) * 2
        lfo = .6 + .4 * np.sin(2 * np.pi * (.03 + .01 * k) * t + k)
        for det in (-.15, .15):
            x += np.sin(2 * np.pi * (f + det) * t + rng.uniform(0, 6)) * lfo / len(iv)
    x += np.sin(2 * np.pi * root * t) * .5                                            # sub drone
    if mood in ('tense', 'epic'):                                                       # slow pulse
        beat = 1.2 if mood == 'tense' else 2.0
        ph = (t % beat) / beat
        x += np.sin(2 * np.pi * 50 * t) * np.exp(-ph * 18) * (.9 if mood == 'epic' else .6)
    x *= _env(n, 3, 4)          # (only sines: no filtering needed)
    x = x / (np.abs(x).max() + 1e-9) * .7
    wavfile.write(out, SR, (np.stack([x, x], 1) * 32767).astype(np.int16))
    return str(out)


def pick_music(mood, platform='youtube'):
    """Least recently used licensed track of this mood (YouTube); a made-here bed for TikTok or when none exists."""
    if platform != 'youtube':
        return made_bed(mood), 'made here'
    tracks = [t for t in library() if t.get('mood') == mood and (MUSIC / t['file']).exists()]
    if not tracks:
        return made_bed(mood), 'made here (no licensed track for this mood yet)'
    log = MUSIC / 'usage.jsonl'
    last = {}
    if log.exists():
        for line in log.read_text(encoding='utf-8').splitlines():
            try:
                r = json.loads(line); last[r['file']] = r['at']
            except Exception:
                pass
    t = min(tracks, key=lambda t: last.get(t['file'], ''))
    with log.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'file': t['file'], 'at': time.strftime('%Y-%m-%dT%H:%M:%S')}) + '\n')
    return str(MUSIC / t['file']), f"{t.get('title')} - {t.get('artist')} ({t.get('license')})"


# ---------------- the mix (replaces comic_video.build_audio for pro renders) ----------------
def events(sb, beats, total):
    # 20 Nov owner feedback: a whoosh on every cut is annoying. Normal cuts are silent; a whoosh only leads into an
    # evidence card (a real "section change"); the riser leads into the payoff. About 2-4 sound effects per Short.
    ev = []
    for k, b in enumerate(beats):
        if k and b.get('mode') == 'card':
            ev.append((b['start'] - .22, 'whoosh', k))
        for at in b.get('impact', []):
            ev.append((b['start'] + at, 'boom', k))
        if b.get('stamp_at') is not None:
            ev.append((b['start'] + b['stamp_at'], 'stamp', k))
        if b.get('mode') == 'card':
            ev.append((b['start'] + .05, 'typewriter', k))
            ev.append((b['start'] + .55, 'stamp', k))
    if len(beats) > 3:
        ev.append((beats[-1]['start'] - 1.3, 'riser', 0))                  # into the payoff
    return [(max(0, a), kind, v) for a, kind, v in ev if a < total - .2]


GAIN = {'whoosh': .2, 'boom': .45, 'riser': .22, 'stamp': .4, 'typewriter': .28, 'pop': .25}


def _pro_mix(sb, beats, total, tmp, ff):
    from scipy.io import wavfile
    n = int(total * SR) + SR
    fx = np.zeros((n, 2), np.float32)
    for at, kind, v in events(sb, beats, total):
        a = sfx(kind, v) * GAIN[kind]
        i = int(at * SR); j = min(n, i + len(a))
        fx[i:j] += a[:j - i]
    fxp = str(Path(tmp) / 'fx.wav')
    wavfile.write(fxp, SR, (np.clip(fx[:int(total * SR)], -1, 1) * 32767).astype(np.int16))
    inputs = ['-i', sb['narration'], '-i', fxp]
    graph = ('[0:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=70,'
             'acompressor=threshold=0.1:ratio=3:attack=5:release=120[v];[1:a]volume=1.0[f]')
    mix, k = '[v][f]', 2
    if sb.get('music'):
        lvl = MOOD_LEVEL.get(sb.get('mood'), .19)
        inputs += ['-stream_loop', '-1', '-i', sb['music']]
        graph += (f';[2:a]aresample=48000,aformat=channel_layouts=stereo,volume={lvl},atrim=0:{total},'
                  f'afade=t=in:d=0.4,afade=t=out:st={max(0, total - 2.5)}:d=2.5[m]'
                  ';[v]asplit[v][key];[m][key]sidechaincompress=threshold=0.025:ratio=6:attack=15:release=350:makeup=1[md]')
        mix += '[md]'; k = 3
    # loudnorm alone let a German TikTok peak at +0.1 dB (21 Nov, QC failed): the old editor's oversampled limiter is back.
    # 21 Nov evening: a hotter ElevenLabs narration still reached -0.8 dBTP after AAC encoding with the ceiling at -2.5 dB
    # (QC wants <= -1.0), so the ceiling is -4 dB: ~3 dB headroom for the encoder's overshoot.
    graph += (f';{mix}amix=inputs={k}:normalize=0:duration=first,loudnorm=I=-14:TP=-2:LRA=11,'
              'aresample=192000,alimiter=limit=0.63:level=false,aresample=48000[a]')
    return inputs, graph


def _classic_mix(sb, beats, total, tmp, ff):
    hits = [b['start'] + at for b in beats for at in b.get('impact', [])]
    turns = [b['start'] for b in beats[1:]]
    parts = [f"sine=f=46:d=0.9,afade=t=out:st=0:d=0.9,volume=2.4,adelay={int(h*1000)}|{int(h*1000)}" for h in hits]
    parts += [f"anoisesrc=d=0.4:c=pink:a=0.45,highpass=f=1100,lowpass=f=7000,afade=t=in:d=0.18,afade=t=out:st=0.18:d=0.22,adelay={int(max(0,c-.2)*1000)}|{int(max(0,c-.2)*1000)}" for c in turns]
    fx = str(Path(tmp) / 'fx.wav')
    if parts:
        g = ';'.join(f'{p}[s{i}]' for i, p in enumerate(parts)) + ';' + ''.join(f'[s{i}]' for i in range(len(parts))) + f'amix=inputs={len(parts)}:normalize=0,apad,atrim=0:{total}[o]'
        subprocess.run([ff, '-v', 'error', '-filter_complex', g, '-map', '[o]', '-ar', '48000', '-ac', '2', '-y', fx], check=True)
    else:
        subprocess.run([ff, '-v', 'error', '-f', 'lavfi', '-i', f'anullsrc=r=48000:cl=stereo', '-t', str(total), '-y', fx], check=True)
    inputs = ['-i', sb['narration'], '-i', fx]
    graph = '[0:a]aresample=48000,aformat=channel_layouts=stereo[v];[1:a]volume=0.75[f]'
    mix = '[v][f]'
    if sb.get('music'):
        inputs += ['-stream_loop', '-1', '-i', sb['music']]
        graph += (f';[2:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.22,atrim=0:{total},afade=t=out:st={max(0,total-3)}:d=3[m]'
                  ';[v]asplit[v][key];[m][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[md]')
        mix += '[md]'
    n = 3 if sb.get('music') else 2
    graph += f';{mix}amix=inputs={n}:normalize=0:duration=first,loudnorm=I=-14:TP=-2:LRA=11,aresample=192000,alimiter=limit=0.75:level=false,aresample=48000[a]'
    return inputs, graph


def build_audio(sb, beats, total, tmp, ff, *, profile='pro'):
    inputs, graph = (_classic_mix if profile == 'classic' else _pro_mix)(sb, beats, total, tmp, ff)
    out = str(Path(tmp) / 'mix.wav')
    subprocess.run([ff, '-v', 'error'] + inputs + ['-filter_complex', graph, '-map', '[a]', '-t', str(total), '-y', out], check=True)
    return out
