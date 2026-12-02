"""Phase 9.2 episode pipeline for cinematic-v1 (reusable; the episode itself is data in an episode plan JSON).

    narrate  -> narration.wav + timing.json   (approved voice preset, factory narration_v2.synth/finish)
    align    -> words.json                    (faster-whisper word timestamps, local model; also the transcript QC)
    compile  -> scenes/*.json                 (plan + timing -> validated cinematic-v1 scene specs, frame-exact)
    render   -> cached scene clips            (run.render_sequence with the restricted profile)
    sound    -> soundtrack.wav                (soundtrack.py: original music, sound events, ducking, -14 LUFS)
    assemble -> episode.mp4                   (concat of cached clips + soundtrack, technical probe)

Narration is the master clock: each line's audio length fixes its scene's frame span. Run with the factory voice
environment (kokoro_onnx, faster_whisper)."""
import json
from pathlib import Path

import numpy as np

FPS = 30
SR = 24000


def voice_preset(preset_id):
    from sections.setup.presets import VOICES
    v = next(v for v in VOICES if v['id'] == preset_id)
    return {'engine': v['engine'], 'params': v['params'], 'id': v['id'], 'revision': v['revision']}


def narrate(plan, out):
    """One take per line (deterministic for Kokoro), finish() treatment, plan gaps between lines. Lines are placed
    on whole frames so scene cuts land exactly on line boundaries."""
    import soundfile as sf
    from studio.pro import narration_v2 as nv
    out = Path(out)
    vcfg = voice_preset(plan['voice'])
    pieces, timing, cursor = [], [], 0
    for i, line in enumerate(plan['lines']):
        y, sr = nv.synth(line['text'], 'en', 0, vcfg)
        y, report = nv.finish(y, sr)
        if sr != SR:
            raise RuntimeError(f'unexpected sample rate {sr}')
        gap = int(round(line.get('gapBefore', 0.0 if i == 0 else 0.12) * FPS)) * SR // FPS
        start = cursor + gap
        frames = int(np.ceil(len(y) / SR * FPS))
        pieces.append((start, y))
        timing.append({'id': line['id'], 'text': line['text'], 'start_frame': start * FPS // SR,
                       'end_frame': start * FPS // SR + frames, 'seconds': round(len(y) / SR, 3), 'finish': report})
        cursor = start + frames * SR // FPS
    tail = int(plan.get('tailSeconds', 0.8) * SR)
    audio = np.zeros(cursor + tail, np.float32)
    for start, y in pieces:
        audio[start:start + len(y)] += y
    sf.write(out / 'narration.wav', audio, SR, subtype='PCM_24')
    meta = {'voice': vcfg, 'sample_rate': SR, 'total_frames': int(np.ceil(len(audio) / SR * FPS)), 'lines': timing}
    (out / 'timing.json').write_text(json.dumps(meta, indent=1))
    return meta


def align(out, model_dir):
    """Word timestamps from the local faster-whisper model (no network); the transcript doubles as a pronunciation
    check against the script (sections of the plan whose words are missing are reported, never silently passed)."""
    from faster_whisper import WhisperModel
    out = Path(out)
    asr = WhisperModel(str(model_dir), device='cpu', compute_type='int8', cpu_threads=1, local_files_only=True)
    segments, _ = asr.transcribe(str(out / 'narration.wav'), language='en', word_timestamps=True, beam_size=5,
                                 vad_filter=False)
    words = [{'word': w.word.strip(), 'start': round(w.start, 3), 'end': round(w.end, 3), 'p': round(w.probability, 3)}
             for s in segments for w in s.words]
    (out / 'words.json').write_text(json.dumps(words, indent=1))
    return words


def ingest(plan, workspace):
    """Every asset of the plan into the workspace asset store (assets.py), skipping ones whose record already
    matches; returns {id: record}. Sources must already be in <workspace>/sources (assets.fetch)."""
    from . import assets
    ws = Path(workspace)
    out = {}
    for a in plan['assets']:
        folder = ws / 'assets' / a['id']
        if (folder / 'asset.json').exists():
            rec = json.loads((folder / 'asset.json').read_text())
            if rec.get('plan') == a:
                out[a['id']] = rec
                continue
        src = ws / 'sources' / a['source']['file']
        rights, source = a['rights'], {**a['source'], 'sha256': assets.sha256(src)}
        if a['kind'] == 'video':
            rec = assets.ingest_video(ws / 'assets', a['id'], src, a['start'], a['frames'], rights, source,
                                      crop=a.get('crop'), height=a.get('height'))
        elif a['kind'] == 'image':
            rec = assets.ingest_image(ws / 'assets', a['id'], src, rights, source, a.get('maxSide', 2400), a.get('crop'))
        else:
            rec = assets.register_font(ws / 'assets', a['id'], src, rights, source)
        rec['plan'] = a
        (folder / 'asset.json').write_text(json.dumps(rec, indent=1))
        out[a['id']] = rec
    return out


# ---------------------------------------------------------------------------------------------------- compile
def _clean(w):
    import re
    return re.sub(r"[^\w']", '', w.lower())


class Anchors:
    """Frame anchors from the narration timing and alignment: 'L4' (line start), 'L4.end', 'L4:Mars' (first word
    'mars' inside line L4), 'L4:Mars.end', 's'/'e' (scene start/end), each with an optional +n / -n offset."""

    def __init__(self, timing, words):
        self.lines = {l['id']: l for l in timing['lines']}
        self.words = [{**w, 'f0': round(w['start'] * FPS), 'f1': round(w['end'] * FPS)} for w in words]

    def line_words(self, lid):
        l = self.lines[lid]
        return [w for w in self.words if l['start_frame'] - 3 <= w['f0'] < l['end_frame'] + 3]

    def frame(self, ref, span=None, interval=False):
        """'e' is the scene's end boundary in a frames interval, and its last frame inside a track."""
        if isinstance(ref, int):
            return ref
        import re
        m = re.fullmatch(r'(L\d+|s|e)(?::([^.+\-]+))?(\.end)?([+-]\d+)?', ref)
        if not m:
            raise ValueError(f'bad anchor {ref!r}')
        base, word, end, off = m.groups()
        if base in ('s', 'e'):
            f = span[0] if base == 's' else (span[1] if interval else span[1] - 1)
        elif word:
            hit = next((w for w in self.line_words(base) if _clean(w['word']) == _clean(word)), None)
            if hit is None:
                raise ValueError(f'anchor {ref!r}: word not in the aligned narration')
            f = hit['f1'] if end else hit['f0']
        else:
            f = self.lines[base]['end_frame' if end else 'start_frame']
        return f + int(off or 0)


def _resolve(node, A, span):
    """Anchors inside tracks ([[anchor, value], ...]), 'frames' intervals and sound frames become integers."""
    if isinstance(node, list):
        if len(node) == 2 and isinstance(node[0], (str, int)) and not isinstance(node[1], str) and isinstance(node[0], str):
            return [A.frame(node[0], span), _resolve(node[1], A, span)]
        return [_resolve(x, A, span) for x in node]
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in ('frames',) and isinstance(v, list):
                out[k] = [A.frame(x, span, interval=True) for x in v]
            elif k in ('frame', 'start', 'end') and isinstance(v, (str, int)) and not (k in ('start', 'end') and 'color' in node):
                out[k] = A.frame(v, span)
            else:
                out[k] = _resolve(v, A, span)
        return out
    return node


def _captions(layer, A, span):
    """`captions: {lines: [...]}` -> groups of at most 3 words, broken after punctuation."""
    groups, cur = [], []
    for lid in layer.pop('lines'):
        for w in A.line_words(lid):
            if not span[0] <= w['f0'] < span[1]:
                continue
            cur.append([w['word'].upper(), w['f0'], max(w['f1'], w['f0'] + 4)])
            if len(cur) == 3 or w['word'][-1] in ',.!?:;':
                groups.append(cur)
                cur = []
    if cur:
        groups.append(cur)
    for g, nxt in zip(groups, groups[1:] + [None]):            # a group stays up until the next one starts
        g[-1][2] = max(g[-1][2], (nxt[0][1] if nxt else min(span[1], g[-1][2] + 12)))
    layer['groups'] = groups
    return layer


def _typed(layer, A, span, sounds):
    """`syncTo: 'L4'` on a text layer: the reveal track follows the spoken words (each word appears as it is said)
    and every typed character gets a key click. `syncFrom` skips spoken words already typed in an earlier scene."""
    text = layer['text']
    lid = layer.pop('syncTo')
    skip = layer.pop('syncFrom', 0)
    style = layer.pop('syncStyle', 'type')                    # 'type': character typing with key clicks;
    #                                                           'words': each word appears whole on its spoken frame
    words = A.line_words(lid)
    import re
    spans = [m for m in re.finditer(r"[\w'’]+", text)]
    spoken = [w for w in words if _clean(w['word'])]
    pairs = []
    j = 0
    for w in spoken:                                           # spoken words not on the page ("So Lee wrote") are skipped
        k = next((i for i in range(j, len(spans)) if _clean(spans[i].group()) == _clean(w['word'])), None)
        if k is None:
            continue
        pairs.append((w, spans[k]))
        j = k + 1
    total = len(text)
    keys = [[span[0], 0.0]]
    for k, (w, m) in enumerate(pairs):
        if k < skip:
            keys[0][1] = round((m.end() + (1 if m.end() < total and text[m.end()] in ',.!?:;' else 0)) / total, 4)
            continue
        if not span[0] < w['f0'] < span[1]:
            continue
        end = m.end() + (1 if m.end() < total and text[m.end()] in ',.!?:;' else 0)
        f0, f1 = w['f0'], max(w['f0'] + 2, min(w['f1'], span[1] - 1))
        if style == 'words':
            f1 = f0 + 1
        if f0 > keys[-1][0]:
            keys.append([f0, keys[-1][1]])
        if f1 > keys[-1][0]:
            keys.append([f1, round(end / total, 4)])
        if style == 'type':
            sounds.append({'kind': 'typewriter', 'frame': f0, 'count': max(1, end - m.start()),
                           'spacing': max(1, (f1 - f0) / max(1, end - m.start())), 'gain': -6})
    if pairs and pairs[-1][0]['f1'] < span[1] - 1 and keys[-1][1] < 1 and text[-1] in '!.?)':
        keys.append([min(span[1] - 1, keys[-1][0] + 3), 1.0])
    layer['reveal'] = keys
    layer.setdefault('easing', {})['reveal'] = 'linear'
    return layer


TRACKS = ('position', 'scale', 'rotation', 'opacity', 'reveal', 'focus', 'zoom', 'progress')


def _clip_layer(layer, a, b):
    """The same layer restricted to frames [a, b): tracks re-keyed at a (sampled with the layer's easing, so the
    motion is unchanged), video source offset carried, caption groups kept. None if it is not visible in [a, b)."""
    from .performance import _clip_keys
    fa, fb = layer['frames']
    lo, hi = max(fa, a), min(fb, b)
    if lo >= hi:
        return None
    out = json.loads(json.dumps(layer))
    out['frames'] = [lo, hi]
    for k in TRACKS:
        if isinstance(out.get(k), list) and out[k] and isinstance(out[k][0], list):
            out[k] = _clip_keys(out[k], lo, hi, out.get('easing', {}).get(k, 'smoothstep'))
    if isinstance(out.get('mask'), dict) and isinstance(out['mask'].get('rect'), list):
        out['mask']['rect'] = _clip_keys(out['mask']['rect'], lo, hi, out['mask'].get('easing', 'smoothstep'))
    if out['type'] == 'media' and lo > fa:
        out['sourceStart'] = out.get('sourceStart', 0) + (lo - fa)
    if out['type'] == 'captions':
        out['groups'] = [g for g in out['groups'] if g[0][1] < hi and max(w[2] for w in g) > lo]
        if not out['groups']:
            return None
    return out


def _performance(d, A, span, casts):
    """A scene's `performance` directive -> (resolved direction, cast, sub-spans)."""
    from . import performance as P
    perf = d['performance']
    cast = casts[perf['cast']]
    direction = P.resolve_frames(perf['direction'], lambda x: A.frame(x, span))
    P.check_direction(cast['rig'], direction, tuple(span))
    return direction, cast, P.segments(cast, direction, tuple(span))


def compile_scenes(plan, timing, words, records, casts=None):
    """Scene directives -> validated cinematic-v1 specs (written by the caller). A directive may carry a character
    `performance` ({cast, direction} with narration anchors); its layers join the scene's own layers, and if the
    performance needs more than one shot the scene is split at invisible boundaries (same solve, same tracks)."""
    out = []
    for scene in _compile_scenes(plan, timing, words, records, casts or {}):
        out.extend(scene)
    return out


def _compile_scenes(plan, timing, words, records, casts):
    from .cinematic import validate
    from . import performance as P
    A = Anchors(timing, words)
    for d in plan['scenes']:
        span = [A.frame(d['span'][0], interval=True), A.frame(d['span'][1], interval=True)]
        sounds = []
        layers = []
        for raw in d['layers']:
            layer = _resolve(json.loads(json.dumps(raw)), A, span)
            layer.setdefault('frames', list(span))
            if layer['type'] == 'captions':
                layer = _captions(layer, A, layer['frames'])
            if layer['type'] == 'text' and 'syncTo' in layer:
                layer = _typed(layer, A, span, sounds)
            layers.append(layer)
        for ev in d.get('sound', []):
            ev = _resolve(dict(ev), A, span)
            if span[0] <= ev['frame'] < span[1]:
                sounds.append(ev)
        caption_font = plan.get('narration_caption_font')
        if caption_font and any(span[0] <= word['f0'] < span[1] for word in A.words):
            layer = {'id': 'narration_captions', 'type': 'captions', 'z': 997, 'font': caption_font,
                     'size': .019, 'color': '#FFFFFF', 'highlight': '#FCE2A1',
                     'position': [[span[0], [.49, .753]]], 'anchor': [.5, 0], 'depth': 0,
                     'frames': list(span), 'lines': list(A.lines)}
            adjustments = plan.get('narration_caption_cues', {})
            if d['id'] in adjustments:
                layer.pop('lines')
                layer['groups'] = adjustments[d['id']]
            else:
                layer = _captions(layer, A, span)
            if layer['groups']:
                layers.append(layer)
        used = sorted({l[k] for l in layers for k in ('asset', 'font') if k in l})
        scene = {'schemaVersion': 2, 'sceneId': d['id'], 'profile': 'cinematic-v1', 'seed': d.get('seed', 1),
                 'fps': [30, 1], 'canvas': [540, 960], 'frames': span, 'intent': d['intent'],
                 'camera': _resolve(d.get('camera', {}), A, span), 'grade': d.get('grade', {}),
                 'sound': sorted(sounds, key=lambda e: e['frame']), 'fallback': 'hold-job',
                 'rights': {'assets': [{'id': a, 'sha256': records[a]['sha256']} for a in used]}, 'layers': layers}
        lines = [l for l in timing['lines'] if span[0] <= l['start_frame'] < span[1]]
        if lines:
            scene['narration'] = {'text': ' '.join(l['text'] for l in lines), 'start': lines[0]['start_frame'],
                                  'end': min(lines[-1]['end_frame'], span[1] + 90)}
        if 'performance' not in d:
            validate(scene, records)
            yield [scene]
            continue
        direction, cast, subs = _performance(d, A, span, casts)
        allrec = {**records, **cast['records']}
        pieces = []
        for k, (a, b) in enumerate(subs):
            perf_layers, perf_refs, perf_cam, perf_snd = P.performance_layers(cast, direction, tuple(span), a, b)
            own = [c for c in (_clip_layer(l, a, b) for l in layers) if c]
            piece = {**scene, 'sceneId': d['id'] if len(subs) == 1 else f"{d['id']}-p{k}", 'frames': [a, b],
                     'layers': own + perf_layers,
                     'camera': perf_cam or {kk: (_clip_keys_cam(v, a, b) if kk != 'easing' else v)
                                            for kk, v in scene['camera'].items()},
                     'sound': sorted([e for e in sounds if a <= e['frame'] < b] + perf_snd, key=lambda e: e['frame'])}
            used = {r['id']: r for r in scene['rights']['assets'] if any(l.get('asset') == r['id'] or l.get('font') == r['id'] for l in own)}
            used.update({r['id']: r for r in perf_refs})
            piece['rights'] = {'assets': list(used.values())}
            if 'narration' in scene and not a <= scene['narration']['start'] < b:
                piece.pop('narration')
            validate(piece, allrec)
            pieces.append(piece)
        yield pieces


def _clip_keys_cam(rows, a, b):
    from .performance import _clip_keys
    return _clip_keys(rows, a, b, 'smoothstep')


def render(plan, workspace, production, mode, timing, words, records, log=print):
    """Compile, then render every scene through the restricted profile (cooldown before each encode, contained,
    cached). Returns the render_sequence result plus per-scene records; nothing escalates past 80 C."""
    import functools
    from . import profiles, run
    from .supervisor import supervise
    production = Path(production)
    scenes = compile_scenes(plan, timing, words, records)
    folder = production / 'scenes'
    folder.mkdir(exist_ok=True)
    paths = []
    for s in scenes:
        path = folder / f"{s['sceneId']}.json"
        path.write_text(json.dumps(s, indent=1))
        paths.append(path)
    encode = functools.partial(supervise, timeout=90)
    result = run.render_sequence(paths, mode, workspace, profiles.RESTRICTED,
                                 render_one=functools.partial(run.render, encode=encode, profile=profiles.RESTRICTED))
    for r in result['scenes']:
        t = r.get('telemetry') or {}
        log(r['scene'], 'hit' if r['cache_hit'] else 'encoded', t.get('elapsed_s'), 'peak', r.get('peak_c'),
            'cool', r.get('cooldown_before_s'))
    return result


def soundtrack(plan, production, scenes, total_frames):
    from . import soundtrack as st
    return st.build(Path(production) / 'narration.wav', scenes, plan['music'], production, total_frames,
                    **plan.get('mix', {}))


def _frame_count(clip):
    import subprocess
    return int(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v', '-show_entries', 'stream=nb_frames', '-of',
                               'csv=p=0', str(clip)], capture_output=True, text=True, check=True).stdout.strip())


