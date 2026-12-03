"""The comic_story_v1 production line (studio/pipeline.json: youtube_comic, youtube_comic_short).

A long video (L<date>_N) goes research -> script -> art -> animate -> voice -> render -> review -> shorts -> package ->
upload; every chapter becomes its own Short job (S<date>_N: cut -> package -> upload). The work itself is done by
work/comic/lib (ChatGPT pictures in BrowserOS, local 2.5D motion, Kokoro voice, the ffmpeg renderer); these steps write the
factory's records so every gate, the release check and every dashboard page treat comic videos like any other:
factcheck.json / pro_job.json (facts), storyboard.json / video.mp4 / subtitles.srt (edit), qc.json + upload.json
(technical QC), provenance.json (a licence record per picture), creative_qc.json (creative review).

Picture and clip budgets are the owner's: Platform settings > YouTube (comic_images, comic_clips; studio/platforms.py).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from sections.engine.context import Ctx, Hold
from studio.limits import LimitError
from studio.resources import Wait
from studio.state import now_iso, read_json, write_json

FACTORY = Path(__file__).resolve().parents[3]
COMIC_LIB = FACTORY / 'work' / 'comic' / 'lib'
STYLE_REFS = FACTORY / 'work' / 'comic' / 'template' / 'art' / 'refs'
PROFILE = 'comic_story_v1'
OWN_WORK = ('Original artwork made for this channel: an AI-generated illustration (ChatGPT image generation) from the '
            "channel's own prompt and character sheet; own work, no third-party image used")
STYLE = ("STYLE: cinematic comic illustration exactly like the attached STYLE images (clean dark ink outlines, cel "
         "shading with soft painted texture, muted palette, motivated single key light). Use them for STYLE ONLY - do "
         "not draw the people shown in them. Landscape 3:2 (1536x1024), full frame, no borders, no panels, no text, no "
         "lettering, no logos. Keep the main characters inside the middle 60 % of the width. Original character "
         "designs only: no likeness of any existing comic, film or game character, no costumes or logos. No gore.")


STYLE_FROM_TEXT = (
    "STYLE: cinematic comic illustration with clean dark ink outlines, cel shading with soft painted texture, "
    "a muted palette and one motivated key light. Create the visual style from this written description. "
    + STYLE[STYLE.index('Landscape 3:2'):]
)


def _lib():
    from sections.platform.paths import add_comic_lib
    add_comic_lib()


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _budget(ctx: Ctx) -> dict[str, int]:
    """The owner's budget per comic video: Platform settings > YouTube (pictures, animation clips)."""
    from studio import platforms
    yt = platforms.load(ctx.cfg)['youtube']
    return {'images': int(yt.get('comic_images') or 0), 'clips': int(yt.get('comic_clips') or 0)}


def _status(ctx: Ctx, note: str) -> None:
    """A one-line progress note the dashboard shows while a long stage works."""
    write_json(ctx.dir / 'reports' / 'progress.json', {'stage': ctx.stage['id'], 'note': note, 'at': now_iso()})
    print(note, flush=True)                      # the worker log: Live work shows its last line


def _ask(prompt: str, check, **kw):
    from sections.common import ask_json
    return ask_json(prompt, check, **kw)


# ------------------------------------------------------------------ research
def _research_problems(d: Any) -> list[str]:
    if not isinstance(d, dict):
        return ['answer must be a JSON object']
    out = []
    facts = d.get('facts')
    if not isinstance(facts, list) or len(facts) < 8:
        out.append('"facts" needs at least 8 verified facts')
    else:
        for i, f in enumerate(facts):
            src = [u for u in (f.get('sources') or []) if isinstance(u, str) and u.startswith('http')] if isinstance(f, dict) else []
            hosts = {re.sub(r'^www\.', '', u.split('/')[2]) for u in src if u.count('/') >= 2}
            if not isinstance(f, dict) or not str(f.get('text') or '').strip():
                out.append(f'fact {i + 1}: needs "text"')
            elif len(hosts) < 2:
                out.append(f'fact {i + 1}: needs 2+ sources from different websites')
    for k in ('subject', 'creators', 'owner'):
        if not str(d.get(k) or '').strip():
            out.append(f'"{k}" is required')
    return out


