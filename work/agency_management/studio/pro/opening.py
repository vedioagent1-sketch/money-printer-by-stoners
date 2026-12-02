"""Opening check (owner rule, 20 Nov): before rendering, the FIRST picture must show the exact thing the FIRST spoken
sentence talks about (the clue / scene / object / contradiction), recognisable on a phone with the sound off.

One cheap Claude Haiku vision call looks at the candidate stills for sentence 1 (numbered tiles) and answers:
"Can I point to the exact thing the first line is talking about?" -> the tile that shows it, or 0 (none).
The chosen still becomes frame 0. If none qualifies, the opening is flagged (opening.json + report) so the owner sees it;
the review step asks the same question on the finished video.
Works for English Shorts/long videos and for German TikTok copies (Haiku reads German)."""
import io
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import ai

TILE_W, TILE_H, COLS, MAX = 300, 420, 4, 8

PROMPT = """You check the OPENING of a vertical video about films/TV/comics.
The first spoken line (heard in the first 2-3 seconds) is:
  "LINE"
Read the image at: SHEET  (numbered candidate pictures for the first frame).
Question: on which tile can you POINT to the exact thing this line is talking about (the named clue, scene, object,
person or contradiction), clearly enough to recognise on a phone with the sound off? A loosely related picture from the
same film does NOT count (e.g. the line is about the hammer in the crater -> the hammer/crater must be visible).
Reply with ONLY JSON: {"pick": <tile number, or 0 if none qualifies>, "thing": "<the exact thing the line names>",
"note": "<one short sentence: what the chosen tile shows, or why none fits>"}"""


def candidates(vbeats, limit=MAX, extra=()):
    """Film/comic stills that may open the video: sentence 1's own pictures first, then sentence 2's."""
    out = []
    suggested = list(extra)
    for b in vbeats[:2]:
        suggested.extend([b.get('still'), b.get('still2')] + [x.get('file') for x in (b.get('stills') or [])])
    from .faces import face_quality
    for f in dict.fromkeys(suggested):
        if f and f.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')) and Path(f).is_file() and not face_quality(f)['soft']:
            out.append(f)
            if len(out) == limit:
                break
    return out


def sheet(files, out):
    rows = (len(files) + COLS - 1) // COLS
    img = Image.new('RGB', (COLS * TILE_W, rows * TILE_H), (10, 10, 12))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype('arialbd.ttf', 34)
    except OSError:
        font = ImageFont.load_default()
    for k, f in enumerate(files):
        try:
            im = Image.open(f).convert('RGB')
        except OSError:
            continue
        im.thumbnail((TILE_W, TILE_H))
        x, y = (k % COLS) * TILE_W, (k // COLS) * TILE_H
        img.paste(im, (x + (TILE_W - im.width) // 2, y + (TILE_H - im.height) // 2))
        d.rectangle([x, y, x + 52, y + 44], fill=(0, 0, 0))
        d.text((x + 8, y + 4), str(k + 1), fill=(255, 220, 0), font=font)
    img.save(out, quality=88)
    return out


def check(folder, first_line, *, extra=()):
    """Pick the opening still for folder/visuals.json (rewrites beats[0]['still']); writes opening.json. Returns result."""
    folder = Path(folder)
    vf = folder / 'visuals.json'
    vis = json.loads(vf.read_text(encoding='utf-8'))
    files = candidates(vis['beats'], extra=extra) if extra else candidates(vis['beats'])
    res = {'line': first_line, 'candidates': len(files), 'pick': 0, 'ok': False}
    if files:
        (folder / 'reports').mkdir(exist_ok=True)
        sh = sheet(files, folder / 'reports' / 'opening_candidates.jpg')
        ans = ai.ask(PROMPT.replace('LINE', first_line.replace('"', "'")).replace('SHEET', str(sh)),
                     model=ai.HAIKU, effort='low', tools=('Read',))
        pick = int(ans.get('pick') or 0) if str(ans.get('pick', '0')).isdigit() else 0
        res.update(thing=ans.get('thing', ''), note=ans.get('note', ''))
        if 1 <= pick <= len(files):
            chosen = files[pick - 1]
            b0 = vis['beats'][0]
            if b0.get('still') != chosen:
                if b0.get('still') and b0.get('still') != chosen:
                    b0['still2'] = b0.get('still')            # the old opener stays in the shot rotation
                b0['still'] = chosen
            b0['nomatch'] = False
            vf.write_text(json.dumps(vis, indent=1, ensure_ascii=False), encoding='utf-8')
            res.update(pick=pick, ok=True, file=chosen)
    (folder / 'opening.json').write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding='utf-8')
    return res