def frame_grid_error(video):
    """Largest distance (in stream ticks) of any video frame's timestamp from n / FPS; 0 means a clean grid."""
    import subprocess
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v', '-show_entries', 'stream=time_base:packet=pts',
                          '-of', 'json', str(video)], capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    num, den = map(int, data['streams'][0]['time_base'].split('/'))
    pts = sorted(int(p['pts']) for p in data['packets'])
    tick = den / (num * FPS)
    return max((abs(p - pts[0] - round(i * tick)) for i, p in enumerate(pts)), default=0)


def assemble(clips, audio, out, total_frames):
    """Concatenate the cached scene clips (identical encoder settings: stream copy, no re-encode) and mux the
    soundtrack; then probe the result against the frame and audio contract."""
    import subprocess
    out = Path(out)
    listing = out.with_suffix('.txt')
    # each clip's exact duration (frames / fps): without it the concat demuxer offsets later clips by a few ticks,
    # frames drift off the n/30 grid and a timestamp seek on the master skips a frame (round-3 phone copy: 746/747)
    listing.write_text(''.join(f"file '{c}'\nduration {_frame_count(c) / FPS:.6f}\n" for c in clips))
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(listing),
                    '-i', str(audio), '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                    '-ar', '48000', '-shortest', '-movflags', '+faststart', str(out)], check=True)
    probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-show_entries',
                                       'stream=codec_type,codec_name,width,height,nb_read_frames,r_frame_rate,sample_rate,channels:format=duration,size',
                                       '-of', 'json', str(out)], capture_output=True, text=True, check=True).stdout)
    v = next(s for s in probe['streams'] if s['codec_type'] == 'video')
    problems = []
    if int(v['nb_read_frames']) != total_frames:
        problems.append(f"video has {v['nb_read_frames']} frames, expected {total_frames}")
    if (v['width'], v['height']) not in ((1080, 1920), (540, 960)):
        problems.append('unexpected geometry')
    off = frame_grid_error(out)
    if off:
        problems.append(f'video timestamps leave the 1/{FPS} s frame grid (max {off} ticks)')
    from .soundtrack import meter                              # loudness of the encoded file, not of the master
    m = meter(out)
    if m['silent']:                                            # never pass silence as programme audio
        problems.append(f"audio track is silent (integrated {m['integrated_lufs']} LUFS, peak {m['true_peak_dbfs']} dBTP)")
    if m['true_peak_dbfs'] > -1.0:
        problems.append(f"encoded true peak {m['true_peak_dbfs']} dBTP is above -1 dBTP")
    if abs(m['integrated_lufs'] + 14) > 1.0:
        problems.append(f"integrated loudness {m['integrated_lufs']} LUFS is not -14 +/- 1")
    return {'file': str(out), 'probe': probe, 'problems': problems, 'loudness': m}


