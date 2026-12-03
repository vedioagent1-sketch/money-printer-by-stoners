"""documentary_v2 creative review evidence and stage logic (Phase 8.7).

Evidence comes from the actual MP4 (never from the plan): hook frames at 0 / 0.5 / 1 / 2 / 2.5 / 3 s, a frame just
before and after every cut, the middle of every shot, graphic frames at the start / reveal / end of their animation,
and caption frames at the middle of every cue with the caption band at full resolution. Caption readability is
measured behind every cue (background luminance and clutter with the white text and black outline masked out).
Contact sheets label every frame with its time and shot id. All of it is bound to the video's SHA-256."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from sections.review import creative_v2 as cq
from ..state import read_json, write_json
from . import graphics_v2

HOOK_TIMES = (0.0, 0.5, 1.0, 2.0, 2.5, 3.0)
SELECT_BATCH = 80                 # eq() terms per ffmpeg select pass (ffmpeg 8 fails above ~120)


class Frames:
    """Collects (time -> file) requests, then decodes the video ONCE and writes every requested frame (profiling
    26 Nov: one ffmpeg seek per frame took 37 s for ~80 frames)."""

    def __init__(self, video: Path, fps: int, ff: str = 'ffmpeg'):
        self.video, self.fps, self.ff, self.want = video, fps, ff, {}

    def __call__(self, t: float, out: Path) -> Path:
        self.want[out] = max(0, int(round(t * self.fps)))
        return out

    def extract(self, total_frames: int) -> None:
        if not self.want:
            return
        by_frame: dict[int, list[Path]] = {}
        for out, n in self.want.items():
            by_frame.setdefault(min(n, max(0, total_frames - 1)), []).append(out)
        order = sorted(by_frame)
        tmp = next(iter(self.want)).parent / '_pass'
        tmp.mkdir(parents=True, exist_ok=True)
        # ffmpeg's expression evaluator fails ("Cannot allocate memory") beyond ~120 eq() terms, so long episodes
        # are decoded in batches of SELECT_BATCH frames (one decode per batch, still far fewer than one per frame).
        for start in range(0, len(order), SELECT_BATCH):
            batch = order[start:start + SELECT_BATCH]
            expr = '+'.join(f'eq(n\\,{n})' for n in batch)
            subprocess.run([self.ff, '-v', 'error', '-i', str(self.video), '-vf', f'select={expr}', '-fps_mode', 'passthrough',
                            '-start_number', '0', '-y', str(tmp / '%04d.png')], check=True)
            for k, n in enumerate(batch):
                src = tmp / f'{k:04d}.png'
                for out in by_frame[n]:
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(src.read_bytes())
            for f in tmp.iterdir():
                f.unlink()
        tmp.rmdir()


def frame(video: Path, t: float, out: Path, ff: str = 'ffmpeg') -> Path | None:
    """One frame (kept for callers outside the collector)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ff, '-v', 'error', '-ss', f'{max(0.0, t):.3f}', '-i', str(video), '-frames:v', '1', '-y', str(out)],
                   check=False)
    return out if out.exists() else None


def sheet(items: list[tuple[Path, str]], out: Path, cols: int = 6, w: int = 270, h: int = 480) -> Path:
    rows = (len(items) + cols - 1) // cols
    img = Image.new('RGB', (cols * w, rows * (h + 26)), (10, 10, 12))
    d = ImageDraw.Draw(img)
    for k, (path, label) in enumerate(items):
        x, y = (k % cols) * w, (k // cols) * (h + 26)
        with Image.open(path) as im:
            img.paste(im.convert('RGB').resize((w, h)), (x, y + 26))
        d.text((x + 4, y + 6), label, fill=(255, 214, 10), font=graphics_v2.font(16, bold=False))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=88)
    return out