def research(ctx: Ctx) -> str:
    """Verified facts (2+ independent sources each) for the job's subject; the facts gate's records."""
    from studio.pro import ai
    job = ctx.job()
    topic = job.get('topic') or job.get('title')
    prompt = (f'Research for an illustrated YouTube video: "{topic}". Use web search and read the pages. Return JSON:\n'
              '{"subject": "...", "continuity": "which original works / continuity the story follows", '
              '"creators": "creator names", "owner": "rights owner, e.g. Marvel", '
              '"facts": [{"text": "one verifiable fact (works, issue numbers, years, events)", "sources": ["url", "url"]}], '
              '"excluded": ["claims you found only once or that conflict - never to be stated"], '
              '"hypothetical_allowed": "one clearly signposted what-if the video may ask"}\n'
              'Rules: 12-20 facts covering the whole story from origin to today; every fact backed by at least two '
              'independent websites; original source material over adaptations; no rumours.'
              + (f'\n\nThe last attempt failed: {ctx.last_error[:500]}' if ctx.last_error else ''))
    d = _ask(prompt, _research_problems, model=ai.SONNET, effort='medium', tools=('WebSearch', 'WebFetch'),
             tools_required=True, timeout=35 * 60)
    write_json(ctx.dir / 'evidence.json', {**d, 'topic': topic, 'at': now_iso()})
    claims = [{'label': 'FACT', 'text': f['text'], 'verified': True, 'source': f['sources'][0], 'sources': f['sources'],
               'status': 'verified'} for f in d['facts']]
    write_json(ctx.dir / 'factcheck.json', {'claims': claims, 'script': '', 'excluded': d.get('excluded', []),
                                            'schema_version': 2})
    write_json(ctx.dir / 'pro_job.json', {**job, 'script': '', 'subject': d['subject']})
    return f"{len(claims)} facts, each from 2+ websites"


# ------------------------------------------------------------------ script
def _channel_tag() -> str:
    """'#YourChannelName ' from the channel set up on My channel (each owner gets their own hashtag), or ''."""
    try:
        from onboarding import service
        from onboarding.store import Store
        store = Store()
        ch = store.channel(service.active(store) or '')
        tag = re.sub(r'[^A-Za-z0-9]', '', ch.name) if ch and ch.name else ''
        return f'#{tag} ' if tag else ''
    except Exception:                                    # noqa: BLE001 - a description never fails on this
        return ''


def _set_aside_old_art(folder: Path) -> None:
    """A new script has a new picture plan under the same keys (A1, A2...): pictures, clips and cut-outs drawn for
    the old plan move to art/old-<time>/ so they are never reused under a new prompt."""
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    for sub in ('art/inbox', 'art/refs', 'art/layers', 'animation-test/mp4', 'art/redraw.json'):
        src = folder / sub
        if src.exists() and (src.is_file() or any(src.iterdir())):
            dst = folder / 'art' / f'old-{stamp}' / sub.replace('/', '_')
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))