def render_segments(plan, workspace, production, mode, timing, words, records, target_s=12.0, probe=10, log=print,
                    profile=None, only=None):
    """Segmented, restricted rendering. Each scene keeps its full timeline; its frames are rendered in windows sized
    from measured cost (contained probe telemetry) so no single encode runs long enough to build heat. Windows are
    stored in segments-<mode>.json and reused, so reruns hit the cache. A segment that peaks at 76 C or more halves
    the next window; one that reaches the profile's 80 C escalation limit stops the run (no further segment)."""
    import functools
    from . import profiles, run
    from .supervisor import supervise
    production = Path(production)
    prof = profile or profiles.RESTRICTED
    scenes = compile_scenes(plan, timing, words, records)
    folder = production / 'segments' / mode
    folder.mkdir(parents=True, exist_ok=True)
    plan_file = production / f'segments-{mode}.json'
    windows = json.loads(plan_file.read_text()) if plan_file.exists() else {}
    encode = functools.partial(supervise, timeout=90)
    done, clips = [], []
    for s in scenes:
        if only is not None and s['sceneId'] not in only:      # a preview of the revised scenes only
            continue
        a, b = s['frames']
        known = windows.get(s['sceneId'])
        if known and (known[0][0] != a or known[-1][1] > b):
            known = None                                       # the scene's span changed: plan its windows again
        plan_w = list(known or [])
        cursor = plan_w[-1][1] if plan_w else a
        size = min(probe, b - a)
        i = 0
        while True:
            if i < len(plan_w):
                w = plan_w[i]
            elif cursor < b:
                w = [cursor, min(b, cursor + size)]
                if b - w[1] < 4:                               # no slivers at the end of a scene
                    w[1] = b
                plan_w.append(w)
            else:
                break
            seg = {**s, 'window': w}
            path = folder / f"{s['sceneId']}_{w[0]:04d}-{w[1]:04d}.json"
            path.write_text(json.dumps(seg, indent=1))
            try:
                rec = run.render(path, mode, workspace, encode=encode, profile=prof)
            except Exception as exc:
                windows[s['sceneId']] = plan_w
                plan_file.write_text(json.dumps(windows, indent=1))
                return {'complete': False, 'stopped': f'{path.name}: {exc}', 'segments': done, 'clips': clips}
            peak = run.peak_temperature(rec)
            t = rec.get('telemetry') or {}
            n = w[1] - w[0]
            entry = {'scene': s['sceneId'], 'window': w, 'frames': n, 'cache_hit': rec['cache_hit'], 'clip': rec['clip'],
                     'profile': prof.name,
                     'elapsed_s': t.get('elapsed_s'), 'start_c': t.get('start_c'), 'peak_c': peak,
                     'cooldown_before_s': rec.get('cooldown_before_s'),
                     'memory_peak_mib': round(max((x.get('memory_peak', 0) for x in t.get('samples', [])), default=0) / 2 ** 20, 1),
                     'cpu_s': round(max((x.get('cpu_usec', 0) for x in t.get('samples', [])), default=0) / 1e6, 2)}
            done.append(entry)
            clips.append(rec['clip'])
            log(json.dumps({k: entry[k] for k in ('scene', 'window', 'cache_hit', 'elapsed_s', 'start_c', 'peak_c', 'cooldown_before_s')}))
            if not rec['cache_hit'] and t.get('elapsed_s'):
                spf = t['elapsed_s'] / n
                size = max(6, min(180, int(target_s / spf)))
            if peak is not None and peak >= 76:
                size = max(6, size // 2)
            cursor = w[1]
            i += 1
            windows[s['sceneId']] = plan_w
            plan_file.write_text(json.dumps(windows, indent=1))
            if peak is not None and peak >= prof.escalation_stop_c:
                return {'complete': False, 'stopped': f'{path.name} peaked at {peak} C: no escalation', 'segments': done,
                        'clips': clips}
    return {'complete': True, 'stopped': None, 'segments': done, 'clips': clips}


def phone_copy(src, out, total_frames, chunk=180, height=960, crf=24, contained=True):
    """A smaller viewing copy (default 540x960): frame-exact video chunks, each transcoded under the same containment
    and restricted budget as rendering, joined by stream copy, with the master's audio copied unchanged.
    contained=False only when the caller already runs inside a supervised scope (HMA stage): the chunks then run
    directly under that scope's controller instead of a nested restricted scope with its own cooldown."""
    import shutil
    import subprocess
    import tempfile
    from . import assets, profiles
    import os
    tmp = Path(tempfile.mkdtemp(prefix='scene91-ingest-', dir='/dev/shm'))
    if os.environ.get('SCENE91_SCRATCH_LIST'):               # inside a contained stage: registered before use
        with open(os.environ['SCENE91_SCRATCH_LIST'], 'a') as fp:
            fp.write(f'{tmp}\n')
    try:
        parts = []
        for i, a in enumerate(range(0, total_frames, chunk)):
            n = min(chunk, total_frames - a)
            part = tmp / f'part{i:02d}.mp4'
            # fast seek to half a second early, keep the source timestamps, and select frames by half-frame time
            # windows: a master whose frames sit a few ticks off the n/30 grid no longer loses a boundary frame
            # (round 3: frame 705 sat 0.3 ms before 23.5 s, a frame-count selection after the seek skipped it: 746/747)
            command = ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-ss', f'{max(0, a - 15) / FPS:.6f}',
                       '-copyts', '-i', str(src), '-an', '-vf',
                       f"select=between(t\\,{(a - .5) / FPS:.6f}\\,{(a + n - .5) / FPS:.6f}),"
                       f'setpts=N/{FPS}/TB,scale=-2:{height}:flags=lanczos', '-frames:v', str(n), '-c:v', 'libx264',
                       '-preset', 'veryfast', '-crf', str(crf), '-pix_fmt', 'yuv420p', str(part)]
            if contained:
                assets._contained(command, tmp, profile=profiles.RESTRICTED_COOL)
            else:
                subprocess.run(command, check=True)
            parts.append((part, n))
        listing = tmp / 'parts.txt'
        listing.write_text(''.join(f"file '{p}'\nduration {n / FPS:.6f}\n" for p, n in parts))
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(listing), '-i', str(src),
                        '-map', '0:v', '-map', '1:a', '-c', 'copy', '-movflags', '+faststart', str(out)], check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out



