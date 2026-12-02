"""Phase 9.2 soundtrack for cinematic-v1: original score, original sound events, ducking and loudness.

Everything here is synthesised (rights basis 'original'), so the mix is clear for YouTube and TikTok alike. The score
is driven by the episode plan's `music` cues (chord, bass, pulse, arpeggio per span of frames); sound events come from
the compiled scenes (kind, frame, gain, count, spacing). The narration is the master clock and sits on top: music is
ducked under speech, and the finished mix is normalised to -14 LUFS / -3 dBTP (AAC adds overshoot on transients; assembly re-measures) (FFmpeg loudnorm, two passes)."""
import json
import subprocess
from pathlib import Path

import numpy as np

SR = 48000
FPS = 30
NOTES = {n: i for i, n in enumerate(['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'])}


def hz(note):
    """'D2' -> 73.42 Hz."""
    name, octave = note[:-1], int(note[-1])
    return 440.0 * 2 ** ((NOTES[name] - 9) / 12 + (octave - 4))


def _env(n, attack, release):
    e = np.ones(n, np.float32)
    a, r = min(n, int(attack * SR)), min(n, int(release * SR))
    if a:
        e[:a] = np.linspace(0, 1, a) ** 1.5
    if r:
        e[-r:] *= np.linspace(1, 0, r) ** 1.5
    return e


RUNTIME_HELP = ('studio.scene91.soundtrack needs SciPy (scipy.signal) and soundfile. Run scene91 audio in the declared '
                'runtime (docs/phase9/SCENE91_RUNTIME.md) and check it first with `python -m studio.scene91.soundtrack '
                '--check`; do not switch interpreters between render and mux.')


def require_runtime():
    """Fail early, before any render, if this interpreter cannot synthesise or mix audio."""
    missing = []
    for mod in ('scipy.signal', 'soundfile'):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        raise RuntimeError(f'missing {", ".join(missing)}: {RUNTIME_HELP}')


def _lp(x, cutoff):
    require_runtime()
    from scipy.signal import butter, sosfilt
    return sosfilt(butter(2, cutoff, 'low', fs=SR, output='sos'), x).astype(np.float32)


def _bp(x, lo, hi):
    from scipy.signal import butter, sosfilt
    return sosfilt(butter(2, [lo, hi], 'band', fs=SR, output='sos'), x).astype(np.float32)


def _saw(f, t, harmonics=12):
    out = np.zeros_like(t)
    for k in range(1, harmonics + 1):
        if f * k > 9000:
            break
        out += np.sin(2 * np.pi * f * k * t) / k
    return out


def _reverb(x, seconds=1.8, mix=.25, seed=3):
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    ir = rng.normal(0, 1, n).astype(np.float32) * np.exp(-np.linspace(0, 7, n)).astype(np.float32)
    ir = _lp(ir, 5000)
    ir /= np.sqrt(np.sum(ir ** 2)) + 1e-9
    m = len(x) + n
    size = 1 << int(np.ceil(np.log2(m)))
    wet = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:len(x)].astype(np.float32)
    return x * (1 - mix) + wet * mix


# ---------------------------------------------------------------------------------------------------- score
def score(cues, total):
    """Pads (detuned, filtered saws), sub bass, an optional heartbeat pulse and arpeggio per cue span."""
    t = np.arange(total, dtype=np.float32) / SR
    mix = np.zeros(total, np.float32)
    rng = np.random.default_rng(11)
    for cue in cues:
        a, b = int(cue['from'] / FPS * SR), min(total, int(cue['to'] / FPS * SR))
        if b <= a:
            continue
        n = b - a + int(1.2 * SR)                                       # ring past the cue end (crossfade)
        n = min(n, total - a)
        tt = t[a:a + n] - t[a]
        env = _env(n, cue.get('attack', 0.6), 1.2)
        pad = np.zeros(n, np.float32)
        for note in cue.get('chord', []):
            f = hz(note)
            for det in (-0.12, 0.12):
                pad += _saw(f * (1 + det / 100), tt + rng.uniform(0, 1), 8)
        if cue.get('chord'):
            pad = _lp(pad, cue.get('cutoff', 1400)) / (len(cue['chord']) * 2)
        sub = np.sin(2 * np.pi * hz(cue['bass']) * tt) * .55 if cue.get('bass') else 0
        part = (pad * cue.get('padGain', .5) + sub) * env
        if cue.get('pulse'):                                            # heartbeat: two soft thumps per beat
            beat = 60 / cue['pulse']
            ph = tt % beat
            k = np.exp(-ph * 22) * np.sin(2 * np.pi * (48 + 40 * np.exp(-ph * 30)) * ph)
            k2 = np.exp(-np.clip(ph - .2, 0, None) * 24) * np.sin(2 * np.pi * 44 * np.clip(ph - .2, 0, None)) * (ph > .2)
            part += (k + .6 * k2).astype(np.float32) * cue.get('pulseGain', .5) * env
        if cue.get('arp'):
            step = 60 / cue.get('arpBpm', 132) / 2
            notes = [hz(x) for x in cue['arp']]
            for i, s0 in enumerate(np.arange(0, n / SR - .05, step)):
                f = notes[i % len(notes)]
                m = int(min(.9, n / SR - s0) * SR)
                i0 = int(s0 * SR)
                q = np.arange(m) / SR
                part[i0:i0 + m] += (np.sin(2 * np.pi * f * q) * np.exp(-q * 5) * cue.get('arpGain', .18)).astype(np.float32)
        mix[a:a + n] += part.astype(np.float32)
    mix = _reverb(mix, 2.2, .3)
    return mix / (np.abs(mix).max() + 1e-9) * .5