def caption_readability(path: Path, box: tuple[float, float, float, float]) -> dict:
    """Background behind the caption with text (near white) and outline (near black) masked out."""
    with Image.open(path) as im:
        a = np.asarray(im.convert('L'), dtype=np.float32)
    H, W = a.shape
    x0, y0, x1, y1 = int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)
    region = a[y0:y1, x0:x1]
    bg = region[(region > 30) & (region < 225)]
    if bg.size < 50:
        return {'bg_mean': None, 'bg_std': None, 'risk': False, 'note': 'background fully covered by text/outline'}
    mean, std = float(bg.mean()), float(bg.std())
    return {'bg_mean': round(mean, 1), 'bg_std': round(std, 1), 'risk': bool(mean > 185 or (mean > 150 and std > 60))}


def collect(folder: Path, ff: str = 'ffmpeg') -> dict:
    """-> evidence dict (also written to reports/creative/evidence.json)."""
    t0 = time.time()
    folder = Path(folder)
    video = folder / 'video.mp4'
    out = folder / 'reports' / 'creative'
    tl = read_json(folder / 'timeline_v2.json') or {}
    pro = read_json(folder / 'pro_job.json') or {}
    dec = {r['shot_id']: r for r in (read_json(folder / 'asset_decisions.json') or {}).get('shots') or []}
    fps = int(tl.get('fps') or 30)
    shots = tl.get('shots') or []
    total = (tl.get('duration_frames') or 0) / fps
    missing = []
    grab = Frames(video, fps, ff)
    frames: dict[str, list] = {'hook': [], 'cuts': [], 'shots': [], 'graphics': [], 'captions': []}
    for t in HOOK_TIMES:
        if t < total:
            frames['hook'].append((grab(t, out / 'frames' / f'hook_{t:05.2f}.png'), f't={t:.1f}s {shot_at(shots, t, fps)}'))
    for a, b in zip(shots, shots[1:]):
        c = b['start_frame'] / fps
        for t, tag in ((c - 0.1, 'before'), (c + 0.1, 'after')):
            frames['cuts'].append((grab(t, out / 'frames' / f'cut_{c:06.2f}_{tag}.png'),
                                   f't={t:.2f}s {tag} cut {a["shot_id"]}>{b["shot_id"]}'))
    for s in shots:
        a, b = s['start_frame'] / fps, s['end_frame'] / fps
        frames['shots'].append((grab((a + b) / 2, out / 'frames' / f'mid_{s["shot_id"]}.png'),
                                f't={(a + b) / 2:.1f}s {s["shot_id"]} {s["kind"]}'))
        if s['kind'] == 'graphic':
            for t, tag in ((a + 0.15, 'start'), (a + (b - a) * 0.45, 'reveal'), (b - 0.1, 'end')):
                frames['graphics'].append((grab(t, out / 'frames' / f'gfx_{s["shot_id"]}_{tag}.png'), f't={t:.1f}s {s["shot_id"]} {tag}'))
    cues = (tl.get('captions') or {}).get('cues') or []
    cue_frames = [(k, c, (c['start'] + c['end']) / 2) for k, c in enumerate(cues)]
    for k, c, t in cue_frames:
        grab(t, out / 'frames' / f'cue_{k:03d}.png')
    grab.extract(int(tl.get('duration_frames') or 0))
    for name in list(frames):
        kept = [(p, label) for p, label in frames[name] if p.exists()]
        if len(kept) < len(frames[name]):
            missing.append(f'{len(frames[name]) - len(kept)} {name} frame(s) could not be decoded')
        frames[name] = kept
    prof = (read_json(folder / 'creative_profile.json') or {}).get('payload') or {}
    sy = (prof.get('captions') or {}).get('safe_y') or [.12, .76]
    band = (0.06, sy[1] - 0.16, 0.94, sy[1] - 0.005)
    readability = []
    for k, c, t in cue_frames:
        p = out / 'frames' / f'cue_{k:03d}.png'
        if not p.exists():
            missing.append(f'caption frame {k}')
            continue
        r = caption_readability(p, band)
        readability.append({'cue': k, 'text': c['text'], 't': round(t, 2), 'cps': c.get('cps'), **r})
        if k % 3 == 0 or r['risk']:                     # a third of the cues + every risky one at full resolution
            with Image.open(p) as im:
                W, H = im.size
                crop = im.crop((0, int(band[1] * H) - 40, W, int(band[3] * H) + 20))
                cp = out / 'frames' / f'cue_{k:03d}_band.png'
                crop.save(cp)
            frames['captions'].append((cp, f't={t:.1f}s cue {k}'))
    sheets = {}
    for name, items in frames.items():
        if items:
            sheets[name] = str(sheet(items, out / f'sheet_{name}.jpg', cols=4 if name == 'captions' else 6,
                                     w=540 if name == 'captions' else 270, h=170 if name == 'captions' else 480))
        elif name in ('hook', 'shots'):
            missing.append(f'no {name} frames')
    qc = read_json(folder / 'qc.json') or {}
    align = read_json(folder / 'alignment.json') or {}
    man = read_json(folder / 'narration_manifest.json') or {}
    basis, why = cq.voice_status(folder)
    ev = {
        'video_sha256': cq.sha_file(video), 'language': pro.get('lang', 'en'), 'title': pro.get('title'),
        'hook_text': pro.get('hook_text'), 'script': pro.get('script'),
        'claims': [{k: c.get(k) for k in ('id', 'claim', 'status')} for c in pro.get('claims') or []],
        'shots': [{'shot_id': s['shot_id'], 'beat_id': s['beat_id'], 'kind': s['kind'],
                   'from': round(s['start_frame'] / fps, 2), 'to': round(s['end_frame'] / fps, 2),
                   'purpose': s.get('purpose'), 'move': s.get('move'),
                   'asset': (dec.get(s['shot_id'], {}).get('selected') or {}).get('title') if s['kind'] != 'graphic' else None,
                   'role': s.get('role'), 'depiction': s.get('depiction'), 'on_screen_label': s.get('context_label'),
                   'credit': s.get('credit'), 'graphic': (s.get('graphic') or {}).get('type')} for s in shots],
        'captions': [{'t': r['t'], 'text': r['text'], 'cps': r['cps'], 'background_risk': r['risk']} for r in readability],
        'measurements': {'timeline': tl.get('metrics'), 'exceptions': tl.get('exceptions'),
                         'loudness_lufs': qc.get('integrated_lufs'), 'true_peak': qc.get('true_peak'),
                         'technical_qc_pass': qc.get('pass'),
                         'caption_risk_cues': [r['cue'] for r in readability if r['risk']],
                         'asr_accuracy_diagnostic': align.get('accuracy'),
                         'unaligned_words': sum(1 for w in align.get('words') or [] if not w.get('aligned'))},
        'narration': {'owner_listened': basis == 'owner', 'voice_basis': basis or 'unverified', 'status': why,
                      'seconds': man.get('seconds'),
                      'segments': len(man.get('segments') or [])},
        'sheets': sheets, 'missing': missing,
        # Phase 8.10b: the channel's chosen voice and look (frozen for this video) and the style each shot used, so
        # the reviewer judges the video against what was ordered, not against a generic look
        'creative_choice': creative_choice(prof, tl),
        'approved_reference': approved_reference(folder, prof),
        'collector_seconds': round(time.time() - t0, 1)}
    write_json(out / 'evidence.json', ev)
    return ev