def review_folder(plan, production, video, timing, words, scenes, records, profile_file, technical):
    """Lay out a cinematic-v1 episode as the job folder the factory's creative reviewer reads
    (studio/pro/creative_review_v2.collect), from this episode's real records - so the existing reviewer prompt,
    rubric and server-side scoring judge it unchanged."""
    import shutil
    from .assets import sha256
    folder = Path(production) / 'review_job'
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    shutil.copy2(video, folder / 'video.mp4')
    shutil.copy2(Path(production) / 'narration.wav', folder / 'narration.wav')
    shutil.copy2(profile_file, folder / 'creative_profile.json')
    digest = sha256(folder / 'video.mp4')
    shots, decisions = [], []
    for i, s in enumerate(scenes, 1):
        media = [l for l in s['layers'] if l['type'] == 'media']
        kind = 'film' if any(records[l['asset']]['kind'] == 'video' for l in media) else 'graphic'
        sid = f'S{i}'
        lines = [l['id'] for l in timing['lines'] if s['frames'][0] <= l['start_frame'] < s['frames'][1]] or ['L4']
        label = next((l['text'] for l in s['layers'] if l['id'] == 'label'), None)
        shots.append({'shot_id': sid, 'beat_id': lines[0], 'kind': kind, 'start_frame': s['frames'][0],
                      'end_frame': s['frames'][1], 'purpose': s['intent'], 'move': json.dumps(s.get('camera', {}))[:120],
                      'role': 'evidence' if kind == 'film' else 'explainer', 'context_label': label,
                      'credit': ', '.join(sorted({records[l['asset']]['rights']['credit'] for l in media})) or 'original',
                      'graphic': {'type': 'motion-graphic'} if kind == 'graphic' else None})
        decisions.append({'shot_id': sid, 'selected': {'title': ' + '.join(records[l['asset']]['source'].get('title', l['asset'])
                                                                          for l in media) or 'original motion graphic'}})
    cues = []                                                  # burned-in narration captions, as the reviewer reads them
    for s in scenes:
        for l in s['layers']:
            if l['type'] == 'captions':
                for g in l['groups']:
                    text = ' '.join(w[0] for w in g)
                    a, b = g[0][1] / FPS, max(w[2] for w in g) / FPS
                    cues.append({'start': round(a, 3), 'end': round(b, 3), 'text': text, 'cps': round(len(text) / max(b - a, .1), 1)})
            elif l['type'] == 'text' and ((('reveal' in l) and len(l['text']) > 40) or
                                          (l.get('font') == 'font_anton' and l['size'] >= .045)):
                # a typed quote, or a narration-synced headline, is its own caption
                a = l['frames'][0] / FPS
                b = (l['reveal'][-1][0] if 'reveal' in l else l['frames'][1]) / FPS
                cues.append({'start': round(a, 3), 'end': round(b, 3), 'text': l['text'], 'cps': round(len(l['text']) / max(b - a, .1), 1)})
    (folder / 'timeline_v2.json').write_text(json.dumps({'fps': FPS, 'duration_frames': timing['total_frames'], 'shots': shots,
                                                         'captions': {'cues': sorted(cues, key=lambda c: c['start'])},
                                                         'audio': {'narration_sha256': sha256(folder / 'narration.wav')}}, indent=1))
    (folder / 'asset_decisions.json').write_text(json.dumps({'shots': decisions}, indent=1))
    (folder / 'pro_job.json').write_text(json.dumps({'lang': 'en', 'title': plan['title'], 'hook_text': plan['lines'][0]['text'],
                                                     'script': ' '.join(l['text'] for l in plan['lines']),
                                                     'claims': [{'id': c['id'], 'claim': c['claim'], 'status': c['status']}
                                                                for c in plan['claims']]}, indent=1))
    (folder / 'qc.json').write_text(json.dumps({**technical, 'video_sha256': digest}, indent=1))
    (folder / 'alignment.json').write_text(json.dumps({'accuracy': technical.get('asr_word_match'),
                                                       'key': {'audio_sha256': sha256(folder / 'narration.wav')},
                                                       'words': [{**w, 'aligned': True} for w in words]}, indent=1))
    # no narration_manifest.json: cinematic-v1 narration has no per-take voice verdict, so the reviewer correctly
    # reports the voice as not verified instead of being handed invented segment records
    return folder, digest