# ---------------------------------------------------------------------------------------------------- events
def _click(rng):
    n = int(.03 * SR)
    q = np.arange(n) / SR
    noise = rng.normal(0, 1, n).astype(np.float32)
    hi = _bp(noise, 1800, 4500) * np.exp(-q * 260)          # 4.5 kHz top: sharper clicks overshoot after AAC
    thump = np.sin(2 * np.pi * 140 * q) * np.exp(-q * 120) * .5
    return (hi * 1.2 + thump).astype(np.float32)


def event(kind, rng, length=None):
    q = lambda s: np.arange(int(s * SR)) / SR                         # noqa: E731
    if kind == 'bell':
        t = q(1.6)
        x = sum(np.sin(2 * np.pi * f * t) * np.exp(-t * d) * g for f, d, g in ((2093, 3, 1), (2093 * 2.76, 5, .4), (2093 * 5.4, 8, .2)))
        return _reverb(x.astype(np.float32), 1.2, .25)
    if kind == 'beep':
        t = q(.11)
        x = np.sin(2 * np.pi * 900 * t) * _env(len(t), .005, .02)
        return (x + rng.normal(0, .02, len(t))).astype(np.float32)
    if kind == 'impact':
        t = q(1.4)
        f = 38 + 72 * np.exp(-t * 5)
        boom = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 2.6)
        crack = _lp(rng.normal(0, 1, len(t)).astype(np.float32), 1800) * np.exp(-t * 18) * .6
        return _reverb((boom + crack).astype(np.float32), 1.6, .3)
    if kind == 'thud':
        t = q(.4)
        return (np.sin(2 * np.pi * 70 * t) * np.exp(-t * 14) + _lp(rng.normal(0, 1, len(t)).astype(np.float32), 900) * np.exp(-t * 40) * .4).astype(np.float32)
    if kind == 'riser':
        t = q(1.1)
        n = rng.normal(0, 1, len(t)).astype(np.float32)
        swell = (t / t[-1]) ** 2.2
        tone = np.sin(2 * np.pi * np.cumsum(180 + 520 * (t / t[-1]) ** 2) / SR) * .25
        return ((_bp(n, 600, 5000) * .6 + tone) * swell * _env(len(t), .02, .05)).astype(np.float32)
    if kind in ('whoosh-soft',):
        t = q(.7)
        n = rng.normal(0, 1, len(t)).astype(np.float32)
        return (_bp(n, 300, 2600) * np.sin(np.pi * t / t[-1]) ** 2).astype(np.float32)
    if kind == 'wind':
        t = q(length or 3.0)
        n = rng.normal(0, 1, len(t)).astype(np.float32)
        lfo = .6 + .4 * np.sin(2 * np.pi * .35 * t + 1)
        return (_lp(_bp(n, 80, 900), 700) * lfo * _env(len(t), .5, .6)).astype(np.float32)
    raise ValueError(f'unknown sound {kind}')


def effects(scenes, total):
    rng = np.random.default_rng(5)
    out = np.zeros(total, np.float32)
    for s in scenes:
        end = s['frames'][1]
        for ev in s.get('sound', []):
            g = 10 ** (ev.get('gain', 0) / 20)
            starts = [ev['frame'] + i * ev.get('spacing', 2) for i in range(ev.get('count', 1))]
            for f0 in starts:
                if ev['kind'] == 'typewriter':
                    x = _click(rng) * 10 ** (rng.uniform(-2, 2) / 20)
                    f0 += rng.uniform(-.25, .25)
                else:
                    x = event(ev['kind'], rng, (end - ev['frame']) / FPS + .6 if ev['kind'] == 'wind' else None)
                a = int(f0 / FPS * SR)
                if a >= total:
                    continue
                x = x[:total - a]
                out[a:a + len(x)] += x * g
    return out


