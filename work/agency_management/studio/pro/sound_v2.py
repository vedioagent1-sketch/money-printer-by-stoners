"""Style sound design for documentary_v2 (Phase 8.10): a synthesised music bed (no licence needed) and sound
effects placed on the real cuts, story turns and typed titles of the timeline. Ported from the owner-reviewed
prototypes (outputs/presets/styles/styles.py). The narration is mixed on top and the bed is ducked under it by the
renderer; levels stay well under the voice and the master keeps the profile's loudness and true-peak limits."""
from __future__ import annotations

import numpy as np

SR = 48000


def _tone(freq: float, dur: float, amp: float = .2, decay: float = 3.0) -> np.ndarray:
    t = np.arange(int(dur * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t) * np.exp(-decay * t)).astype(np.float32)


def _noise(dur: float, amp: float = .2, decay: float = 2.0, seed: int = 0, lowpass: int = 0) -> np.ndarray:
    n = int(dur * SR)
    x = np.random.default_rng(seed).normal(0, 1, n).astype(np.float32)
    if lowpass:
        x = np.convolve(x, np.ones(lowpass) / lowpass, mode='same').astype(np.float32)
    return (amp * x * np.exp(-decay * np.arange(n) / SR)).astype(np.float32)


def boom(amp: float = .7) -> np.ndarray:
    t = np.arange(int(1.4 * SR)) / SR
    sweep = np.sin(2 * np.pi * (70 - 30 * t) * t) * np.exp(-3.2 * t)
    return (amp * (.8 * sweep + .2 * _noise(1.4, 1.0, 6.0, 1, 40)[:len(t)])).astype(np.float32)


def whoosh(dur: float = .45, amp: float = .22) -> np.ndarray:
    n = int(dur * SR)
    env = np.sin(np.linspace(0, np.pi, n)) ** 2
    return (amp * _noise(dur, 1.0, 0.0, 2, 12)[:n] * env).astype(np.float32)


def typing(dur: float = .8) -> np.ndarray:
    parts = [_noise(.025, .18, 200.0, i) if i % 2 == 0 else np.zeros(int(.05 * SR), np.float32)
             for i in range(max(1, int(dur / .05)))]
    return np.concatenate(parts).astype(np.float32)


def heartbeat() -> np.ndarray:
    return np.concatenate([_tone(60, .12, .6, 25), np.zeros(int(.12 * SR), np.float32), _tone(55, .12, .5, 25)])


def pop() -> np.ndarray:
    return _tone(880, .09, .18, 40)


EFFECTS = {'boom': lambda: boom(.6), 'boom_soft': lambda: boom(.4), 'whoosh': lambda: whoosh(.45, .22),
           'whoosh_soft': lambda: whoosh(.3, .12), 'typing': lambda: typing(.8), 'heartbeat': heartbeat, 'pop': pop}


def bed(kind: str, n: int) -> np.ndarray:
    t = np.arange(n) / SR
    if kind == 'drone_pulse':
        x = .10 * np.sin(2 * np.pi * 55 * t) + .05 * np.sin(2 * np.pi * 82.5 * t)
        x += .12 * np.sin(2 * np.pi * 41 * t) * (np.sin(2 * np.pi * 1.6 * t) > .6)
    elif kind == 'pad_ticks':
        x = .07 * np.sin(2 * np.pi * 49 * t) * (1 + .3 * np.sin(2 * np.pi * .2 * t)) + .03 * np.sin(2 * np.pi * 73.4 * t)
        for s in np.arange(0, n / SR, 1.0):
            tick = _noise(.03, .25, 120.0, int(s))
            j = int(s * SR)
            x[j:j + len(tick)] += tick[:max(0, min(len(tick), n - j))]
    else:                                                   # 'light'
        x = .05 * np.sin(2 * np.pi * 220 * t) * (1 + .5 * np.sin(2 * np.pi * .5 * t)) + .03 * np.sin(2 * np.pi * 330 * t)
    return (x * np.clip(t / 1.5, 0, 1)).astype(np.float32)


def events(look, shots: list[dict], fps: int) -> list[tuple[str, float]]:
    """(effect, seconds) for the timeline: cut sounds into each shot, impacts on story turns, typing under typed
    titles and investigative exhibits, a heartbeat on investigative complications."""
    out: list[tuple[str, float]] = []
    seen_beats: set[str] = set()
    for i, s in enumerate(shots):
        at = s['start_frame'] / fps
        snd = look.c['styles'][look.style_of(s)]['sound']
        first_of_beat = str(s.get('beat_id')) not in seen_beats
        seen_beats.add(str(s.get('beat_id')))
        if i == 0 and snd.get('text'):
            out.append((snd['text'], 0.0))
        if i > 0 and snd.get('cut'):
            out.append((snd['cut'], max(0.0, at - .35)))
        purpose = look.beat_purpose.get(str(s.get('beat_id')))
        if first_of_beat and purpose in ('complication', 'turn'):
            if snd.get('impact'):
                out.append((snd['impact'], at))
            if snd.get('tension'):
                out.append((snd['tension'], at + .1))
        if look.render_cfg(s).get('still') == 'evidence' and s['kind'] == 'still' and snd.get('text') and i > 0:
            out.append((snd['text'], at + .15))
    return out


def track(look, shots: list[dict], fps: int, seconds: float) -> np.ndarray:
    """Mono float32 at 48 kHz: the lead style's bed (a hybrid crossfades to the shot's own bed) plus effects."""
    n = int(seconds * SR)
    beds = {k: bed(k, n) for k in look.c['blend']['bed']}
    x = np.zeros(n, np.float32)
    for s in shots:
        a, b = int(s['start_frame'] / fps * SR), min(n, int(s['end_frame'] / fps * SR))
        x[a:b] += beds[look.c['styles'][look.style_of(s)]['sound']['bed']][a:b]
    fade = int(.4 * SR)                                     # soften bed changes at cuts
    if fade * 2 < n:
        x = np.convolve(x, np.ones(64) / 64, mode='same').astype(np.float32)
    for name, at in events(look, shots, fps):
        sig = EFFECTS[name]()
        j = int(at * SR)
        if j < n:
            x[j:j + len(sig)] += sig[:n - j]
    return x