APPROVED_TREATMENTS = [
    'Kokoro voice 3 narration; 50% cinematic + 50% investigative hybrid',
    'investigative evidence prints with red EXHIBIT stamps and honest on-screen labels (examples labelled as examples)',
    'cinematic slam / typewriter hook titles; bold outlined word-by-word captions',
    'numbered step graphics and shape comparisons for mechanisms; real archive photos held as evidence']


def approved_reference(folder: Path, payload: dict) -> dict | None:
    """Phase 8.10c calibration (28 Nov): the owner approved this look on a finished video. Given to the reviewer only
    when this video uses the same voice and style weights as the owner-approved profile (_studio of the data root)."""
    try:
        ap = json.loads((Path(folder).parents[2] / '_studio' / 'approved_creative_profile.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, IndexError):
        return None
    creative = (payload or {}).get('creative') or {}
    want = ap.get('creative_prefs') or {}
    if (creative.get('voice') or {}).get('id') != want.get('voice') or creative.get('weights') != want.get('styles'):
        return None
    return {'owner_approved': True, 'approved_at': ap.get('approved_at'), 'treatments': APPROVED_TREATMENTS,
            'scope': 'the look only; facts, rights, legibility and technical quality are judged as always'}


def creative_choice(payload: dict, timeline: dict) -> dict | None:
    """The voice + style preset of this video (None for a video made before presets)."""
    c = payload.get('creative') if isinstance(payload, dict) else None
    if not c:
        return None
    return {'voice': {k: (c.get('voice') or {}).get(k) for k in ('id', 'name', 'engine')},
            'styles': {sid: {'weight': c['weights'].get(sid), 'name': st.get('name'),
                             'render': {k: (st.get('render') or {}).get(k) for k in ('film', 'still', 'title', 'impact')},
                             'tone': (st.get('writing') or {}).get('tone')}
                       for sid, st in (c.get('styles') or {}).items()},
            'lead_style': c.get('lead_style'),
            'style_per_shot': ((timeline.get('style') or {}).get('per_shot') or {})}


def shot_at(shots: list, t: float, fps: int) -> str:
    f = int(t * fps)
    return next((s['shot_id'] for s in shots if s['start_frame'] <= f < s['end_frame']), '')


def gates(folder: Path, ev: dict) -> dict:
    """Hard gates and evidence completeness, computed here - never taken from the reviewer."""
    from sections.pictures import provenance
    qc = read_json(folder / 'qc.json') or {}
    facts = read_json(folder / 'factcheck.json') or {}
    align = read_json(folder / 'alignment.json') or {}
    tl = read_json(folder / 'timeline_v2.json') or {}
    digest = ev['video_sha256']
    missing = list(ev['missing'])
    narration = cq.sha_file(folder / 'narration.wav') if (folder / 'narration.wav').exists() else ''
    if (align.get('key') or {}).get('audio_sha256') != narration:
        missing.append('alignment does not belong to the current narration')
    if (tl.get('audio') or {}).get('narration_sha256') != narration:
        missing.append('the timeline was built for another narration')
    used = {c for s in (read_json(folder / 'beats.json') or {}).get('beats') or [] for c in s.get('claims') or []}
    status = {c['id']: c.get('status') for c in facts.get('claims') or []}
    fact_problems = list(facts.get('problems') or []) + [f'{c} is not verified' for c in sorted(used) if status.get(c) != 'verified']
    return {'technical': qc.get('pass') is True and qc.get('video_sha256') == digest,
            'rights': [p.what for p in provenance.problems(folder, digest) if p.severity != 'warning'],
            'facts': fact_problems, 'listened': cq.voice_status(folder), 'evidence': missing}


def review(folder: Path, snap: dict, ask=None, ff: str = 'ffmpeg') -> dict:
    """Collect evidence, ask P8, score on the server; writes creative_qc.json (previous reports kept per round)."""
    from sections.common import ask_json
    folder = Path(folder)
    ev = collect(folder, ff)
    g = gates(folder, ev)
    answer = ask_json(cq.prompt(ev), cq.validate, ask=ask, effort='high', prefer='codex')
    verdict = cq.score(answer, snap['payload']['creative_rubric'], g)
    old = read_json(folder / cq.FILE) or {}
    rec = {'schema_version': 1, 'video_sha256': ev['video_sha256'], 'inputs': cq.fingerprints(folder),
           'reviewer': {'prompt': cq.REVIEWER_REVISION, 'rubric_revision': snap['payload']['creative_rubric']['revision'],
                        'independence': 'separate call and role, producer verdicts not shown; same AI family possible '
                                        '(disclosed); cannot hear audio'},
           'created_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'evidence': {k: ev[k] for k in ('sheets', 'missing', 'measurements',
                                                                                              'narration', 'collector_seconds')},
           'gates': {**g, 'listened': list(g['listened'])}, 'review': answer, 'score': verdict,
           'repair_plan': cq.route(answer), 'history': (old.get('history') or []) + ([{k: old.get(k) for k in
                                                                                       ('video_sha256', 'score', 'created_at')}] if old else [])}
    write_json(folder / cq.FILE, rec)
    return rec


if __name__ == '__main__':
    import sys
    from sections.setup import profile
    print(json.dumps(review(Path(sys.argv[1]), profile.load(Path(sys.argv[1])))['score'], indent=1))