def _script_problems(d: Any, facts_n: int, max_art: int) -> list[str]:
    if not isinstance(d, dict):
        return ['answer must be a JSON object']
    out = []
    ch = d.get('chapters')
    if not isinstance(ch, list) or not 8 <= len(ch) <= 12:
        return ['"chapters": 8-12 chapters']
    scenes = (d.get('art_plan') or {}).get('scenes') or {}
    cast = [c.get('name') for c in (d.get('art_plan') or {}).get('cast') or [] if isinstance(c, dict)]
    if not cast or len(cast) > 4:
        out.append('art_plan.cast: 1-4 recurring characters with "name" and "look"')
    keys = []
    for i, c in enumerate(ch):
        if not isinstance(c, dict):
            out.append(f'chapter {i + 1}: must be an object')
            continue
        n = len(str(c.get('text') or '').split())
        if not 110 <= n <= 175:
            out.append(f'chapter {i + 1}: {n} words (110-170)')
        if not 8 <= len(str(c.get('hook') or '')) <= 60:
            out.append(f'chapter {i + 1}: hook 8-60 characters')
        for k in ('id', 'title', 'ref'):
            if not str(c.get(k) or '').strip():
                out.append(f'chapter {i + 1}: "{k}" required')
        art = c.get('art') or []
        if not 2 <= len(art) <= max(6, max_art // 8):
            out.append(f'chapter {i + 1}: 2-{max(6, max_art // 8)} art keys')
        for a in art:
            if a not in scenes:
                out.append(f'chapter {i + 1}: art key {a} has no scene in art_plan.scenes')
            keys.append(a)
        for co in c.get('callouts') or []:
            if str(co.get('word', '')).lower().strip('.,!?') not in str(c.get('text', '')).lower():
                out.append(f'chapter {i + 1}: callout word "{co.get("word")}" is not in the text')
    if len(set(keys)) > max_art:
        out.append(f'{len(set(keys))} different pictures planned; the budget allows {max_art} (reuse pictures across shots)')
    for k, sc in scenes.items():
        if not isinstance(sc, dict) or not str(sc.get('prompt') or '').strip():
            out.append(f'scene {k}: needs "prompt"')
        elif any(n not in cast for n in sc.get('characters') or []):
            out.append(f'scene {k}: characters must be names from art_plan.cast')
    if not str(d.get('title') or '').strip() or len(d['title']) > 90:
        out.append('"title": up to 90 characters')
    if not str(d.get('description') or '').strip():
        out.append('"description" required')
    return out


def script(ctx: Ctx) -> str:
    """The long video's script in chapters (each chapter a self-contained Short) and its picture plan."""
    from studio.pro import ai
    ev = read_json(ctx.dir / 'evidence.json')
    b = _budget(ctx)
    if b['images'] < 8:
        raise Wait('set the picture budget in Platform settings > YouTube (at least 8 pictures per comic video) - production waits')
    max_art = b['images'] - 1                                  # one picture is the character sheet
    per_ch = max(3, min(14, max_art // 11))                    # ~11 chapters
    _status(ctx, f'writing the new script and planning {max_art} pictures')
    facts = '\n'.join(f"- {f['text']}" for f in ev['facts'])
    prompt = f'''Write an illustrated YouTube video about {ev['subject']} in the style of the channels Rover Explains
("The ENTIRE History of ...") and Born in Lore: one subject's whole story, told in 8-12 chapters, fast and vivid,
spoken narration. Every chapter must work on its own as a 45-60 second YouTube Short: its first sentence is a hook,
it tells one moment and its consequence. Use ONLY these verified facts:
{facts}
Never state: {'; '.join(ev.get('excluded') or []) or '-'}
Allowed what-if (clearly signposted as hypothetical): {ev.get('hypothetical_allowed') or '-'}

Return JSON:
{{"title": "The ENTIRE Story of ... (<= 90 chars)", "description": "2-3 sentences for YouTube",
 "tags": ["..."], "spoken": {{"odd name": "how to pronounce"}},
 "chapters": [{{"id": "c1", "title": "chapter title", "hook": "the Short's title, <= 60 chars",
   "ref": "comic/work and year", "creators": "{ev['creators']}", "owner": "{ev['owner']}",
   "text": "110-170 words of narration, first sentence = the hook line",
   "art": ["A1", "A2", "A3"], "callouts": [{{"word": "a word from the text", "text": "SLAM WORD", "color": "#E3342F"}}],
   "action": {{}}}}],
 "art_plan": {{"cast": [{{"name": "REED", "look": "age, hair, face, build, clothes - an ORIGINAL design, no costume"}}],
   "scenes": {{"A1": {{"prompt": "what the picture shows, who is where, mood, light", "characters": ["REED"]}}}}}}}}
Picture rules: at most {max_art} different pictures in total; about {per_ch} per chapter (a NEW picture for every
sentence or half sentence - the reference channels show a new set-up every ~3 s). Vary them like a film: wide
establishing shot, two-shot, close-up of a face reacting, a hand or object detail, a shot from behind; the same moment
may be shown from two angles. When a character acts (raises a hand, strikes, turns, falls), draw the action as 2-3
pictures in a row of the same moment, each a later pose with the same framing and setting (hand raised -> fist ->
fist on the table): the cuts between them read as the character moving. A character keeps one look (and mask on/off, scars) as the story says at that point; a
scene
names ONLY the cast members visible in it; never show a character or object where the story says it is not;
describe violence without showing harm to a person. Original character designs only - no costumes or likenesses
of existing characters.''' + (f'\n\nThe last attempt failed: {ctx.last_error[:600]}' if ctx.last_error else '')
    d = _ask(prompt, lambda x: _script_problems(x, len(ev['facts']), max_art), model=ai.SONNET, effort='medium',
             timeout=55 * 60)
    plan = d.pop('art_plan')
    _set_aside_old_art(ctx.dir)
    write_json(ctx.dir / 'script.json', d)
    write_json(ctx.dir / 'art_plan.json', plan)
    narration = ' '.join(c['text'].strip() for c in d['chapters'])
    for name in ('factcheck.json', 'pro_job.json'):
        rec = read_json(ctx.dir / name)
        rec['script'] = narration                                # the facts gate: checked script == production script
        if name == 'pro_job.json':
            rec['title'] = d['title']
        write_json(ctx.dir / name, rec)
    return f"{len(d['chapters'])} chapters, {len(set(k for c in d['chapters'] for k in c['art']))} pictures planned"


# ------------------------------------------------------------------ art
def _sheet_strips(sheet: Path, cast: list[str], out_dir: Path) -> dict[str, Path]:
    """The character sheet shows the cast left to right in equal columns: one reference strip per character."""
    from PIL import Image
    im = Image.open(sheet).convert('RGB')
    w = im.width / len(cast)
    out = {}
    for i, name in enumerate(cast):
        p = out_dir / f'ref-{name.lower()}.png'
        im.crop((round(i * w), 0, round((i + 1) * w), im.height)).save(p)
        out[name] = p
    return out


def _ref_for(names: list[str], strips: dict[str, Path], out_dir: Path, key: str) -> Path | None:
    from PIL import Image
    parts = [Image.open(strips[n]) for n in names if n in strips]
    if not parts:
        return None
    h = max(p.height for p in parts)
    img = Image.new('RGB', (sum(p.width for p in parts), h), (200, 200, 200))
    x = 0
    for p in parts:
        img.paste(p, (x, 0))
        x += p.width
    path = out_dir / f'ref-{key}.png'
    img.save(path)
    return path


def art(ctx: Ctx) -> str:
    """Every planned picture via the owner's ChatGPT (BrowserOS), within the owner's budget. A refused or failed picture
    is reported; the chapter reuses its other pictures. Pictures already drawn are kept (a retry continues)."""
    _lib()
    import chatgpt_image as cg
    plan = read_json(ctx.dir / 'art_plan.json')
    sc = read_json(ctx.dir / 'script.json')
    budget = _budget(ctx)['images']
    inbox, refs_dir = ctx.dir / 'art' / 'inbox', ctx.dir / 'art' / 'refs'
    for d in (inbox, refs_dir, ctx.dir / 'art' / 'raw'):
        d.mkdir(parents=True, exist_ok=True)
    styles = sorted(p for p in STYLE_REFS.glob('style-*.png') if p.is_file())
    style = STYLE if styles else STYLE_FROM_TEXT
    receipts = read_json(ctx.dir / 'art_receipts.json') or {'pictures': {}}

    def used():
        return sum(1 for f in (ctx.dir / 'art' / 'raw').glob('*.json')
                   if (read_json(f) or {}).get('sent', True) is not False)

    def one(key, text, refs):
        if (inbox / f'{key}.png').is_file():
            return True
        if used() >= budget:
            receipts['pictures'][key] = {'ok': False, 'why': f'picture budget used ({budget})'}
            return False
        try:
            rec = cg.draw(ctx.dir, key, text, refs, ledger=Path(ctx.cfg.studio_dir) / 'comic_calls.jsonl')
        except (ConnectionError, OSError) as exc:
            raise Wait(f'BrowserOS is not reachable ({str(exc)[:80]}) - open BrowserOS, signed in to chatgpt.com') from exc
        receipts['pictures'][key] = {'ok': bool(rec['images']), 'why': rec['error'][:200], 'chat': rec['chat'],
                                     'refused': rec['refused']}
        write_json(ctx.dir / 'art_receipts.json', receipts)
        if rec['limit']:
            raise LimitError('chatgpt', 'ChatGPT picture limit reached',
                             dt.datetime.now() + dt.timedelta(hours=3))
        return bool(rec['images'])

    cast = [c['name'] for c in plan['cast']]
    looks = '\n'.join(f"{c['name']}: {c['look']}" for c in plan['cast'])
    _status(ctx, 'drawing the character sheet')
    sheet_text = (f'Create an image. Generate exactly ONE image, landscape 3:2 (1536x1024). Do not ask questions.\n\n{style}\n\n'
                  f'Create ONE character reference sheet on a plain light-grey background: the characters side by side, '
                  f'LEFT TO RIGHT in exactly this order, each in its own equal-width column, full body front view with a '
                  f'head close-up above: {", ".join(cast)}. No text, no labels.\n{looks}')
    if not one('sheet', sheet_text, styles):
        raise Hold('the character sheet could not be drawn: ' + receipts['pictures']['sheet']['why'])
    strips = _sheet_strips(inbox / 'sheet.png', cast, refs_dir)
    keys = list(dict.fromkeys(k for c in sc['chapters'] for k in c['art']))
    for i, key in enumerate(keys):
        s = plan['scenes'][key]
        _status(ctx, f'drawing picture {i + 1} of {len(keys)} ({key})')
        names = [n for n in s.get('characters') or [] if n in strips]
        ref = _ref_for(names, strips, refs_dir, key)
        cast_line = ('CAST: match the attached CHARACTER REFERENCE exactly (faces, hair, build, clothes). Draw ONLY: '
                     + ', '.join(names) + '.' if names else 'No recurring characters in this picture.')
        text = (f'Create an image. Generate exactly ONE image, landscape 3:2 (1536x1024). Do not ask questions.\n\n'
                f'{style}\n\n{cast_line}\n\n{s["prompt"]}')
        one(key, text, styles + ([ref] if ref else []))
    missing = [k for k in keys if not (inbox / f'{k}.png').is_file()]
    for c in sc['chapters']:
        if all(k in missing for k in c['art']):
            raise Hold(f"chapter {c['id']} has no picture ({', '.join(c['art'])} failed) - raise the budget or edit "
                       'the script, then retry the art stage')
    receipts.update(drawn=len(keys) - len(missing), missing=missing, budget=budget, at=now_iso())
    write_json(ctx.dir / 'art_receipts.json', receipts)
    _tidy_chats(ctx)
    return f"{len(keys) - len(missing)}/{len(keys)} pictures" + (f"; missing {', '.join(missing)}" if missing else '')


# ------------------------------------------------------------------ animate
def animate(ctx: Ctx) -> str:
    """Motion for the pictures, made locally: the renderer's 2.5D camera (figure and room on separate layers) and the
    script's pose sequences (the same moment drawn 2-3 times as the action happens). No Codex, no clip budget
    (owner, 3 Dec 2026: never Codex for pictures or clips; ChatGPT's own GIFs are too small for HD - tested)."""
    _lib()
    import motion25d
    sc = read_json(ctx.dir / 'script.json')
    keys = list(dict.fromkeys(k for c in sc['chapters'] for k in c['art']
                              if (ctx.dir / 'art' / 'inbox' / f'{k}.png').is_file()))
    layered = 0
    for i, key in enumerate(keys):                 # cut-outs prepared once here, so the render only moves them
        _status(ctx, f'preparing depth layers {i + 1} of {len(keys)} ({key})')
        _, fg, _, _ = motion25d.layers(ctx.dir / 'art' / 'inbox' / f'{key}.png', ctx.dir / 'art' / 'layers')
        layered += fg is not None
    write_json(ctx.dir / 'animation.json', {'clips': [], 'local_motion': keys, 'layered': layered,
                                            'method': '2.5D camera + pose sequences (no Codex)', 'at': now_iso()})
    return f'{len(keys)} pictures ready for motion ({layered} with a separate figure layer)'


# ------------------------------------------------------------------ voice
def voice(ctx: Ctx) -> str:
    _lib()
    import longform
    _status(ctx, 'recording the narration')
    longform.narrate(ctx.dir)
    sc = longform.load(ctx.dir)
    parts = [ctx.dir / 'narration' / c['id'] / 'narration.wav' for c in sc['chapters']]
    lst = ctx.dir / 'narration' / 'parts.txt'
    import ffrender
    lst.write_text(''.join(ffrender.ff_list_line(p) for p in parts))
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(lst),
                    '-c', 'copy', str(ctx.dir / 'narration.wav')], check=True)
    total = sum(read_json(ctx.dir / 'narration' / c['id'] / 'chapter.json')['duration'] for c in sc['chapters'])
    return f'{total / 60:.1f} min of narration'


# ------------------------------------------------------------------ render + records
def measure(video: Path) -> dict[str, Any]:
    """Technical QC of one export: size, length, loudness, true peak, black share."""
    pr = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                                    'stream=codec_type,width,height:format=duration', '-of', 'json', str(video)],
                                   capture_output=True, text=True).stdout or '{}')
    v = next((s for s in pr.get('streams', []) if s['codec_type'] == 'video'), {})
    a = next((s for s in pr.get('streams', []) if s['codec_type'] == 'audio'), None)
    dur = float(pr.get('format', {}).get('duration', 0))
    err = subprocess.run(['ffmpeg', '-nostdin', '-i', str(video), '-af', 'ebur128=peak=true', '-vf',
                          'blackdetect=d=0.5:pix_th=0.08', '-f', 'null', '-'], capture_output=True, text=True).stderr
    lufs = re.findall(r'I:\s+(-?[\d.]+) LUFS', err)
    peak = re.findall(r'Peak:\s+(-?[\d.]+) dBFS', err)
    black = sum(float(x) for x in re.findall(r'black_duration:([\d.]+)', err))
    return {'width': v.get('width'), 'height': v.get('height'), 'duration': round(dur, 2), 'has_audio': a is not None,
            'integrated_lufs': float(lufs[-1]) if lufs else None, 'true_peak': float(peak[-1]) if peak else None,
            'black_share': round(black / dur, 3) if dur else 1.0}


