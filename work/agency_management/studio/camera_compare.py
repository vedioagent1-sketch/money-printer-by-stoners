"""Before/after sheet for the camera on film stills (prototype check; reads storyboards, writes only into --out).

venv python -m studio.camera_compare <storyboard.json> [<storyboard.json> ...] --out <folder> [--per 2]
Each row: the picture with the found subject | OLD start | OLD end | NEW start | NEW end.
Also writes a side-by-side MP4 (old | new) of the moves for watching.
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from . import camera, legacy

W, H, TW = 1080, 1920, 180          # Short frame, thumbnail width in the sheet


def graded_art(cv, img):
    """The same cover-fill and colour look as comic_video.still_frames (so only the camera differs)."""
    q = max(W / img.width, H / img.height) * 1.12
    art = img.resize((int(img.width * q), int(img.height * q)), Image.LANCZOS)
    art = ImageEnhance.Color(ImageEnhance.Contrast(art).enhance(1.1)).enhance(cv.LOOK['sat'])
    if cv.LOOK.get('tint'):
        from PIL import ImageChops
        r, g, b, a = cv.LOOK['tint']
        wash = ImageChops.multiply(art.convert('RGB'), Image.new('RGB', art.size, tuple(min(255, int(c * 1.8)) for c in (r, g, b))))
        art = Image.blend(art.convert('RGB'), wash, a * 2)
    return art.convert('RGB')


def thumb(f):
    return f.resize((TW, int(TW * f.height / f.width)), Image.BILINEAR)


def main(argv):
    out = Path(argv[argv.index('--out') + 1]); out.mkdir(parents=True, exist_ok=True)
    per = int(argv[argv.index('--per') + 1]) if '--per' in argv else 2
    boards = [a for a in argv if a.endswith('storyboard.json')]
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    rows, clips = [], []
    for sbp in boards:
        sb = json.loads(Path(sbp).read_text(encoding='utf-8'))
        cv.LOOK.clear(); cv.LOOK.update(cv.LOOKS.get(sb.get('look') or 'case_file', cv.LOOKS['case_file']))
        stills = [b for b in sb['beats'] if b['mode'] == 'still'][:per]
        for b in stills:
            img = Image.open(b['image']).convert('RGB')
            old = list(cv.still_frames(img, 2, W, H, b))                     # the live editor's own camera
            aim = camera.subject(img)
            art = graded_art(cv, img)
            new = [art.crop(tuple(int(v) for v in bx)).resize((W, H), Image.BILINEAR)
                   for bx in camera.boxes(art.width, art.height, W, H, 2, aim)]
            src = thumb(img.copy())
            d = ImageDraw.Draw(src)
            if aim['box']:
                x0, y0, x1, y1 = aim['box']
                d.rectangle([x0 * src.width, y0 * src.height, x1 * src.width, y1 * src.height], outline=(255, 210, 0), width=2)
            d.ellipse([aim['x'] * src.width - 5, aim['y'] * src.height - 5, aim['x'] * src.width + 5, aim['y'] * src.height + 5], fill=(255, 40, 40))
            rows.append((Path(sbp).parent.name, aim['how'], src, [thumb(f) for f in old + new]))
            clips.append((img, b, aim, art))
    # ---- the sheet ----
    th = int(TW * H / W)
    srcw = 2 * TW
    font = ImageFont.load_default()
    head = 30
    sheet = Image.new('RGB', (srcw + 4 * (TW + 8) + 30, head + len(rows) * (th + 26)), (18, 18, 22))
    d = ImageDraw.Draw(sheet)
    for x, t in ((10, 'PICTURE (yellow = character found, red = aim)'), (srcw + 20, 'OLD start'), (srcw + 20 + TW + 8, 'OLD end'),
                 (srcw + 20 + 2 * (TW + 8), 'NEW start'), (srcw + 20 + 3 * (TW + 8), 'NEW end')):
        d.text((x, 8), t, fill=(255, 255, 255), font=font)
    for i, (vid, how, src, frames) in enumerate(rows):
        y = head + i * (th + 26)
        s = src.resize((srcw, int(srcw * src.height / src.width)))
        sheet.paste(s, (10, y))
        d.text((10, y + s.height + 4), f'{vid}  ({how})', fill=(180, 180, 180), font=font)
        for k, f in enumerate(frames):
            x = srcw + 20 + k * (TW + 8)
            sheet.paste(f, (x, y))
            if k == 2:
                d.line([(x - 5, y), (x - 5, y + th)], fill=(255, 210, 0), width=2)
    sheet.save(out / 'camera_before_after.png')
    # ---- side-by-side video (old | new), 2.5 s per picture, small size ----
    import subprocess
    fps, n = 25, 62
    tmp = out / '_frames'; tmp.mkdir(exist_ok=True)
    for f in tmp.glob('*.jpg'):
        f.unlink()
    k = 0
    for img, b, aim, art in clips:
        old = cv.still_frames(img, n, W, H, b)
        nb = camera.boxes(art.width, art.height, W, H, n, aim)
        for i, of in enumerate(old):
            nf = art.crop(tuple(int(v) for v in nb[i])).resize((W, H), Image.BILINEAR)
            pair = Image.new('RGB', (2 * 360 + 12, 640), (255, 210, 0))
            pair.paste(of.resize((360, 640)), (0, 0)); pair.paste(nf.resize((360, 640)), (372, 0))
            ImageDraw.Draw(pair).text((8, 8), 'OLD', fill=(255, 255, 255), font=font)
            ImageDraw.Draw(pair).text((380, 8), 'NEW', fill=(255, 255, 255), font=font)
            pair.save(tmp / f'{k:05d}.jpg', quality=88); k += 1
    subprocess.run([cv.FF, '-y', '-loglevel', 'error', '-framerate', str(fps), '-i', str(tmp / '%05d.jpg'), '-c:v', 'libx264',
                    '-pix_fmt', 'yuv420p', str(out / 'camera_old_vs_new.mp4')], check=True)
    for f in tmp.glob('*.jpg'):
        f.unlink()
    tmp.rmdir()
    print(out / 'camera_before_after.png')
    print(out / 'camera_old_vs_new.mp4')


if __name__ == '__main__':
    main(sys.argv[1:])