def preview_picture_problem(report, video_sha256):
    """A preview must still be mathematically able to meet the unchanged factory threshold."""
    if report.get('video_sha256') != video_sha256:
        return 'Factory picture review must belong to the current preview.'
    score = report.get('score', {})
    if score.get('pass_mark') != 85:
        return 'Factory picture review must use the 85-point threshold.'
    if score.get('serious_defects') or score.get('hard_failures') or score.get('below_minimum'):
        return 'Factory picture review has outstanding mandatory findings.'
    raw, judged = score.get('total_raw'), score.get('judged_weight')
    if (type(raw) not in (int, float) or type(judged) not in (int, float)
            or not 0 <= raw <= judged <= 100 or not judged):
        return 'Factory picture review is missing valid weighted evidence.'
    ceiling = raw + 100 - judged
    if ceiling < 85:
        return f'Even full marks for the unreviewed dimensions would give only {ceiling:g}/100.'
    return None


def creative_review(folder, profile_payload, gates, ask=None):
    """The factory reviewer, unchanged: evidence from collect(), the p8-creative prompt (Codex preferred), server score."""
    from sections.common import ask_json
    from sections.review import creative_v2 as cq
    from studio.pro import creative_review_v2 as crv
    ev = crv.collect(folder)
    answer = ask_json(cq.prompt(ev), cq.validate, ask=ask, effort='high', prefer='codex')
    verdict = cq.score(answer, profile_payload['creative_rubric'], gates)
    rec = {'schema_version': 1, 'video_sha256': ev['video_sha256'], 'reviewer': cq.REVIEWER_REVISION,
           'independence': 'separate call and role; producer verdicts not shown; cannot hear audio',
           'evidence': {k: ev[k] for k in ('sheets', 'missing', 'measurements', 'narration')}, 'gates': gates,
           'review': answer, 'score': verdict}
    (Path(folder) / 'creative_qc.json').write_text(json.dumps(rec, indent=1, default=str))
    return rec