def qc_record(video: Path, want: tuple[int, int], length: tuple[float, float], shots: list[dict]) -> dict[str, Any]:
    m = measure(video)
    stale = max((s['end'] - s['start'] for s in shots), default=0.0)
    fails = []
    if (m['width'], m['height']) != want:
        fails.append(f"picture {m['width']}x{m['height']} (want {want[0]}x{want[1]})")
    if not length[0] <= m['duration'] <= length[1]:
        fails.append(f"length {m['duration']:.0f} s (want {length[0]:.0f}-{length[1]:.0f})")
    if not m['has_audio'] or m['integrated_lufs'] is None or not -17.5 <= m['integrated_lufs'] <= -11:
        fails.append(f"loudness {m['integrated_lufs']} LUFS (want about -14)")
    if m['true_peak'] is not None and m['true_peak'] > -0.5:
        fails.append(f"true peak {m['true_peak']} dBFS (want <= -1)")
    if m['black_share'] > 0.08:
        fails.append(f"{m['black_share'] * 100:.0f} % black")
    if stale > 6.0:
        fails.append(f'a single picture holds {stale:.1f} s (want <= 6)')
    return {**m, 'longest_stale_sec': round(stale, 2), 'pass': not fails, 'fail_reasons': fails,
            'video_sha256': _sha(video), 'checked_at': now_iso()}


