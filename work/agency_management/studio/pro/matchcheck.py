"""Strict picture check (owner, 22 Nov): every picture must SHOW what its sentence says - checked BEFORE rendering.

The picture search scores pictures with SigLIP and keeps one when it matches "what it should show" only slightly
better than "what it must not show" - nearly random (SilverSafe: a rhinoceros for "a phone number you call", a Khan
Academy logo for the product). Here a vision model looks at every picture the editor may use for a sentence, on
numbered sheets with the sentences listed, and names the ones that do not show what the sentence talks about.

  * rejected pictures are removed from the sentence;
  * a sentence left with nothing gets up to 2 reserve candidates, checked the same way;
  * a sentence still without a real match is shown as a clean text card (board.py), never a random picture.

Writes matchcheck.json. "Copied?" side-by-side composites are not checked (they are built from verified scenes).
"""
import hashlib
import json
import subprocess
from pathlib import Path

from . import ai
from .opening import sheet

PER_SHEET = 12
PROMPT = """You check the pictures of a narrated video BEFORE it is edited. Each tile is labelled like 3B:
3 = the sentence number below, B = one candidate picture for that sentence.
SENTENCES:
{sentences}
Read the image at: {sheet}
For EACH tile decide: does the picture SHOW the specific thing its sentence talks about (the named person, character,
object, place, document, number or event), recognisable on a phone? A picture that is only loosely related does NOT
count: another scene of the same film that does not show the named thing, generic stock (random people, buildings,
animals, offices), a logo or chart of something else, or decoration.
If a sentence names or attributes a claim to a real person, reject any portrait that you cannot identify as that
person. A clearly labelled original graphic can show an exact date or quantity when that fact is the point of the line.
Especially reject unrelated people and characters as substitutes. If the sentence refers to an interview or
document, an identifiable frame from the interview or its actual published page can qualify.
Reply with ONLY JSON: {{"bad": ["<labels that do NOT show their sentence>"], "notes": {{"<label>": "<what it shows instead>"}}}}"""


def _frame(clip, out, ff):
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ff, '-v', 'error', '-ss', '1.0', '-i', str(clip), '-frames:v', '1', '-vf', 'scale=480:-2', '-y', str(out)],
                   capture_output=True)
    return out if out.exists() else None


def _ask(entries, sentences, folder, tag):
    """entries: [(label, picture file, sentence index)] -> set of rejected labels (+ notes)."""
    bad, notes = set(), {}
    for n in range(0, len(entries), PER_SHEET):
        chunk = entries[n:n + PER_SHEET]
        idx = sorted({e[2] for e in chunk})
        sh = sheet([e[1] for e in chunk], folder / 'reports' / f'match_{tag}_{n // PER_SHEET + 1}.jpg')
        _relabel(sh, [e[0] for e in chunk])
        prompt = PROMPT.format(sentences='\n'.join(f'{i + 1}. {sentences[i]}' for i in idx), sheet=sh)
        ans = ai.ask(prompt, model=ai.HAIKU, effort='low', tools=('Read',))
        bad |= {str(x).strip().upper() for x in ans.get('bad') or []}
        notes.update({str(k).upper(): str(v)[:160] for k, v in (ans.get('notes') or {}).items()})
    return bad, notes


def _relabel(path, labels):
    """opening.sheet numbers tiles 1..n; overwrite them with the sentence labels (3B)."""
    from PIL import Image, ImageDraw, ImageFont
    from .opening import COLS, TILE_H, TILE_W
    img = Image.open(path)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype('arialbd.ttf', 34)
    except OSError:
        font = ImageFont.load_default()
    for k, label in enumerate(labels):
        x, y = (k % COLS) * TILE_W, (k // COLS) * TILE_H
        d.rectangle([x, y, x + 84, y + 44], fill=(0, 0, 0))
        d.text((x + 8, y + 4), label, fill=(255, 220, 0), font=font)
    img.save(path, quality=88)


def verify(folder, ff, ask_fn=None):
    """Check and repair folder/visuals.json in place. Returns {'kept', 'rejected', 'cards'}.
    ask_fn(entries, sentences, folder, tag) -> (rejected labels, notes); tests pass a fake, production uses _ask."""
    check = ask_fn or _ask
    folder = Path(folder)
    vf = folder / 'visuals.json'
    vis = json.loads(vf.read_text(encoding='utf-8'))
    beats = vis['beats']
    sentences = [b.get('text', '') for b in beats]
    (folder / 'reports').mkdir(exist_ok=True)
    frames = folder / 'reports' / 'match_frames'

    def pictures(b):
        out = []
        for key in ('still', 'still2', 'clip'):
            f = b.get(key)
            if not f or not Path(f).exists() or Path(f).name.startswith('compare_'):
                continue
            show = Path(f)
            if show.suffix.lower() == '.mp4':
                identity = hashlib.sha256(str(show.resolve()).encode()).hexdigest()[:16]
                show = _frame(f, frames / f'{show.stem}_{identity}.jpg', ff)
            if show:
                out.append((key, f, str(show)))
        return out

    # round 1: everything the editor would use
    entries, where = [], {}
    for i, b in enumerate(beats):
        for k, (key, f, show) in enumerate(pictures(b)):
            label = f'{i + 1}{"ABC"[k]}'
            entries.append((label, show, i))
            where[label] = (i, key, f)
    bad, notes = check(entries, sentences, folder, 'r1') if entries else (set(), {})
    rejected = 0
    for label in bad:
        if label in where:
            i, key, _ = where[label]
            beats[i][key] = None
            rejected += 1
    for b in beats:                                   # keep the strongest remaining picture first
        if not b.get('still') and b.get('still2'):
            b['still'], b['still2'] = b['still2'], None

    # round 2: sentences left with nothing get up to 2 reserve stills, checked the same way
    empty = [i for i, b in enumerate(beats) if not pictures(b) and not any(
        Path(str(b.get(k) or '')).name.startswith('compare_') for k in ('still', 'still2'))]
    reserves = []
    used = {str(b.get(k)) for b in beats for k in ('still', 'still2', 'clip') if b.get(k)}
    rejected_files = {where[label][2] for label in bad if label in where}
    try:      # pictures the review rejected earlier, or the main Short's pictures for a "different visuals" copy
        rejected_files |= set(json.loads((folder / 'banned.json').read_text(encoding='utf-8')))
    except (OSError, ValueError):
        pass
    for i in empty:
        cands = [s['file'] for s in beats[i].get('stills') or [] if s.get('ok') and s['file'] not in used
                 and s['file'] not in rejected_files and Path(s['file']).exists()][:2]
        for k, f in enumerate(cands):
            reserves.append((f'{i + 1}{"DE"[k]}', f, i))
    if reserves:
        bad2, notes2 = check(reserves, sentences, folder, 'r2')
        notes.update(notes2)
        for label, f, i in reserves:
            if label not in bad2 and not beats[i].get('still'):
                beats[i]['still'] = f
    cards = 0
    for i, b in enumerate(beats):
        b['nomatch'] = not pictures(b) and not Path(str(b.get('still') or '')).name.startswith('compare_')
        cards += b['nomatch']
    vf.write_text(json.dumps(vis, indent=1, ensure_ascii=False), encoding='utf-8')
    kept = sum(len(pictures(b)) for b in beats)
    report = {'kept': kept, 'rejected': rejected, 'cards': cards, 'notes': notes,
              'text_card_sentences': [i + 1 for i, b in enumerate(beats) if b['nomatch']]}
    (folder / 'matchcheck.json').write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf-8')
    return report
