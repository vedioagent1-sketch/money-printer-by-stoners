"""Pro render: passes the pro edit policy explicitly to make_video.run():
  make_video.storyboard_v3  -> board.build      (per-sentence pictures, hook-first opening, pacing)
  comic_video.still_frames  -> face-aware camera (camera.py + faces.py)
  comic_video.build_audio   -> audio.build_audio (mood music, made-here SFX, ducking)
Everything after the storyboard (render, captions, QC, loudness, upload.json, thumbnail) is the old code, unchanged.

venv python -m studio.pro.render <video_dir>
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageEnhance

from .. import camera, legacy
from ..state import read_json, write_json
from . import audio, board


def camera_still_frames(cv):
    def still_frames(img, n, W, H, beat):
        if beat.get('graphic'):
            from . import graphics
            yield from graphics.frames(beat['graphic'], n, W, H, cv.LOOK['accent'])
            return
        if Path(str(beat.get('image') or '')).name.startswith('compare_'):
            # "Copied?" episode: both scenes must stay fully visible -> a slow push-in on the whole picture, no 3D/face zoom
            art = img.convert('RGB').resize((W, H), Image.LANCZOS)
            for i in range(n):
                z = 1 - 0.05 * i / max(1, n - 1)
                cw, ch = W * z, H * z
                box = ((W - cw) / 2, (H - ch) / 2, (W + cw) / 2, (H + ch) / 2)
                yield art.crop(tuple(int(v) for v in box)).resize((W, H), Image.BILINEAR)
            return
        q = max(W / img.width, H / img.height) * 1.12
        art = img.resize((int(img.width * q), int(img.height * q)), Image.LANCZOS)
        art = ImageEnhance.Color(ImageEnhance.Contrast(art).enhance(1.1)).enhance(cv.LOOK['sat'])
        if cv.LOOK.get('tint'):
            from PIL import ImageChops
            r, g, b, a = cv.LOOK['tint']
            wash = ImageChops.multiply(art.convert('RGB'), Image.new('RGB', art.size, tuple(min(255, int(c * 1.8)) for c in (r, g, b))))
            art = Image.blend(art.convert('RGB'), wash, a * 2)
        art = art.convert('RGB')
        aim = camera.subject(img)
        total_n = n + (n // 4 if beat.get('moving') else 0)
        # calm shots (all but the opening, owner 22 Nov): a barely visible 6 % push and 4 % drift instead of 22 % / 28 %
        motion = {'z1': 1.06, 'drift': .04} if beat.get('calm') else {}
        boxes = camera.boxes(art.width, art.height, W, H, total_n, aim,
                             side=None if aim.get('box') else beat.get('dir', 1), **motion)
        skip = n // 4 if beat.get('moving') else 0
        boxes = boxes[skip:]                        # start a quarter into the move: already moving at frame 0
        warp = None
        has_face = False
        if beat.get('parallax'):
            try:   # owner review 20 Nov: the depth warp bent Gandalf's face in motion -> never on pictures with a face
                from . import faces as fz
                has_face = bool(fz.faces(img)[0])
            except Exception:
                has_face = True                     # unsure = no 3D (a bent face is worse than a flat move)
        if beat.get('parallax') and not has_face:   # 3D-style: near and far drift apart (only pictures with real depth)
            try:
                from . import parallax
                d = parallax.depth(img)
                if parallax.contrast(d) > .35:
                    warp = parallax.Warper(art, d)
            except Exception as e:
                print('parallax skipped:', e, file=sys.stderr)
        for i in range(n):
            src = Image.fromarray(warp.frame((i + skip) / max(1, total_n - 1), dx=beat.get('dir', 1))) if warp else art
            f = src.crop(tuple(int(v) for v in boxes[min(i, len(boxes) - 1)])).resize((W, H), Image.BILINEAR)
            if beat.get('label'):
                f = cv.lower_third(f, beat['label'], i / cv.FPS, W, H)
            yield f
    return still_frames


def tag_illustrative(sb, job):
    """Factual videos: a shot of generic stock (or any non-archive) footage carries an on-screen "illustrative" label,
    so it is never taken for authentic evidence (owner, 26 Nov)."""
    from sections.pictures import provenance as pv
    if pv.classify(job) != pv.FACTUAL:
        return sb
    tag = pv.TAGS.get(str(job.get('lang') or 'en'), pv.TAGS['en'])
    for b in sb.get('beats', []):
        files = [b.get(k) for k in ('image', 'clip') if isinstance(b.get(k), str) and not (k == 'image' and b.get('graphic'))]
        if any(pv.record_for(f)['role'] in (pv.ILLUSTRATIVE, pv.DISCOVERY) for f in files):
            b['tag'] = tag
    return sb


def record_provenance(folder, job, plan):
    """provenance.json for exactly this export (source, creator, licence, verification of every used asset) and the
    attributions the licences require, added to the description. The release check holds the video without it."""
    from sections.pictures import provenance as pv
    prov = pv.build(folder, job, plan, pv.sha256(folder / 'video.mp4'))
    write_json(folder / pv.FILE, prov)
    lines = list(dict.fromkeys(a['attribution'] for a in prov['assets'] if a.get('attribution')))
    up_f = folder / 'upload.json'
    up = read_json(up_f) or {}
    if lines and up:
        head = 'Picture credits:' if job.get('lang', 'en') == 'en' else 'Bildnachweise:'
        block = '\n\n' + head + '\n' + '\n'.join(f'- {x}' for x in lines)
        desc = str(up.get('description') or '').split('\n\n' + head)[0]
        up['description'] = (desc + block)[:4900]
        write_json(up_f, up)
    return prov


def main(folder):
    folder = Path(folder)
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    import make_video as mv
    job = read_json(folder / 'pro_job.json')
    plan = read_json(folder / 'plan.json')
    vis = read_json(folder / 'visuals.json')
    platform = 'tiktok' if job.get('lang', 'en') != 'en' else 'youtube'
    music, credit = audio.pick_music(plan['mood'], platform)
    job.update(id=folder.name, out_dir=str(folder.parent), narration=str(folder / 'narration.wav'))
    jp = folder / 'job.render.json'
    write_json(jp, job)

    from . import captions_pro, graphics

    def card_frames(n, W, H, beat):
        if beat.get('graphic'):
            return graphics.frames(beat['graphic'], n, W, H, cv.LOOK['accent'])
        return cv.card_frames(n, W, H, beat)

    renderer = cv.Renderer(
        storyboard=lambda j, narration: tag_illustrative(board.build(j, plan, vis, narration, cv, mv, music, plan['mood']), job),
        still=camera_still_frames(cv),
        card=card_frames,
        audio=lambda sb, beats, total, tmp: audio.build_audio(sb, beats, total, tmp, cv.FF),
        caption=lambda sb, total, tmp, W, H: captions_pro.caption_file(cv, sb, total, tmp, W, H),
        transition=lambda a, b, k, W: b if k >= .5 else a,
        hook=lambda frame, text, t, W, H: cv.hook_card(frame, text, max(t, .12), W, H) if t < cv.HOOK_SECS else frame,
    )
    up = mv.run(str(jp), renderer=renderer)
    meta = read_json(folder / 'storyboard.json') or {}
    try:       # subtitles.srt, CREDITS.md, chapters (publish_kit.py); the word timings are cached in this process
        from . import publish_kit
        narr = str(folder / 'narration.wav')
        words = cv.with_script_spelling(cv.spoken_words(narr, job.get('lang', 'en')), job.get('script', ''))
        kit = publish_kit.apply(folder, job, plan, words, cv.duration(narr), credit, legacy.PROJECT / 'work' / 'sources')
        print('publish kit:', json.dumps(kit), file=sys.stderr)
    except Exception as e:     # the extras never cost a finished video; the packaging check reports what is missing
        print('publish kit failed:', type(e).__name__, e, file=sys.stderr)
    try:
        prov = record_provenance(folder, job, plan)
        print('provenance:', len(prov['assets']), 'assets,', len(prov['problems']), 'problems', file=sys.stderr)
    except Exception as e:     # no record = the release check holds the video; the render itself is kept
        print('provenance failed:', type(e).__name__, e, file=sys.stderr)
    write_json(folder / 'pro_render.json', {'music': credit, 'mood': plan['mood'], 'pacing': meta.get('pacing'),
                                            'opening': meta.get('opening'), 'hook': plan['hook_text'], 'shots': len(meta.get('beats', []))})
    print(json.dumps({'ready': up.get('ready'), 'music': credit}))


if __name__ == '__main__':
    main(sys.argv[1])