def provenance_record(folder: Path, art_dir: Path, keys: list[str], video: Path, raw_dir: Path) -> dict[str, Any]:
    from sections.pictures import provenance as pv
    lic = pv.licence(OWN_WORK)
    receipts = {}
    for f in raw_dir.glob('*.json'):
        r = read_json(f) or {}
        for img in r.get('images') or []:
            receipts[Path(img['file']).stem] = {'receipt': f.name, 'chat': r.get('chat', ''),
                                                'prompt_sha256': r.get('prompt_sha256', '')}
    assets = []
    for k in keys:
        p = art_dir / f'{k}.png'
        if not p.is_file():
            continue
        r = receipts.get(k, {})
        assets.append({'file': f'art/inbox/{k}.png', 'sha256': _sha(p), 'provider': 'chatgpt', 'media_kind': 'illustration',
                       'source_url': r.get('chat', ''), 'licence_text': OWN_WORK, 'licence': asdict(lic) | {'compatible': lic.compatible},
                       'verification': {'method': 'own_work', 'receipt': r.get('receipt', ''),
                                        'prompt_sha256': r.get('prompt_sha256', '')},
                       'role': 'graphic', 'origin': 'original_illustration', 'fiction_signals': [], 'tagged': False})
    return {'video_sha256': _sha(video), 'policy': {'kind': 'illustrated', 'recipe_id': 'ai_image_story'},
            'assets': assets, 'duplicates': [], 'built_at': now_iso()}