# ---------------------------------------------------------------------------------------------------- mix
def _speech_env(voice):
    """Speech level followed at 1 kHz with 15 ms attack / 300 ms release, back at audio rate."""
    hop = SR // 1000
    n = len(voice) // hop
    rms = np.sqrt(np.mean(voice[:n * hop].reshape(n, hop) ** 2, axis=1))
    ref = np.percentile(rms[rms > 1e-4], 90) if (rms > 1e-4).any() else 1.0
    env = np.clip(rms / (ref + 1e-9), 0, 1)
    att, rel = np.exp(-1 / 15), np.exp(-1 / 300)
    out = np.empty_like(env)
    acc = 0.0
    for i, v in enumerate(env):
        c = att if v > acc else rel
        acc = c * acc + (1 - c) * v
        out[i] = acc
    return np.interp(np.arange(len(voice)) / hop, np.arange(n), out).astype(np.float32)


def build(narration_wav, scenes, cues, out_dir, total_frames, music_db=-17.0, duck_db=-9.0, fx_db=-3.0):
    """narration (any rate) + score + events -> soundtrack.wav (48 kHz stereo) normalised, plus a stems/meter report."""
    import soundfile as sf
    from scipy.signal import resample_poly
    out_dir = Path(out_dir)
    v, sr = sf.read(narration_wav, dtype='float32')
    if v.ndim > 1:
        v = v.mean(axis=1)
    if sr != SR:
        v = resample_poly(v, SR, sr).astype(np.float32)
    total = int(total_frames / FPS * SR)
    v = np.pad(v, (0, max(0, total - len(v))))[:total]
    music = score(cues, total)
    fx = effects(scenes, total)
    duck = 10 ** (duck_db / 20)
    env = _speech_env(v)
    gain = (1 - env * (1 - duck)).astype(np.float32)
    m = music * 10 ** (music_db / 20) * gain
    f = fx * 10 ** (fx_db / 20)
    mix = v + m + f
    fade = int(.35 * SR)
    mix[-fade:] *= np.linspace(1, 0, fade) ** 2
    stereo = np.stack([mix, mix], 1)
    raw = out_dir / 'soundtrack_raw.wav'
    sf.write(raw, stereo, SR, subtype='PCM_24')
    for name, x in (('stem_voice', v), ('stem_music', m), ('stem_fx', f)):
        sf.write(out_dir / f'{name}.wav', x, SR, subtype='PCM_16')
    final = out_dir / 'soundtrack.wav'
    measured = loudnorm(raw, final)
    return {'file': str(final), 'loudnorm': measured, 'music_db': music_db, 'duck_db': duck_db, 'fx_db': fx_db,
            'duck_min_gain_db': round(20 * np.log10(float(gain.min()) + 1e-9), 1)}


def loudnorm(src, dst, target=-14.0, tp=-3.0, lra=11):
    first = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-i', str(src), '-af',
                            f'loudnorm=I={target}:TP={tp}:LRA={lra}:print_format=json', '-f', 'null', '-'],
                           capture_output=True, text=True, check=True)
    stats = json.loads(first.stderr[first.stderr.rindex('{'):first.stderr.rindex('}') + 1])
    af = (f'loudnorm=I={target}:TP={tp}:LRA={lra}:measured_I={stats["input_i"]}:measured_TP={stats["input_tp"]}:'
          f'measured_LRA={stats["input_lra"]}:measured_thresh={stats["input_thresh"]}:offset={stats["target_offset"]}:'
          'linear=true:print_format=json')
    second = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-y', '-i', str(src), '-af', af, '-ar', str(SR),
                             '-c:a', 'pcm_s24le', str(dst)], capture_output=True, text=True, check=True)
    out = json.loads(second.stderr[second.stderr.rindex('{'):second.stderr.rindex('}') + 1])
    return {'input': stats, 'output': out}


SILENCE_LUFS = -70.0          # ebur128's absolute gate: an integrated reading at or below it means no audible programme


def parse_ebur128(stderr):
    """{integrated_lufs, lra_lu, true_peak_dbfs, silent} from ffmpeg's ebur128 summary. Digital silence makes ffmpeg
    print `Peak: -inf dBFS` (and the gate floor -70 LUFS); those readings are valid and parse to float('-inf') / -70.0.
    A summary that is missing a field still raises, so a broken meter is never mistaken for silence."""
    import re
    tail = stderr[stderr.rindex('Summary:'):]

    def get(k):
        m = re.search(k + r':\s+(-?(?:[\d.]+|inf|nan))', tail)
        if not m:
            raise ValueError(f'ebur128 summary has no {k} reading')
        return float(m.group(1))
    i, lra, peak = get('I'), get('LRA'), get('Peak')
    return {'integrated_lufs': i, 'lra_lu': lra, 'true_peak_dbfs': peak,
            'silent': peak == float('-inf') or i <= SILENCE_LUFS}


def meter(path):
    """Integrated loudness, true peak and LRA of a finished file (ebur128); `silent` flags an inaudible track."""
    r = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-i', str(path), '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                       capture_output=True, text=True, check=True).stderr
    return parse_ebur128(r)


if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['--check']:
        require_runtime()
        import scipy
        print(f'ok: {sys.executable} scipy {scipy.__version__}')