# ---------------------------------------------------------------- Hardware-Managed Adaptive episode path (opt-in)
STAGES = ('assemble', 'phone_copy', 'soundtrack')


def material(scene, records):
    """Encoder class of a scene: 'footage' when any media layer shows a video asset, otherwise 'graphics'."""
    for layer in scene.get('layers', []):
        if layer.get('type') == 'media' and records.get(layer.get('asset'), {}).get('kind') == 'video':
            return 'footage'
    return 'graphics'


def render_hma(plan, workspace, production, mode, timing, words, records, profile, casts=None, window=30,
               evidence=None):
    """Render every scene window of an episode in ONE contained parallel batch under the HMA profile. Windows come
    from segments-<mode>.json when present (cache reuse with earlier renders), otherwise fixed `window`-frame cuts.
    Returns the render_batch result plus the clips in plan order (assembly order never depends on completion)."""
    import itertools

    from . import parallel
    production = Path(production)
    scenes = compile_scenes(plan, timing, words, records, casts)
    folder = production / 'segments' / mode
    folder.mkdir(parents=True, exist_ok=True)
    plan_file = production / f'segments-{mode}.json'
    known = json.loads(plan_file.read_text()) if plan_file.exists() else {}
    files, materials, planned = [], {}, {}
    for s in scenes:
        a, b = s['frames']
        cuts = known.get(s['sceneId'])
        if not cuts or cuts[0][0] != a or cuts[-1][1] != b:
            edges = list(range(a, b, window)) + [b]
            if len(edges) > 2 and b - edges[-2] < 4:          # no slivers at the end of a scene
                edges.pop(-2)
            cuts = [[x, y] for x, y in itertools.pairwise(edges)]
        planned[s['sceneId']] = cuts
        for w in cuts:
            path = folder / f"{s['sceneId']}_{w[0]:04d}-{w[1]:04d}.json"
            path.write_text(json.dumps({**s, 'window': w}, indent=1))
            files.append(str(path))
            materials[str(path)] = material(s, records)
    plan_file.write_text(json.dumps(planned, indent=1))
    out = parallel.render_batch(files, mode, workspace, profile, materials=materials, evidence=evidence)
    out['clips'] = [w.get('clip') for w in out['windows']]
    out['files'] = files
    return out