def _description(sc: dict, folder: Path) -> str:
    shots = read_json(folder / 'renders' / 'shots.json') or {}
    marks = []
    for c in sc['chapters']:
        s = int(round((shots.get('chapters', {}).get(c['id'], {}).get('start_in_long') or 0)))
        marks.append(f'{s // 60}:{s % 60:02d} {c["title"]}')
    if marks and not marks[0].startswith('0:00'):
        marks[0] = '0:00 ' + marks[0].split(' ', 1)[1]
    owners = sorted({c.get('owner', '') for c in sc['chapters'] if c.get('owner')}) or ['their owners']
    creators = sorted({c.get('creators', '') for c in sc['chapters'] if c.get('creators')})
    return (f"{sc['description']}\n\n" + '\n'.join(marks) +
            f"\n\nAn illustrated retelling of the original works. Characters created by {', '.join(creators) or 'their creators'}; "
            f"owned by {' and '.join(owners)}. This channel is not affiliated with or endorsed by {' or '.join(owners)}. "
            'The artwork is original illustration; no comic panels or film footage are used.\n\n'
            'Made with AI assistance: AI-generated illustrations and animation, and a synthetic narration voice.\n\n'
            f'{_channel_tag()}#ComicHistory')


def _tidy_chats(ctx: Ctx) -> None:
    """Delete the ChatGPT chats this video's pictures were drawn in (the owner's ChatGPT stays clean). Each chat is
    normally deleted right after its picture is downloaded; this catches any left over. Never stops the video."""
    raw = ctx.dir / 'art' / 'raw'
    if not raw.is_dir():
        return
    try:
        import chatgpt_image as cg
        res = cg.tidy(ctx.dir)
        if res:
            gone = sum(v in ('deleted', 'gone') for v in res.values())
            print(f'ChatGPT chats cleaned up: {gone}/{len(res)}', flush=True)
    except Exception as exc:                    # noqa: BLE001 - the browser may be closed; tried again next time
        print(f'ChatGPT chat clean-up skipped: {str(exc)[:200]}', flush=True)


def render(ctx: Ctx) -> str:
    _lib()
    import longform
    _status(ctx, 'clearing this video\'s ChatGPT chats')
    _tidy_chats(ctx)
    _status(ctx, 'rendering the long video and its Shorts')
    longform.render(ctx.dir)
    r = ctx.dir / 'renders'
    shutil.copy2(r / 'long.mp4', ctx.dir / 'video.mp4')
    shutil.copy2(r / 'long.en.srt', ctx.dir / 'subtitles.srt')
    shots = read_json(r / 'shots.json')
    write_json(ctx.dir / 'storyboard.json', {'format': 'long', **shots['long'], 'chapters': list(shots['chapters'])})
    sc = longform.load(ctx.dir)
    keys = list(dict.fromkeys(k for c in sc['chapters'] for k in c['art']))
    qc = qc_record(ctx.dir / 'video.mp4', (1920, 1080), (120, 1500), shots['long']['shots'])
    write_json(ctx.dir / 'qc.json', qc)
    write_json(ctx.dir / 'provenance.json', provenance_record(ctx.dir, ctx.dir / 'art' / 'inbox', keys + ['sheet'],
                                                              ctx.dir / 'video.mp4', ctx.dir / 'art' / 'raw'))
    write_json(ctx.dir / 'upload.json', {'file': str(ctx.dir / 'video.mp4'), 'title': sc['title'][:100],
                                         'description': _description(sc, ctx.dir), 'tags': sc.get('tags', []),
                                         'format': 'long', 'ai_disclosure': True, 'made_for_kids': False,
                                         'subtitles': str(ctx.dir / 'subtitles.srt'), 'ready': qc['pass']})
    if not qc['pass']:
        raise Hold('technical QC: ' + '; '.join(qc['fail_reasons']))
    return f"{qc['duration'] / 60:.1f} min, {qc['integrated_lufs']} LUFS, {len(shots['chapters'])} Shorts rendered"


# ------------------------------------------------------------------ review
def _frames(video: Path, out: Path, every: float, max_n: int = 36) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    dur = measure(video)['duration']
    n = max(1, min(max_n, int(dur / every)))
    files = []
    for i in range(n):
        t = (i + 0.5) * dur / n
        f = out / f'f{i:03d}.jpg'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', f'{t:.2f}', '-i', str(video), '-frames:v', '1',
                        '-vf', 'scale=480:-1', str(f)], check=False)
        if f.is_file():
            files.append(f)
    return files


