"""Versioned first-chapter screening before bulk comic artwork or production renders."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

from sections.engine.context import Hold
from studio.state import now_iso, read_json, write_json

VERSION = 1
MIN_S = 20
MAX_S = 30
TARGET_S = 25
MAX_HOLD_S = 5.25
MIN_ACTION_S = 1.5
REPORT = 'reports/comic_pilot.json'
VIDEO = 'reports/comic-pilot.mp4'
WORK = 'reports/comic-pilot-work'
_KEY = re.compile(r'[A-Za-z0-9_-]{1,32}\Z')


def _hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def enabled(script):
    return script.get('comic_pilot_version') == VERSION


def _failure(folder, message, **evidence):
    write_json(folder / REPORT, {'version': VERSION, 'status': 'hold', 'at': now_iso(),
                                 'reason': message, **evidence})
    raise Hold('Opening pilot: ' + message)


def _paths(chapter_id):
    base = f'{WORK}/narration/{chapter_id}'
    return (f'{base}/narration.wav', f'{base}/words.json', f'{base}/chapter.json')


def _inputs(folder, relative_paths):
    return {name: _hash(folder / name) for name in sorted(set(relative_paths))}


def _bound(p, parent):
    return p.is_file() and p.resolve().is_relative_to(parent.resolve())


def valid_pass(folder, script):
    """Match a pass to the current script, artwork, clips, narration and screening export."""
    if not enabled(script):
        return True
    rec = read_json(folder / REPORT) or {}
    if rec.get('status') != 'pass' or rec.get('version') != VERSION:
        return False
    inputs = rec.get('inputs')
    try:
        chapter = script['chapters'][0]
        cid = chapter['id']
        if not _KEY.fullmatch(cid):
            return False
        duration = float(rec['duration_s'])
        if not math.isfinite(duration) or not MIN_S - .1 <= duration <= MAX_S + .1:
            return False
        keys = {key for key, _start, _stop in rec['timeline']}
        approved = set(rec['approved_action_keys'])
        if (not 2 <= len(approved) <= 3 or len(keys) < 5 or not approved <= keys
                or not keys <= set(chapter['art'])
                or not all(isinstance(k, str) and _KEY.fullmatch(k) and k != 'sheet' for k in keys)
                or not all(rec['motion'][key].get('accepted') is True for key in approved)):
            return False
        required = {'script.json', 'art_plan.json', VIDEO, *_paths(cid),
                    *(f'art/inbox/{k}.png' for k in keys),
                    *(f'animation-test/mp4/{k}.mp4' for k in approved)}
        if not isinstance(inputs, dict) or set(inputs) != required:
            return False
        return (all(not Path(name).is_absolute() and '..' not in Path(name).parts
                    and _bound(folder / name, folder) for name in inputs) and
                _inputs(folder, inputs) == inputs)
    except (IndexError, KeyError, OSError, TypeError, ValueError):
        return False


def voice_matches(folder, script):
    if not enabled(script):
        return True
    if not valid_pass(folder, script):
        return False
    try:
        chapter = script['chapters'][0]['id']
        if not _KEY.fullmatch(chapter):
            return False
        ref = (read_json(folder / REPORT) or {})['inputs']
        return all(_bound(folder / rel.removeprefix(WORK + '/'), folder) and
                   _hash(folder / rel.removeprefix(WORK + '/')) == ref[rel] for rel in _paths(chapter))
    except (KeyError, OSError, TypeError, ValueError):
        return False


def copy_voice(folder, script):
    """Reuse the exact first-chapter narration and word cues approved by the pilot."""
    if not enabled(script):
        return ()
    if not valid_pass(folder, script):
        raise Hold('Opening pilot proof is missing or stale; rerun art before narration')
    chapter = script['chapters'][0]['id']
    if not _KEY.fullmatch(chapter):
        raise Hold('Invalid opening pilot chapter id')
    for rel in _paths(chapter):
        src = folder / rel
        dst = folder / rel.removeprefix(WORK + '/')
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name('.pilot-' + dst.name)
        shutil.copy2(src, tmp)
        tmp.replace(dst)
    if not voice_matches(folder, script):
        raise Hold('Opening narration does not match the screening proof; rerun art and voice')
    return (chapter,)


def _voice(folder, script, chapter):
    import longform
    work = folder / WORK
    work.mkdir(parents=True, exist_ok=True)
    voice_script = {'title': script.get('title', ''), 'spoken': script.get('spoken', {}), 'chapters': [chapter]}
    voice_file = work / 'script.json'
    paths = _paths(chapter['id'])
    if read_json(voice_file) != voice_script or not all(_bound(folder / p, folder) for p in paths):
        for p in paths:
            (folder / p).unlink(missing_ok=True)
        write_json(voice_file, voice_script)
        longform.narrate(work)
    return read_json(folder / paths[1]), (read_json(folder / paths[2]) or {}).get('duration'), paths


def _select_end(chapter, words, duration):
    boundaries = [float(w['end']) for w in words
                  if str(w['word']).rstrip('\"\'’”)]').endswith(('.', '!', '?'))
                  and MIN_S <= float(w['end']) <= MAX_S
                  and (not chapter.get('measured_cues') or w.get('measured') is True)]
    if not boundaries:
        raise ValueError('no complete narrated sentence ends between 20 and 30 seconds; shorten the opening beats')
    end = min(boundaries, key=lambda t: abs(TARGET_S - t))
    if not math.isfinite(duration) or duration + .1 < end:
        raise ValueError('opening narration ends before its measured word cue')
    return round(end, 3)


def _timeline(chapter, words, duration, scenes):
    import longform
    end = _select_end(chapter, words, duration)
    if (len(words) != len(chapter['text'].split()) or
            any(not math.isfinite(float(w['start'])) or not 0 <= float(w['start']) <= duration + .1
                for w in words) or
            any(float(b['start']) < float(a['start']) for a, b in zip(words, words[1:]))):
        raise ValueError('opening word timings are incomplete, outside the narration, or out of order')
    keys = chapter['art']
    if any(not isinstance(k, str) or not _KEY.fullmatch(k) or k == 'sheet' for k in keys):
        raise ValueError('opening picture key is invalid')
    if len(keys) != len(set(keys)):
        raise ValueError('opening picture keys must be distinct')
    if chapter.get('measured_cues'):
        indices = longform.cue_indices(chapter)
        if next(iter(indices.values())) != 0:
            raise ValueError('the first cue must start at the first word')
        for key, index in indices.items():
            # The first shot starts at frame zero regardless of speech alignment.
            if index == 0:
                continue
            if float(words[index]['start']) >= end and chapter.get('min_opening_shots'):
                continue
            if words[index].get('measured') is not True or float(words[index]['start']) >= end:
                raise ValueError(f'{key}: cue is unmeasured or outside the opening')
    starts = longform._cue_starts(chapter, keys, words, duration)
    chosen = [(key, starts[i], min(end, starts[i + 1] if i + 1 < len(starts) else end))
              for i, key in enumerate(keys) if starts[i] < end]
    minimum = chapter.get('min_opening_shots', 5)
    if len(chosen) < minimum:
        raise ValueError(f'use at least {minimum} distinct picture beats in the first 20–30 seconds')
    max_shot = min(MAX_HOLD_S, chapter.get('max_shot_seconds', MAX_HOLD_S))
    for key, start, stop in chosen:
        if stop - start > max_shot:
            raise ValueError(f'shot {key} would hold the same setup for {stop-start:.1f}s; add an exact cue and new staging')
        if key not in scenes:
            raise ValueError(f'opening picture {key} is missing from the art plan')
    action = chapter.get('action')
    if not isinstance(action, dict):
        raise ValueError('opening chapter has no planned character action')
    candidates = []
    for key, start, stop in chosen:
        line = action.get(key)
        if isinstance(line, str) and len(line.strip()) >= 18 and (scenes[key].get('characters') or []) and stop - start >= MIN_ACTION_S:
            candidates.append((key, start, stop, line.strip()[:500]))
    early = [c for c in candidates if c[1] <= min(5., end * .22)]
    late = [c for c in candidates if c[1] >= end * .64]
    if not early or not late:
        raise ValueError('plan sustained character action in the opening and final third, not just camera pushes or stills')
    middle = [c for c in candidates if end * .27 <= c[1] < end * .64]
    ordered = [early[0], late[-1], *middle[:1]]
    return end, chosen, ordered


def _repair_opening_cut(chapter, words, duration, scenes):
    """Try nearby measured cues while keeping the narration and shot sequence."""
    import longform

    if not chapter.get('measured_cues'):
        return None
    indices = longform.cue_indices(chapter)
    if len(words) != len(chapter['text'].split()):
        return None
    end = _select_end(chapter, words, duration)
    tokens = chapter['text'].split()
    positions = list(indices.values())
    options = []
    for slot, (key, index) in enumerate(indices.items()):
        original = float(words[index]['start'])
        if slot == 0 or original >= end:
            continue
        after = positions[slot + 1] if slot + 1 < len(positions) else len(words)
        for candidate in range(positions[slot - 1] + 1, after):
            start = float(words[candidate]['start'])
            if candidate != index and words[candidate].get('measured') is True and start < end:
                distance = abs(start - original)
                if distance <= .75:
                    options.append((distance, key, candidate))
    for _, key, candidate in sorted(options)[:64]:
        for length in range(2, min(12, len(tokens) - candidate) + 1):
            phrase = ' '.join(tokens[candidate:candidate + length])
            revised = {**chapter, 'cues': {**chapter['cues'], key: phrase}}
            try:
                result = _timeline(revised, words, duration, scenes)
            except ValueError:
                continue
            return revised, result, key
    return None


def probe_motion(path, seconds):
    """Screen for sustained localized motion beyond full-frame changes or locked-frame camera translation."""
    import cv2
    import numpy as np
    n = 160 * 108
    try:
        raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '1',
                              '-filter_threads', '1', '-i', str(path), '-an',
                              '-t', f'{min(3.0, seconds):.3f}', '-vf', 'fps=8,scale=160:108,format=gray',
                              '-threads', '1', '-f', 'rawvideo', '-'],
                             capture_output=True, check=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return {'accepted': False, 'reason': 'clip cannot be decoded', 'motion_samples': 0}
    data = np.frombuffer(raw[:len(raw) // n*n], dtype=np.uint8).reshape(-1, 108, 160)
    samples, static_bg = 0, 0
    if len(data) < 11:
        return {'accepted': False, 'reason': 'clip is too short', 'motion_samples': 0}
    # Track interior and edge texture, removing the common camera transform. A ripple or redraw can
    # still pass this technical proxy; editorial quality and character identity need the review gate.
    for i in range(0, len(data) - 4, 3):
        first, last = data[i], data[i+4]
        p0 = cv2.goodFeaturesToTrack(first, maxCorners=280, qualityLevel=.009, minDistance=3)
        if p0 is None or len(p0) < 8:
            continue
        p1, status, _ = cv2.calcOpticalFlowPyrLK(first, last, p0, None,
                                               winSize=(19,19), maxLevel=2)
        if p1 is None or status is None:
            continue
        good = status.ravel() == 1
        x, y = p0[good, 0, :], p1[good, 0, :]
        if len(x) < 8:
            continue
        outer = (x[:,0] < 31) | (x[:,0] > 128) | (x[:,1] < 16) | (x[:,1] > 91)
        if int(outer.sum()) < 6:
            continue
        model, inliers = cv2.estimateAffinePartial2D(x[outer], y[outer], method=cv2.RANSAC,
                                                     ransacReprojThreshold=1.6)
        if model is None or inliers is None or int(inliers.sum()) < 5:
            continue
        common = x @ model[:,:2].T + model[:,2]
        err = np.linalg.norm(y - common, axis=1)
        moving = (~outer) & (err > 1.25) & (err < 32)
        if int(moving.sum()) >= 3 and int(moving.sum()) >= float((~outer).sum()) * .025:
            samples += 1
        if float(np.median(np.linalg.norm(y[outer] - x[outer], axis=1))) <= 1.2:
            static_bg += 1
    accepted = samples >= 2 and static_bg >= 2
    return {'accepted': accepted, 'motion_samples': samples, 'locked_camera_samples': static_bg,
            'reason': '' if accepted else 'insufficient sustained in-scene motion on a stable frame'}


def _render(folder, shots, words, voice_path, end, *, titles=()):
    import ffrender
    report = folder / VIDEO
    temp = report.with_name('.comic-pilot-render.mp4')
    temp.unlink(missing_ok=True)
    old = ffrender.SIZES['long']
    try:
        ffrender.SIZES['long'] = (960, 540)
        ffrender.render({'layout': 'long', 'out': str(temp), 'narration': str(folder / voice_path),
                         'shots': shots, 'words': [w for w in words if w['start'] < end],
                         'titles': titles, 'callouts': [], 'captions': False})
        p = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                            'stream=codec_type,duration:format=duration', '-of', 'json', str(temp)],
                           capture_output=True, text=True, timeout=20, check=True)
        meta = json.loads(p.stdout)
        kinds = {s['codec_type'] for s in meta['streams']}
        dur = float(meta['format']['duration'])
        if not {'audio', 'video'} <= kinds or abs(dur - end) > .45:
            raise ValueError(f'opening proof has invalid audio/video or duration {dur:.2f}s for {end:.2f}s')
        temp.replace(report)
        return dur
    finally:
        ffrender.SIZES['long'] = old
        temp.unlink(missing_ok=True)


def screen(folder, script, scenes, *, clip_budget, draw, generate, progress, draw_many=None):
    """Draw only the opening, qualify it, then return to ordinary bulk artwork on success."""
    if not enabled(script) or valid_pass(folder, script):
        return
    if clip_budget < 2:
        _failure(folder, 'at least two Codex animation clips must be authorized before bulk art starts')
    try:
        chapter = script['chapters'][0]
        cid = chapter['id']
        if not isinstance(cid, str) or not _KEY.fullmatch(cid):
            raise ValueError('invalid opening chapter id')
        progress('Screening the first chapter narration before bulk picture generation')
        words, duration, voice_paths = _voice(folder, script, chapter)
        duration = float(duration)
        try:
            end, timeline, candidates = _timeline(chapter, words, duration, scenes)
        except ValueError as original:
            try:
                repair = _repair_opening_cut(chapter, words, duration, scenes)
            except ValueError:
                raise original from None
            if repair is None:
                raise
            revised, (end, timeline, candidates), key = repair
            updated = {**script, 'chapters': [revised, *script['chapters'][1:]]}
            write_json(folder / 'script.json', updated)
            script.update(updated)
            chapter = revised
            progress(f'Repaired opening cut {key} using measured narration timing')
    except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError) as exc:
        _failure(folder, f'cannot qualify the opening timing: {str(exc)[:370]}')

    progress(f'Drawing {len(timeline)} opening pictures for a {end:.1f}s screening; bulk art is on hold')
    keys = [key for key, *_ in timeline]
    if draw_many is not None:
        draw_many(keys)
    missing = []
    for key in keys:
        if (draw_many is None and not draw(key)) or not _bound(folder / f'art/inbox/{key}.png', folder):
            missing.append(key)
            if draw_many is None:   # one at a time: stop at the first failure, as before
                break
    if missing:
        why = (read_json(folder / 'art_receipts.json') or {}).get('pictures') or {}
        reasons = '; '.join(f"{key}: {str((why.get(key) or {}).get('why') or 'no reason recorded')[:120]}"
                            for key in missing)
        _failure(folder, f"opening artwork {', '.join(missing)} is missing ({reasons}); "
                 'fix the picture or its cue before bulk art', keys=keys, missing=missing)
    art_paths = [f'art/inbox/{k}.png' for k in keys]
    if len(set(_inputs(folder, art_paths).values())) != len(art_paths):
        _failure(folder, 'duplicate opening pictures; distinct cues must have distinct scene images', keys=keys)

    motion = {}
    accepted = set()
    candidate_slots = candidates[:min(3, clip_budget)]
    for key, start, stop, action in candidate_slots:
        progress(f'Testing real character action at {start:.1f}s ({key})')
        route, reason = generate(key, action)
        result = (probe_motion(route, stop - start) if route is not None and _bound(route, folder)
                  else {'accepted': False, 'reason': reason or 'clip is missing from the job folder'})
        if route is not None and reason:   # the generator's local 2.5D stand-in when Codex made no clip (owner rule)
            result = {**result, 'accepted': True, 'local': True, 'reason': reason}
        motion[key] = {**result, 'cue_s': start}
        if result['accepted']:
            accepted.add(key)
    necessary = {candidates[0][0], candidates[1][0]}
    if not necessary <= accepted:
        failed = ', '.join(f'{k}: {v.get("reason", "")}' for k, v in motion.items() if not v['accepted'])
        _failure(folder, f'the opening and final-third actions both need usable in-scene motion ({failed}); bulk art was not started',
                 motion=motion, duration_s=end)
    clip_paths = [f'animation-test/mp4/{k}.mp4' for k in sorted(accepted)]
    if len(set(_inputs(folder, clip_paths).values())) != len(clip_paths):
        _failure(folder, 'the same clip was reused for separate actions; supply distinct action clips', motion=motion)

    shots = []
    for key, start, stop in timeline:
        path = f'animation-test/mp4/{key}.mp4' if key in accepted else f'art/inbox/{key}.png'
        shot = {'start': start, 'end': stop, 'src': str(folder / path), 'safe_frame': True}
        if key in accepted:
            shot['hold_action'] = min(stop - start, 3.)
        shots.append(shot)
    paths = ['script.json', 'art_plan.json', *voice_paths, *art_paths, *clip_paths]
    try:
        before = _inputs(folder, paths)
        progress(f'Rendering {end:.1f}s diagnostic screening at 540p; not a publishable export')
        year_cards = {**(chapter.get('long_labels') or {}), **(chapter.get('year_cards') or {})}
        limits = {'titles': [{'text': year_cards[key], 'start': start, 'end': min(stop, start + 2.6), 'pos': 'top', 'kind': 'label'}
                             for key, start, stop in timeline if key in year_cards]} if year_cards else {}
        actual = _render(folder, shots, words, voice_paths[0], end, **limits)
        if _inputs(folder, paths) != before:
            raise ValueError('screening inputs changed during rendering')
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        _failure(folder, f'screening render failed: {str(exc)[:370]}', motion=motion, duration_s=end)
    write_json(folder / REPORT, {'version': VERSION, 'status': 'pass', 'at': now_iso(),
                                'duration_s': round(actual,3), 'timeline': timeline, 'motion': motion,
                                'approved_action_keys': sorted(accepted), 'inputs': {**before, VIDEO: _hash(folder / VIDEO)},
                                'quality_scope': 'technical motion, timing and framing only; full editorial review remains required'})
