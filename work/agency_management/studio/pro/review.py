"""Item 6 - automatic visual review after render, with auto-fix.

1. Contact sheet: one frame from the middle of every shot, numbered, tiles 300 px wide (Claude is unreliable on tiles
   under ~200 px).
2. Plain checks (free, local): repeated picture (image embeddings), near-black/flat frames.
3. One cheap Claude Haiku vision call reads the sheet + what each shot is meant to show and lists defects:
   off_topic, stranger_face (stock person standing in for a character), watermark, duplicate, text_clash, empty, low_quality.
4. Pictures behind HIGH defects are banned (banned.json); visuals are re-ranked without them and the video is
   re-rendered. At most 2 rounds; what remains is reported, never hidden.
"""
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import ai

TILE_W, TILE_H, COLS = 300, 533, 5

PROMPT = """You review the shots of a finished vertical Short for a film/TV/comic "hidden truth" channel.
Read the contact sheet image at: SHEET
Each tile is numbered (top-left). Below is what every shot is meant to show (the spoken sentence and its intended
picture). List ONLY real defects:
A clearly labelled COMMENTARY card that reproduces the spoken claim or question legibly is an editorial graphic.
Judge it for relevance and readability, and flag it if it is blank, misleading or unreadable. It cannot stand in for
the exact object, person or scene required by the opening check.
- off_topic: the picture clearly does not fit its sentence (e.g. food for a rope, a city street for a cartoon lion)
- stranger_face: a random real person (stock model) stands in for a named film/TV character or real person
- watermark: a visible stock-agency watermark or site logo across the picture
- duplicate: the same picture as another shot (say which)
- text_clash: burned-in text of the picture collides with our captions/hook
- empty: mostly black, blank or blurred, nothing to look at
- low_quality: badly pixelated or stretched
severity: high = a viewer would notice and it hurts trust; low = minor.
OPENING CHECK (most important): the first spoken line is: "FIRSTLINE"
Look at tile 1 (the first seconds). Can you point to the exact thing the first line is talking about (the named clue,
scene, object or contradiction), clearly enough to recognise on a phone with the sound off? A loosely related picture
from the same film does NOT count. Answer in "opening_ok" (true/false) and "opening_note".
Reply with ONLY JSON: {"defects": [{"shot": 3, "type": "off_topic", "severity": "high", "note": "..."}], "overall": "one short sentence",
"opening_ok": true, "opening_note": "..."}
SHOTS:
"""


def contact_sheet(video, storyboard, out, ff):
    beats = storyboard['beats']
    n = len(beats)
    rows = (n + COLS - 1) // COLS
    sheet = Image.new('RGB', (COLS * TILE_W, rows * TILE_H), (10, 10, 12))
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype('arialbd.ttf', 34)
    except OSError:
        font = ImageFont.load_default()
    import io
    for k, b in enumerate(beats):
        t = (b['start'] + b['end']) / 2
        p = subprocess.run([ff, '-v', 'error', '-ss', f'{t:.2f}', '-i', str(video), '-frames:v', '1', '-vf', f'scale={TILE_W}:{TILE_H}',
                            '-f', 'image2pipe', '-vcodec', 'png', '-'], capture_output=True)
        if not p.stdout:
            continue
        x, y = (k % COLS) * TILE_W, (k // COLS) * TILE_H
        sheet.paste(Image.open(io.BytesIO(p.stdout)).convert('RGB'), (x, y))
        d.rectangle([x, y, x + 58, y + 44], fill=(0, 0, 0))
        d.text((x + 8, y + 4), str(k + 1), fill=(255, 220, 0), font=font)
    sheet.save(out, quality=90)
    return out


def shot_list(storyboard, plan, recipe_id='film_commentary'):
    sents = [(b['text'], b.get('must_show', '')) for b in plan['beats']]
    lines = []
    for k, b in enumerate(storyboard['beats']):
        i = max(0, min(len(sents) - 1, b.get('sent', 0)))
        kind = {'still': 'film/TV still', 'clip': 'stock footage', 'card': 'evidence card'}.get(b['mode'], b['mode'])
        if recipe_id != 'film_commentary' and b['mode'] in ('still', 'clip'):
            kind = 'still picture' if b['mode'] == 'still' else 'moving picture'
        if b.get('graphic'):
            kind = f"animated {b['graphic'].get('type')} card (drawn by us)"
        lines.append(f"{k + 1}. [{kind}] {b['start']:.1f}-{b['end']:.1f}s  sentence: {sents[i][0]}  | intended: {sents[i][1]}")
    return '\n'.join(lines)


def review(folder, ff, first_line=''):
    folder = Path(folder)
    sb = json.loads((folder / 'storyboard.json').read_text(encoding='utf-8'))
    plan = json.loads((folder / 'plan.json').read_text(encoding='utf-8'))
    first_line = first_line or (plan['beats'][0]['text'] if plan.get('beats') else '')
    sheet = contact_sheet(folder / 'video.mp4', sb, folder / 'reports' / 'contact_sheet.jpg', ff)
    prompt = PROMPT.replace('SHEET', str(sheet)).replace('FIRSTLINE', first_line.replace('"', "'"))
    job_file = folder / 'pro_job.json'
    recipe_id = json.loads(job_file.read_text(encoding='utf-8')).get('recipe_id', 'film_commentary') if job_file.exists() else 'film_commentary'
    if recipe_id != 'film_commentary':
        prompt = prompt.replace('for a film/TV/comic "hidden truth" channel', f'using production recipe {recipe_id}').replace('from the same film', 'about the same topic')
    res = ai.ask(prompt + shot_list(sb, plan, recipe_id), model=ai.HAIKU, effort='low', tools=('Read',))
    defects = [x for x in res.get('defects', []) if isinstance(x, dict) and x.get('shot')]
    if res.get('opening_ok') is False and not any(int(x['shot']) == 1 and x.get('severity') == 'high' for x in defects):
        # owner rule: an opening that does not show what the first line names is a HIGH defect -> replaced
        defects.append({'shot': 1, 'type': 'opening', 'severity': 'high',
                        'note': 'opening does not show the first line: ' + str(res.get('opening_note', ''))[:200]})
    for x in defects:
        k = int(x['shot']) - 1
        if 0 <= k < len(sb['beats']):
            b = sb['beats'][k]
            x['file'] = b.get('image') or b.get('clip') or b.get('bg')
            x['mode'] = 'graphic' if b.get('graphic') else b['mode']     # our own cards are never "banned"
    return {'defects': defects, 'overall': res.get('overall', ''), 'opening_ok': res.get('opening_ok'),
            'opening_note': res.get('opening_note', '')}


def report(rounds):
    lines = ['# Visual review', '']
    for r, res in enumerate(rounds, 1):
        lines.append(f"## Round {r}: {res.get('overall', '')}")
        if res.get('opening_ok') is not None:
            lines.append(f"- OPENING {'OK' if res['opening_ok'] else 'NOT OK'}: {res.get('opening_note', '')}")
        lines += [f"- shot {d['shot']} [{d.get('severity')}] {d.get('type')}: {d.get('note', '')}" for d in res['defects']] or ['- no defects']
        lines.append('')
    return '\n'.join(lines)