def _edit_findings(rv: dict, edit: dict) -> None:
    """Measured edit faults the reviewer cannot judge from sampled frames (skill judge-video): a picture shown in
    too many cuts in a row (the "bouncing still") or frozen shots cap editing at 3; too few different pictures is
    reported (it is the owner's picture budget, not an editing fault)."""
    ref = edit.get('verdict') or {}
    found = []
    if ref.get('same_picture_run', 'ok') != 'ok':
        found.append(('medium', f"the same picture is shown in {edit['same_picture_run']} cuts in a row (reference: at "
                                'most 4) - reads as a still sliding back and forth'))
    if ref.get('frozen_share', 'ok') != 'ok':
        found.append(('medium', f"{round(edit['frozen_share'] * 100)} % of shots barely move (reference: at most 10 %)"))
    if found:
        r = rv['ratings'].setdefault('editing', {})
        if isinstance(r.get('rating'), (int, float)):
            r['rating'] = min(r['rating'], 3)
            r['note'] = (r.get('note') or '') + ' [capped at 3 by the measured edit: ' + '; '.join(w for _, w in found) + ']'
    if ref.get('new_picture_s', 'ok') != 'ok':
        found.append(('low', f"a new picture every {edit['new_picture_s']} s (reference channels ~3 s); more pictures "
                             'need a higher picture budget'))
    n = len(rv.get('defects') or [])
    rv['defects'] = (rv.get('defects') or []) + [
        {'id': f'm{n + i + 1}', 'severity': sev, 'root_cause': 'motion', 'start': 0, 'note': 'measured: ' + what}
        for i, (sev, what) in enumerate(found)]


def review(ctx: Ctx) -> str:
    """Creative review of this exact export (the factory's rubric scoring, the comic profile's weights). The reviewer
    sees frames; the voice and audio are rated from measurements (Kokoro + alignment, loudness)."""
    from sections.pictures import provenance as pv
    from sections.review import creative_v2 as cq
    from sections.setup import profile as profiles
    from studio.pro import ai
    sc = read_json(ctx.dir / 'script.json')
    _lib()
    import judge
    edit = judge.measure(ctx.dir / 'video.mp4')          # the edit measured against the reference channels
    write_json(ctx.dir / 'reports' / 'edit_measure.json', {**edit, 'reference': judge.REFERENCE, 'at': now_iso()})
    frames = _frames(ctx.dir / 'video.mp4', ctx.dir / 'reports' / 'review-frames', every=12)
    prompt = (f'You review an illustrated YouTube video "{sc["title"]}" before it is published. Look at these frames '
              f'(Read each file): {", ".join(str(f) for f in frames)}\nIts narration (chapters): '
              + ' | '.join(f"{c['title']}: {c['text'][:300]}" for c in sc['chapters']) +
              '\nRate 0-5 (5 = excellent): story, visual_storytelling (pictures match the narration, consistent '
              'characters, no wrong person/object in a scene), factual_integrity (no claim beyond the narration), '
              'editing (variety, pacing), captions. ON-SCREEN TEXT RULES for this long video (the house style, like '
              'the reference channels Rover Explains and Born in Lore): the video title card at the start and a chapter '
              'title card (large text with a red underline) at the start of each chapter are INTENDED - they are not '
              'captions and never a defect. Word captions are deliberately NOT burned in: the subtitles are a separate '
              '.srt file uploaded to YouTube. So rate captions 5 unless you see word-by-word caption text or slam-in '
              'words in the frames, or a title card that is cut off, misspelt or unreadable. '
              'Use null for voice and audio (you cannot hear). Return JSON {"ratings": {"story": {"rating": n, '
              '"note": ".."}, ...all of story, visual_storytelling, factual_integrity, voice, editing, captions, audio}, '
              '"defects": [{"id": "d1", "severity": "critical|high|medium|low", "root_cause": "script|asset|crop|'
              'motion|graphic|captions|voice|audio", "start": seconds, "note": ".."}], '
              '"hard_gates": {"misleading_imagery": false, "factual_contradiction": false}}')
    rv = _ask(prompt, cq.validate, model=ai.SONNET, effort='medium', tools=('Read',), tools_required=True,
              timeout=20 * 60)
    _edit_findings(rv, edit)
    qc = read_json(ctx.dir / 'qc.json') or {}
    rubric = profiles.PROFILES[PROFILE]['creative_rubric']
    gates = {'technical': bool(qc.get('pass')), 'rights': [p.what for p in pv.problems(ctx.dir) if p.severity != 'warning'],
             'facts': [], 'listened': ('automated', 'voice: Kokoro narration aligned to the script; audio: loudness '
                                                   'and true peak measured'), 'evidence': []}
    score = cq.score(rv, rubric, gates)
    write_json(ctx.dir / 'creative_qc.json', {'video_sha256': _sha(ctx.dir / 'video.mp4'), 'inputs': cq.fingerprints(ctx.dir),
                                              'review': rv, 'score': score, 'profile': PROFILE, 'at': now_iso()})
    write_json(ctx.dir / 'review.json', [{'video_sha256': _sha(ctx.dir / 'video.mp4'), 'source': 'creative_qc.json',
                                          'decision': score['decision'], 'total': score['total'],
                                          'defects': rv.get('defects') or [], 'at': now_iso()}])
    if score['decision'] != 'PASS':
        raise Hold(f"creative review {score['decision']} ({score['total']}/100): "
                   + '; '.join([*score['hard_failures'], *[f'{k} below minimum' for k in score['below_minimum']],
                                *[d.get('note', '')[:120] for d in rv.get('defects') or []
                                  if d.get('severity') in ('critical', 'high')]])[:600])
    return f"creative review PASS {score['total']}/100"