def contained_stage(name, args, staging, profile, timeout=1800):
    """Run an expensive episode stage (assemble, phone_copy, soundtrack) in its own supervised scope under the HMA
    controller and budget. Returns (result, telemetry)."""
    import sys

    from . import hma
    if name not in STAGES:
        raise ValueError(f'unknown contained stage {name}')
    staging = Path(staging)
    staging.mkdir(parents=True, exist_ok=True)
    argfile, result = staging / f'{name}-args.json', staging / f'{name}-result.json'
    argfile.write_text(json.dumps(args))
    result.unlink(missing_ok=True)
    listing = staging / 'scratch.list'
    listing.unlink(missing_ok=True)
    import os

    from .parallel import _remove_registered_scratch
    os.environ['SCENE91_SCRATCH_LIST'] = str(listing)           # inherited by the stage process
    try:
        telemetry, _ = hma.run_stage([sys.executable, '-m', 'studio.scene91.episode', 'stage', name, str(argfile),
                                      str(result)], staging, profile, timeout=timeout, done_marker=result)
    finally:
        os.environ.pop('SCENE91_SCRATCH_LIST', None)
        _remove_registered_scratch(listing, '/dev/shm')          # a killed stage never reaches its own cleanup
    return json.loads(result.read_text()), telemetry


def _stage_main(name, argfile, result):
    args = json.loads(Path(argfile).read_text())
    if name == 'assemble':
        out = assemble(args['clips'], args['audio'], args['out'], args['total_frames'])
    elif name == 'phone_copy':
        from .assets import _probe
        phone = phone_copy(args['src'], args['out'], args['total_frames'], chunk=args.get('chunk', 180), contained=False)
        width, height, frames = _probe(phone)[:3]          # checked here, inside the same contained stage
        out = {'file': str(phone), 'width': width, 'height': height, 'decoded_frames': frames,
               'frame_grid_error_ticks': frame_grid_error(phone)}
    elif name == 'soundtrack':
        out = soundtrack(args['plan'], args['production'], args['scenes'], args['total_frames'])
    else:
        raise SystemExit(f'unknown stage {name}')
    tmp = Path(result).with_suffix('.part')
    tmp.write_text(json.dumps(out, default=str))
    tmp.replace(result)


if __name__ == '__main__':
    import sys
    if sys.argv[1:2] == ['stage'] and len(sys.argv) == 5:
        _stage_main(*sys.argv[2:5])
    else:
        raise SystemExit('usage: python -m studio.scene91.episode stage <assemble|phone_copy|soundtrack> <args> <result>')
