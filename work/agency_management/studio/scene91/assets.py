"""Phase 9.2 asset store for cinematic-v1: ingest outside the render loop, digests and rights records.

<workspace>/assets/<id>/asset.json + one media/font file. Ingest downloads a source once into <workspace>/sources
(SHA-256 recorded), cuts and normalises it with FFmpeg under the same containment, restricted budget and thermal
admission as rendering, and records exactly where it came from and why it may be used. Render and cache adoption call
`rights_problem` again (run.py), so a revoked or changed asset blocks the scene - nothing is silently substituted."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

ALLOWED_BASES = {
    'us-government-work': 'Created by US federal employees in the course of their duties (17 U.S.C. 105)',
    'nasa-media-policy': ('NASA/JPL media released for public use (NASA Media Usage Guidelines; JPL Image Use Policy): '
                          'no endorsement implied, no NASA insignia used as a logo, third-party content excluded'),
    'cc-by-3.0-excerpt': 'CC BY 3.0 Unported, documented exact-file silent editorial excerpt',
    'original': 'Made here, procedurally or by hand, for this production',
    'font-licence': 'Font under a licence that permits rendering it into video (OFL 1.1, AGPL with font exception)',
}
UA = 'video-factory-asset-ingest/1.0'


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def rights_problem(rec):
    r = rec.get('rights') or {}
    if r.get('status') != 'cleared':
        return f'{rec.get("id")}: rights status is {r.get("status")!r}, not cleared'
    if r.get('basis') not in ALLOWED_BASES:
        return f'{rec.get("id")}: rights basis {r.get("basis")!r} is not an allowed basis'
    if not r.get('credit') or not r.get('evidence'):
        return f'{rec.get("id")}: credit and evidence are required'
    if r['basis'] == 'cc-by-3.0-excerpt':
        source = rec.get('source') or {}
        trim = rec.get('trim') or {}
        span = r.get('permitted_source_seconds')
        start, count = trim.get('start_s'), trim.get('frames')
        if (rec.get('kind') != 'video' or r.get('license_url') != 'https://creativecommons.org/licenses/by/3.0/'
                or r.get('scope') != 'isolated-editorial-review' or r.get('source_audio') != 'excluded'
                or not all(isinstance(r.get(k), str) and r[k].strip() for k in
                           ('rights_holder', 'restrictions', 'permitted_edits', 'credit_treatment'))
                or not isinstance(source.get('url'), str) or not source['url'].startswith('https://')
                or not re.fullmatch(r'[a-f0-9]{64}', str(source.get('sha256') or ''))
                or r.get('source_sha256') != source.get('sha256')):
            return f'{rec.get("id")}: incomplete excerpt licence scope or source identity'
        if (not isinstance(span, list) or len(span) != 2 or not all(type(v) in (int, float) for v in span)
                or type(start) not in (int,float) or type(count) is not int or count <= 0
                or not 0 <= span[0] <= start < start + count/30 <= span[1] < float('inf')):
            return f'{rec.get("id")}: trim exceeds permitted source range'
    return None


def verify(store, refs, memo=None):
    """Records for the references, each with a matching file digest and cleared rights; raise otherwise.
    memo (a dict owned by one batch): a file whose bytes were already hashed in this batch, and whose path, inode, size
    and modification time are unchanged, is not hashed again. Rights and recorded digests are checked every time."""
    from .cinematic import load_assets
    recs = load_assets(store, refs)
    for ref in refs:
        rec = recs[ref['id']]
        problem = rights_problem(rec)
        if problem:
            raise PermissionError(problem)
        if rec['sha256'] != ref['sha256']:
            raise PermissionError(f'{ref["id"]}: asset bytes do not match the recorded digest')
        stat = os.stat(rec['path'])
        sig = (str(rec['path']), stat.st_ino, stat.st_size, stat.st_mtime_ns, rec['sha256'])
        if memo is not None and memo.get(sig):
            continue
        if sha256(rec['path']) != rec['sha256']:
            raise PermissionError(f'{ref["id"]}: asset bytes do not match the recorded digest')
        if memo is not None:
            memo[sig] = True
    return recs


def fetch(url, sources, name):
    """Download once into <workspace>/sources (kept for re-verification); returns (path, sha256, bytes)."""
    sources = Path(sources)
    sources.mkdir(parents=True, exist_ok=True)
    dest = sources / name
    if not dest.exists():
        tmp = dest.with_suffix(dest.suffix + '.part')
        req = urllib.request.Request(url, headers={'User-Agent': UA})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, 'wb') as out:
            shutil.copyfileobj(r, out, 1 << 20)
        tmp.rename(dest)
    return dest, sha256(dest), dest.stat().st_size


def _probe(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                          'stream=width,height,nb_read_frames', '-of', 'json', str(path)], capture_output=True,
                         text=True, check=True, timeout=120)
    s = json.loads(out.stdout)['streams'][0]
    return int(s['width']), int(s['height']), int(s.get('nb_read_frames') or 1)


def _contained(command, staging, profile=None):
    """Ingest transcodes run like renders: cooldown to the restricted admission, then a supervised scope."""
    from . import profiles
    from .supervisor import Policy, cooldown, supervise
    p = profile or profiles.RESTRICTED
    cooldown(below=p.cooldown_below, hold=p.cooldown_hold, timeout=p.cooldown_timeout)
    return supervise(command, staging, budget=p.budget, policy=Policy(**p.policy))


def _write(store, asset_id, kind, file_path, meta, rights, source):
    folder = Path(store) / asset_id
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    dest = folder / Path(file_path).name
    shutil.move(str(file_path), dest)
    rec = {'id': asset_id, 'kind': kind, 'file': dest.name, 'sha256': sha256(dest), **meta, 'source': source,
           'rights': rights, 'ingested_at': time.strftime('%Y-%m-%dT%H:%M:%S%z')}
    problem = rights_problem(rec)
    if problem:
        shutil.rmtree(folder)
        raise PermissionError(problem)
    (folder / 'asset.json').write_text(json.dumps(rec, indent=1))
    return rec


def ingest_video(store, asset_id, source_file, start, frames, rights, source, crop=None, height=None):
    """Frame-accurate cut: `frames` frames at 30 fps from `start` seconds, optional crop (w:h:x:y in source pixels)
    and downscale to `height`. Audio is dropped: the soundtrack is built separately from cleared sources."""
    limits = {}
    preset, encoder_threads = 'medium', []
    if rights.get('basis') == 'cc-by-3.0-excerpt':
        from .profiles import RESTRICTED_COOL
        limits = {'profile': RESTRICTED_COOL}
        # Full-size licensed clips must finish within the existing half-core, 90-second scope.
        preset, encoder_threads = 'ultrafast', ['-threads:v', '2']
        preflight = {'id': asset_id, 'kind': 'video', 'rights': rights,
                     'source': {**source, 'sha256': sha256(source_file)},
                     'trim': {'start_s': start, 'frames': frames}}
        problem = rights_problem(preflight)
        if problem or preflight['source']['sha256'] != source.get('sha256'):
            raise PermissionError(problem or 'source fingerprint changed')
    tmp = Path(tempfile.mkdtemp(prefix='scene91-ingest-', dir='/dev/shm'))
    try:
        vf = ['fps=30']
        if crop:
            vf.insert(0, f'crop={crop}')
        if height:
            vf.append(f'scale=-2:{height}:flags=lanczos')
        out = tmp / 'clip.mp4'
        telemetry = _contained(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-ss', f'{start:.3f}',
                                '-i', str(source_file), '-vf', ','.join(vf), '-frames:v', str(frames), '-an',
                                '-c:v', 'libx264', *encoder_threads, '-preset', preset, '-crf', '14', '-pix_fmt', 'yuv420p',
                                '-g', '15', str(out)], tmp, **limits)
        w, h, n = _probe(out)
        if n != frames:
            raise RuntimeError(f'{asset_id}: expected {frames} frames, got {n}')
        rec = _write(store, asset_id, 'video', out, {'width': w, 'height': h, 'frames': n, 'fps': 30,
                                                      'trim': {'start_s': start, 'frames': frames, 'crop': crop}},
                     rights, source)
        rec['ingest_telemetry'] = {'elapsed_s': telemetry['elapsed_s'], 'start_c': telemetry['start_c']}
        return rec
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ingest_image(store, asset_id, source_file, rights, source, max_side=2400, crop=None, *, preserve_alpha=False):
    from PIL import Image
    scratch = '/dev/shm' if Path('/dev/shm').is_dir() else None
    tmp = Path(tempfile.mkdtemp(prefix='scene91-ingest-', dir=scratch))
    try:
        with Image.open(source_file) as src:
            img = src.convert('RGBA' if preserve_alpha else 'RGB')
        if crop:
            img = img.crop(tuple(crop))
        img.thumbnail((max_side, max_side), Image.LANCZOS)
        out = tmp / 'image.png'
        img.save(out, optimize=True)
        return _write(store, asset_id, 'image', out, {'width': img.width, 'height': img.height,
                                                      'trim': {'crop': crop, 'max_side': max_side},
                                                      **({'alpha': True} if preserve_alpha else {})}, rights, source)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def still_from_video(store, asset_id, video_id, frame, use, max_side=2400):
    """An evidence still cut from an already cleared video asset: the exact frame, full resolution, with the
    parent's rights carried over (`use` records why this still is needed) and provenance back to the parent's
    digest and frame index. The parent is digest-checked first; nothing is re-licensed."""
    parent = json.loads((Path(store) / video_id / 'asset.json').read_text())
    if parent.get('kind') != 'video':
        raise ValueError(f'{video_id} is not a video asset')
    verify(store, [{'id': video_id, 'sha256': parent['sha256']}])
    if not 0 <= frame < parent['frames']:
        raise ValueError(f'{video_id} has no frame {frame}')
    tmp = Path(tempfile.mkdtemp(prefix='scene91-ingest-', dir='/dev/shm'))
    try:
        out = tmp / 'frame.png'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-threads', '1', '-i',
                        str(Path(store) / video_id / parent['file']), '-vf', f'select=eq(n\\,{int(frame)})',
                        '-frames:v', '1', str(out)], check=True)
        rights = {**parent['rights'], 'use': use}
        source = {'derived_from': video_id, 'parent_sha256': parent['sha256'], 'frame': int(frame),
                  'parent_source': parent.get('source')}
        return ingest_image(store, asset_id, out, rights, source, max_side=max_side)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def register_font(store, asset_id, font_file, rights, source):
    tmp = Path(tempfile.mkdtemp(prefix='scene91-ingest-'))
    try:
        dest = tmp / Path(font_file).name
        shutil.copy2(font_file, dest)
        return _write(store, asset_id, 'font', dest, {}, rights, source)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