# ------------------------------------------------------------------ the Shorts
def shorts(ctx: Ctx) -> str:
    """Each chapter becomes its own Short job (same day, profile comic_story_v1, format short, parent = this video)."""
    sc = read_json(ctx.dir / 'script.json')
    jobs_dir = ctx.dir.parent / 'jobs'
    made = read_json(ctx.dir / 'shorts.json') or {}
    day = ctx.dir.parent.name.replace('-', '')
    taken = {p.stem for p in jobs_dir.glob('*.json')} | {p.name for p in ctx.dir.parent.iterdir()}
    n = 1
    for c in sc['chapters']:
        if c['id'] in made:
            continue
        while f'S{day}_{n}' in taken:
            n += 1
        sid = f'S{day}_{n}'
        taken.add(sid)
        write_json(jobs_dir / f'{sid}.json', {'id': sid, 'format': 'short', 'profile': PROFILE, 'title': c['hook'],
                                              'topic': c['title'], 'parent': ctx.dir.name, 'parent_dir': str(ctx.dir),
                                              'chapter': c['id'], 'topic_kind': 'illustrated',
                                              'recipe_id': 'ai_image_story', 'created': now_iso()})
        made[c['id']] = sid
    write_json(ctx.dir / 'shorts.json', made)
    return f'{len(made)} Shorts queued: ' + ', '.join(made.values())


def cut(ctx: Ctx) -> str:
    """A chapter Short takes its rendered video and records from the long video it was cut from."""
    _lib()
    job = ctx.job()
    parent, ch = Path(job['parent_dir']), job['chapter']
    st = read_json(parent / 'state.json') or {}
    if (st.get('stages', {}).get('review') or {}).get('status') != 'done':
        raise Wait(f"waiting for {job['parent']} to pass its review")
    src = parent / 'renders' / f'short-{ch}.mp4'
    if not src.is_file():
        raise Hold(f'{src.name} is missing in {job["parent"]} - re-run its render stage')
    shutil.copy2(src, ctx.dir / 'video.mp4')
    shutil.copy2(parent / 'narration' / ch / 'narration.wav', ctx.dir / 'narration.wav')
    shutil.copy2(parent / 'renders' / f'short-{ch}.srt', ctx.dir / 'subtitles.srt')
    shots = (read_json(parent / 'renders' / 'shots.json') or {})['chapters'][ch]
    write_json(ctx.dir / 'storyboard.json', {'format': 'short', 'parent': job['parent'], 'chapter': ch, **shots})
    qc = qc_record(ctx.dir / 'video.mp4', (1080, 1920), (15, 180), shots['shots'])
    write_json(ctx.dir / 'qc.json', qc)
    sc = read_json(parent / 'script.json')
    c = next(x for x in sc['chapters'] if x['id'] == ch)
    write_json(ctx.dir / 'provenance.json', provenance_record(ctx.dir, parent / 'art' / 'inbox', list(c['art']),
                                                              ctx.dir / 'video.mp4', parent / 'art' / 'raw'))
    owner = c.get('owner') or 'their owners'
    title = c['hook'][:90].rstrip() + ' #Shorts'
    desc = (f"{c['hook']} - {c.get('ref', '')}. Full story: {sc['title']}.\n\nAn illustrated retelling of the original "
            f"work. {c['title']} was created by {c.get('creators', 'its creators')} and is owned by {owner}; this channel "
            f"is not affiliated with or endorsed by {owner}. The artwork is original illustration; no comic panels or "
            'film footage are used.\n\nMade with AI assistance: AI-generated illustrations and animation, and a '
            f'synthetic narration voice.\n\n{_channel_tag()}#Shorts')
    write_json(ctx.dir / 'upload.json', {'file': str(ctx.dir / 'video.mp4'), 'title': title, 'description': desc,
                                         'tags': sc.get('tags', []), 'format': 'short', 'ai_disclosure': True,
                                         'made_for_kids': False, 'ready': qc['pass']})
    from sections.review import creative_v2 as cq
    pq = read_json(parent / 'creative_qc.json') or {}
    write_json(ctx.dir / 'creative_qc.json', {'video_sha256': _sha(ctx.dir / 'video.mp4'), 'inputs': cq.fingerprints(ctx.dir),
                                              'review': pq.get('review'), 'score': pq.get('score'), 'profile': PROFILE,
                                              'inherited_from': {'video': job['parent'],
                                                                 'video_sha256': pq.get('video_sha256')},
                                              'at': now_iso()})
    if not qc['pass']:
        raise Hold('technical QC: ' + '; '.join(qc['fail_reasons']))
    if (pq.get('score') or {}).get('decision') != 'PASS':
        raise Hold(f"the long video {job['parent']} did not pass its creative review")
    return f"Short of chapter {ch}: {qc['duration']:.0f} s"
