"""The comic_story_v1 production line (studio/pipeline.json: youtube_comic, youtube_comic_short).

A long video (L<date>_N) goes research -> script -> art -> animate -> voice -> render -> review -> shorts -> package ->
upload; every chapter becomes its own Short job (S<date>_N: cut -> package -> upload). The work itself is done by
work/comic/lib (pictures through Codex - ChatGPT in BrowserOS while Codex is at its limit -, local 2.5D motion, Kokoro
voice, the ffmpeg renderer); these steps write the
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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from typing import Any

from sections.engine.context import Ctx, Hold, Rewind
from studio import comic_pilot
from studio.limits import LimitError
from studio.resources import Wait, check_internet
from studio.state import now_iso, read_json, write_json

FACTORY = Path(__file__).resolve().parents[3]
COMIC_LIB = FACTORY / 'work' / 'comic' / 'lib'
STYLE_REFS = FACTORY / 'work' / 'comic' / 'template' / 'art' / 'refs'
PROFILE = 'comic_story_v1'
FORMAT_REVIEW_VERSION = 1
OWN_WORK = ('Original artwork made for this channel: an AI-generated illustration (ChatGPT image generation) from the '
            "channel's own prompt and character sheet; own work, no third-party image used")
STYLE_FROM_TEXT = ("STYLE: cinematic comic illustration with clean dark ink outlines, cel shading with soft "
                   "painted texture, muted palette and a motivated single key light. "
                   "Landscape 3:2 (1536x1024), "
                   "full frame, no borders, no panels, no text, no lettering, no logos. Keep the main characters "
                   "inside the middle 60 % of the width. Original character designs only: no likeness of any "
                   "existing comic, film or game character, no costumes or logos. No gore.")
STYLE = ("Use the attached STYLE images for visual style ONLY; do not draw the people shown in them. "
         + STYLE_FROM_TEXT)


REVIEW_FIX_ROUNDS = 2       # automatic repairs after a full-video review hold (redraw what it names) before the owner
FIX_ROUNDS = 2              # automatic opening repairs (redraw the pictures the review names) before the owner is asked
OPENING_REVIEW_VERSION = 5  # 2: names the pictures to redraw; 3: the character sheet is the authority;
                            # 4: still pictures are judged as stills, only clip shots must move;
                            # 5: remembers earlier rounds, holds only for serious problems (smaller ones are notes)
_VERTICAL = re.compile(r'(?i)\b(locked\s+)?vertical\b(?=(?:\s+locked)?\s+(?:wide|knee-up|medium|close|shot|frame|'
                       r'framing|composition|two-shot|insert|angle))')


def _landscape(brief: str) -> str:
    """Long-video pictures are landscape 3:2. A brief written for a phone frame ('Vertical locked wide ...') pulls the
    picture, and the clip made from it, toward portrait framing that later loses heads and feet."""
    return _VERTICAL.sub(lambda m: (m.group(1) or '') + 'landscape', brief)


_LOCATION_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')


def _location(scene: dict) -> str:
    return str(scene.get('location') or '').strip().lower()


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
    # the owner can grant one video extra pictures (art/extra_pictures.json) without raising every video's budget
    extra = read_json(Path(ctx.dir) / 'art' / EXTRA_PICTURES) or {} if getattr(ctx, 'dir', None) else {}
    return {'images': int(yt.get('comic_images') or 0) + max(0, int(extra.get('images') or 0)),
            'clips': int(yt.get('comic_clips') or 0), 'picture_concurrency': yt['comic_picture_concurrency']}


EXTRA_PICTURES = 'extra_pictures.json'


FAILED_IN_A_ROW = 3
FAILED_REST_MINUTES = 30
FAILED_PER_PICTURE = 3          # a picture that failed this often is not asked for again in this art step


def _charged(rec: dict) -> bool:
    """A request uses the picture allowance unless nothing was sent or no picture was made (limit, failure)."""
    return rec.get('sent', True) is not False and not rec.get('limit') and not rec.get('failed')


CODEX_LIMIT = 'codex_drawing_limit.json'   # in the studio folder: Codex is at its usage limit until `until`


def _failures(folder: Path, key: str) -> int:
    """How often drawing this picture gave no picture and no reason ("image generation failed")."""
    return sum(1 for f in (folder / 'art' / 'raw').glob(f'*-{key}.json') if (read_json(f) or {}).get('failed'))


def _failing(folder: Path) -> bool:
    """The last FAILED_IN_A_ROW finished requests all failed (no picture, no reason): drawing rests a while."""
    done = [r for r in (read_json(f) or {} for f in sorted((folder / 'art' / 'raw').glob('*.json')))
            if r.get('images') or r.get('failed') or r.get('refused') or r.get('limit')]
    return len(done) >= FAILED_IN_A_ROW and all(r.get('failed') for r in done[-FAILED_IN_A_ROW:])


def _limit_until(rec: dict) -> dt.datetime:
    """When ChatGPT's picture limit resets (from its reply), else three hours from now."""
    try:
        at = dt.datetime.fromisoformat(str(rec.get('limit_until') or ''))
        if at > dt.datetime.now():
            return at
    except ValueError:
        pass
    return dt.datetime.now() + dt.timedelta(hours=3)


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
    for sub in ('art/inbox', 'art/refs', 'art/layers', 'art/raw', 'art_receipts.json',
                'animation-test', 'art/redraw.json', 'art/likeness.json', comic_pilot.REPORT, comic_pilot.VIDEO,
                'reports/opening_creative_review.json'):
        src = folder / sub
        if src.exists() and (src.is_file() or any(src.iterdir())):
            dst = folder / 'art' / f'old-{stamp}' / sub.replace('/', '_')
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))


def _script_problems(d: Any, facts_n: int, max_art: int, *, require_cues: bool = False, opening: bool = False) -> list[str]:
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
        low = 7 if opening and i == 0 else 2
        high = max(8 if opening and i == 0 else 6, max_art // 8)
        if not low <= len(art) <= high:
            out.append(f'chapter {i + 1}: {low}-{high} art keys')
        for a in art:
            if a not in scenes:
                out.append(f'chapter {i + 1}: art key {a} has no scene in art_plan.scenes')
            keys.append(a)
        if require_cues or 'cues' in c:
            _lib()
            from longform import cue_indices
            try:
                cue_indices(c)
            except (ValueError, TypeError, KeyError) as exc:
                out.append(f'chapter {i + 1}: {exc}')
        labels = c.get('long_labels', {})
        if (not isinstance(labels, dict) or len(labels) > 2 or not set(labels) <= set(art)
                or any(not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .,#&'’–-]{0,31}", label)
                       for label in labels.values())):
            out.append(f'chapter {i + 1}: long_labels must be up to two short factual labels keyed to artwork')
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
        elif 'location' in sc and not _LOCATION_ID.fullmatch(str(sc['location'])):
            out.append(f'scene {k}: "location" is a short lowercase id such as "baxter_lab"')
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
    if b['clips'] and (b['images'] < 22 or b['clips'] < 2):
        raise Wait('animation-enabled jobs need at least 22 pictures and two clips for opening screening; check Platform settings')
    max_art = b['images'] - 1                                  # one picture is the character sheet
    per_ch = max(3, min(14, max_art // 11))                    # ~11 chapters
    _status(ctx, f'writing the new script and planning {max_art} pictures')
    facts = '\n'.join(f"- {f['text']}" for f in ev['facts'])
    animation_plan = (
        f"Pick up to {b['clips']} decisive character-action beats across the video. Put their art keys and "
        "specific movement in the chapter action objects. Describe anticipation, visible body movement, and the "
        "result in the first 2–3 seconds. Keep the camera fixed and the whole head inside the frame. "
        "Do not spend a clip on camera motion, floating particles, or a static pose."
        if b['clips'] else "Leave the action objects empty; use the local pose sequence for movement."
    )
    pilot_plan = (
        "The opening begins with a connected sequence of character action, not a montage of stills. In the first "
        "chapter, plan seven to eight visually distinct setups in the first 20–30 seconds (approximately 55–80 "
        "spoken words). Put a concrete whole-body action in the first five seconds, an action/reaction around "
        "10 seconds, and the consequence as another visible character action in the final third. Use distinct art "
        "keys and exact cues. Brief at least two clip-worthy actions (three if the budget permits); each has "
        "a visible start, movement and result with at least one named cast member visible in the scene. Give each at least "
        "two seconds in the timeline and plan every setup to last at most 3.7 seconds. End a complete "
        "sentence between 20 and 30 seconds. In these beats, keep the frame locked and show the movement; "
        "light shifts, moving camera, mouths alone and particles are not character motion."
        if b['clips'] else ""
    )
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
   "art": ["A1", "A2", "A3"], "cues": {{"A1": "exact phrase in text", "A2": "next exact phrase", "A3": "next exact phrase"}}, "callouts": [{{"word": "a word from the text", "text": "SLAM WORD", "color": "#E3342F"}}],
   "action": {{}}, "long_labels": {{"A2": "APRIL 1962"}}}}],
 "art_plan": {{"cast": [{{"name": "REED", "look": "age, hair, face, build, clothes - an ORIGINAL design, no costume"}}],
   "scenes": {{"A1": {{"prompt": "what the picture shows, who is where, mood, light", "characters": ["REED"],
     "location": "baxter_lab"}}}}}}}}
{animation_plan}
{pilot_plan}
Long-video graphics: allow up to two concise verified labels per chapter for dates, people, places or issue numbers.
Place them only on the shot where the fact matters; never use them for narration subtitles.
Shorts use their own opening hooks and word-by-word captions. Follow the Hulk and Yinsen examples: immediate visual
stakes, clear faces and hands in the Short's vertical frame, and actions with a visible consequence.
Every art_plan picture is drawn LANDSCAPE 3:2 for the long video (Shorts crop from it): write each scene prompt as a
landscape composition and never call a shot "vertical" or "portrait-format". Give every scene a "location" id; all
pictures set in the same place share the same id, so the place (doors, walls, materials, light) stays the same.
Give action shots visibly different starting and ending states. Start a reveal with the thing still hidden.
Use original in-world props, documentary details and visual consequences rather than blank cards or generic backgrounds.
Describe books and other printed props through their illustrations, shapes and materials. Never request lettering
in an art prompt. Put verified on-screen text in the separate long-video graphics.
Never name a recognizable outfit or exact faceplate in a visual brief. Keep the story's names in the narration and use
independently designed figures or documentary objects for the art.
For every art key, provide a cue of 2–12 exact consecutive words from that chapter’s narration, unique in that chapter. Cues must follow art order and be separated enough for a shot. The picture must show the action or subject in that phrase, not a later event.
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
    d = _ask(prompt, lambda x: _script_problems(x, len(ev['facts']), max_art, require_cues=True, opening=bool(b['clips'])), model=ai.SONNET, effort='medium',
             timeout=55 * 60)
    plan = d.pop('art_plan')
    d['format_review_version'] = FORMAT_REVIEW_VERSION
    for chapter in d['chapters']:
        chapter.pop('measured_cues', None)
        chapter.pop('max_shot_seconds', None)
        chapter.pop('min_opening_shots', None)
        chapter['preserve_action_end'] = True
    if b['clips']:
        d['comic_pilot_version'] = comic_pilot.VERSION
        d['chapters'][0].update(measured_cues=True, max_shot_seconds=3.7, min_opening_shots=7)
    else:
        d.pop('comic_pilot_version', None)  # a generated response cannot enable an unapproved clip mode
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


def art(ctx: Ctx, *, opening_budget=None) -> str:
    """Every planned picture through Codex's image tool (the owner's ChatGPT plan); while Codex is at its usage limit,
    through ChatGPT in the browser (BrowserOS). Within the owner's budget. A refused or failed picture is reported; the
    chapter reuses its other pictures. Pictures already drawn are kept (a retry continues)."""
    _lib()
    import chatgpt_image as cg
    import codex_image as cx
    plan = read_json(ctx.dir / 'art_plan.json')
    sc = read_json(ctx.dir / 'script.json')
    limits = opening_budget if opening_budget is not None else _budget(ctx)
    budget = limits['images']
    concurrency = 1 if opening_budget is not None else limits.get('picture_concurrency', 4)
    receipt_lock = Lock()
    inbox, refs_dir = ctx.dir / 'art' / 'inbox', ctx.dir / 'art' / 'refs'
    for d in (inbox, refs_dir, ctx.dir / 'art' / 'raw'):
        d.mkdir(parents=True, exist_ok=True)
    styles = sorted(p for p in STYLE_REFS.glob('style-*.png') if p.is_file())
    style_prompt = (STYLE if styles else
                    STYLE_FROM_TEXT + ' Create the visual style from this written description.')
    receipts = read_json(ctx.dir / 'art_receipts.json') or {'pictures': {}}
    bulk = False                           # after the opening: a refused or unfinished picture is reworded, not held
    reworded_path = ctx.dir / 'art' / 'reworded.json'
    reworded = read_json(reworded_path) or {}

    # a request ChatGPT turned away (its daily limit, or "image generation failed") made no picture: not charged
    charged = sum(1 for f in (ctx.dir / 'art' / 'raw').glob('*.json') if _charged(read_json(f) or {}))

    def picture_progress(message):
        with receipt_lock:
            _status(ctx, message)

    codex_limit = Path(ctx.cfg.studio_dir) / CODEX_LIMIT

    def by_codex(key, text, refs):
        """The picture through Codex; None while Codex is at its usage limit (factory-wide, until the reset it gave,
        else an hour): the browser draws it instead."""
        if dt.datetime.now().isoformat() < str((read_json(codex_limit) or {}).get('until') or ''):
            return None
        ledger = Path(ctx.cfg.studio_dir) / 'comic_calls.jsonl'
        rec = cx.draw(ctx.dir, key, text, refs, ledger=ledger, progress=lambda m: picture_progress(f'{key}: {m}'))
        if not rec['limit']:
            return rec
        from studio.limits import parse_reset
        until = parse_reset(rec['error']) or dt.datetime.now() + dt.timedelta(hours=1)
        with receipt_lock:                   # parallel pictures can reach the limit at the same moment
            write_json(codex_limit, {'until': until.isoformat(timespec='seconds'), 'why': rec['error'][:300],
                                     'at': now_iso()})
        picture_progress(f'{key}: Codex is at its usage limit until {until:%H:%M} - the browser draws meanwhile')
        return None

    def one(key, text, refs):
        nonlocal charged
        if (inbox / f'{key}.png').is_file():
            return True
        try:
            offline = check_internet()           # the system checks the connection before every picture request
            if offline:
                raise Wait(f'paused before {key}: {offline}')
            rec = cx.recover_pending(ctx.dir, key, text) or cg.recover_pending(ctx.dir, key, text)
            if rec is None:
                with receipt_lock:
                    if charged >= budget:
                        receipts['pictures'][key] = {'ok': False, 'why': f'picture budget used ({budget})'}
                        return False
                    charged += 1  # reserve before opening a tab, even if another tab has not written its intent yet
                rec = by_codex(key, text, refs) or cg.draw(
                    ctx.dir, key, text, refs, ledger=Path(ctx.cfg.studio_dir) / 'comic_calls.jsonl',
                    progress=lambda message: picture_progress(f'{key}: {message}'),
                    **({'keep_chat': True} if opening_budget is not None else {}))
        except (ConnectionError, OSError) as exc:
            raise Wait(f'BrowserOS is not reachable ({str(exc)[:80]}) - open BrowserOS, signed in to chatgpt.com') from exc
        except RuntimeError as exc:
            if 'BrowserOS' in str(exc):
                raise Wait('BrowserOS could not check the previous picture; no new request was sent') from exc
            raise
        with receipt_lock:
            receipts['pictures'][key] = {'ok': bool(rec['images']), 'why': rec['error'][:200], 'chat': rec['chat'],
                                         'refused': bool(rec.get('refused')), 'failed': bool(rec.get('failed'))}
            write_json(ctx.dir / 'art_receipts.json', receipts)
        if rec.get('waiting'):
            raise Wait(f'Waiting for original picture {key}: {rec["error"] or "no finished image yet"}')
        if comic_pilot.enabled(sc) and not bulk and (rec.get('refused') or rec.get('recovery_checks')) and not rec['images']:
            raise Hold(f'Opening picture {key}: {rec["error"]}')
        if rec.get('failed') and _failing(ctx.dir):  # drawing keeps failing: rest, then try again
            raise LimitError('pictures', f'{FAILED_IN_A_ROW} pictures in a row failed to draw - drawing rests '
                             f'{FAILED_REST_MINUTES} minutes, then continues', dt.datetime.now()
                             + dt.timedelta(minutes=FAILED_REST_MINUTES))
        if rec.get('limit'):                     # ChatGPT's own daily limit: wait until it resets (its reply says when)
            raise LimitError('chatgpt', 'ChatGPT picture limit reached - drawing continues when it resets',
                             _limit_until(rec))
        return bool(rec['images'])

    cast = [c['name'] for c in plan['cast']]
    looks = '\n'.join(f"{c['name']}: {c['look']}" for c in plan['cast'])
    sheet_text = (f'Create an image. Generate exactly ONE image, landscape 3:2 (1536x1024). Do not ask questions.\n\n{style_prompt}\n\n'
                  f'Create ONE character reference sheet on a plain light-grey background: the characters side by side, '
                  f'LEFT TO RIGHT in exactly this order, each in its own equal-width column, full body front view with a '
                  f'head close-up above: {", ".join(cast)}. No text, no labels.\n{looks}')
    strips = None

    def ensure_sheet():
        nonlocal strips
        if strips is None:
            _status(ctx, 'drawing the character sheet')
            if not one('sheet', sheet_text, styles):
                raise Hold('the character sheet could not be drawn: ' + receipts['pictures']['sheet']['why'])
            strips = _sheet_strips(inbox / 'sheet.png', cast, refs_dir)
        return strips

    order = list(dict.fromkeys(k for c in sc['chapters'] for k in c['art']))
    places = {k: _location(plan['scenes'].get(k) or {}) for k in order}
    if not any(places.values()):           # a script written before scenes had a location id
        places = _locations(ctx, plan, order)
    anchors: dict[str, str] = {}           # location id -> the first picture of that place (the setting reference)
    for k in order:
        if places.get(k):
            anchors.setdefault(places[k], k)
    redraw = read_json(ctx.dir / 'art' / 'redraw.json') or {}
    corrections: dict[str, str] = {}       # likeness redraws in this run

    def anchor_of(key):
        a = anchors.get(places.get(key, ''))
        return a if a and a != key else None

    def previous_kept(key):
        """For a repaired picture: the kept shot just before it, so the new picture continues the same moment."""
        skip = set(redraw.get('keys') or [])
        before = order[:order.index(key)] if key in order else []
        return next((inbox / f'{k}.png' for k in reversed(before)
                     if k not in skip and (inbox / f'{k}.png').is_file()), None)

    def draw_scene(key):
        if (inbox / f'{key}.png').is_file():
            return True
        s = plan['scenes'][key]
        local_strips = ensure_sheet() if s.get('characters') else {}
        picture_progress(f'checking artwork request for {key}')
        names = [n for n in s.get('characters') or [] if n in local_strips]
        ref = _ref_for(names, local_strips, refs_dir, key)
        cast_line = ('CAST: match the attached CHARACTER REFERENCE exactly (faces, hair, build, clothes). Draw ONLY: '
                     + ', '.join(names) + '.' if names else 'No recurring characters in this picture.')
        extra, notes = [], []
        anchor = anchor_of(key)
        if anchor and (inbox / f'{anchor}.png').is_file():
            extra.append(inbox / f'{anchor}.png')
            notes.append('SETTING: the attached SETTING REFERENCE shows this same place. Keep its architecture, doors, '
                         "walls, materials and light, seen from this shot's angle; do not copy its people or poses.")
        fix = (redraw.get('notes') or {}).get(key)
        if fix:
            prev = previous_kept(key)
            if prev is not None and prev not in extra:
                extra.append(prev)
                notes.append('CONTINUITY: the attached PREVIOUS SHOT comes just before this picture. Where the story '
                             'stays in the same place, keep the same place, props, clothes and light.')
            notes.append(f'CORRECTION: an earlier version of this picture was rejected in review: {fix} Fix that. '
                         'Where this correction and the shot description below disagree (camera side, where a '
                         'character stands or starts), follow the correction. '
                         'The picture itself still has no text, labels or lettering.')
        if key in corrections:
            notes.append(f'CORRECTION: the previous attempt drew the cast wrongly ({corrections[key]}). Match the '
                         'CHARACTER REFERENCE exactly.')
        text = (f'Create an image. Generate exactly ONE image, landscape 3:2 (1536x1024). Do not ask questions.\n\n'
                f'{style_prompt}\n\n{cast_line}\n\n' + ''.join(n + '\n\n' for n in notes))
        brief = (reworded.get(key) or {}).get('prompt') or _brief(ctx.dir, key, s['prompt'])
        text_free = ('\n\nFINAL ART RULE: Ignore any request for visible text in the scene brief, correction or '
                     'references. Show book covers, pages, spines, tags and signs with illustrations or blank surfaces. '
                     'Do not draw titles, creator credits, issue numbers, labels or simulated writing.')
        if one(key, text + _landscape(brief) + text_free, styles + ([ref] if ref else []) + extra):
            return True
        failed = receipts['pictures'].get(key) or {}
        if not bulk or key in reworded or not (failed.get('refused') or failed.get('chat')):
            return False
        # A sent picture ChatGPT refused or never finished: the factory rewords it once and draws that (a new
        # request, never a resend of the uncertain one); if the reworded picture fails too, it is skipped.
        picture_progress(f'{key}: rewording the picture after ChatGPT gave no image ({failed.get("why", "")[:80]})')
        try:
            new = _reword(s['prompt'], failed.get('why') or '')
        except Exception as exc:             # noqa: BLE001 - a picture is skipped, never the whole video
            _status(ctx, f'{key}: rewording unavailable ({str(exc)[:120]}); picture skipped')
            return False
        with receipt_lock:
            reworded[key] = {'prompt': new, 'was': s['prompt'], 'why': str(failed.get('why') or '')[:200],
                             'at': now_iso()}
            write_json(reworded_path, reworded)
        return one(key, text + _landscape(new) + text_free, styles + ([ref] if ref else []) + extra)

    likeness_path = ctx.dir / 'art' / 'likeness.json'

    def verify(keys):
        """A character picture must show the cast as the sheet does; a clearly different person is redrawn once."""
        record = read_json(likeness_path) or {}
        todo = {k: _sha(inbox / f'{k}.png') for k in keys
                if (inbox / f'{k}.png').is_file() and (refs_dir / f'ref-{k}.png').is_file()
                and plan['scenes'][k].get('characters')}
        todo = {k: h for k, h in todo.items() if (record.get(k) or {}).get('sha') != h}
        if not todo:
            return False
        verdict: dict[str, dict] = {}
        batch = list(todo)
        for i in range(0, len(batch), 6):           # a few pictures per check keeps each answer small
            part = batch[i:i + 6]
            picture_progress(f'checking the cast in {len(part)} pictures against the character sheet')
            try:
                verdict.update(_likeness(ctx.dir, {k: plan['scenes'][k]['characters'] for k in part}))
            except Exception as exc:             # noqa: BLE001 - the check never blocks production; recorded
                _status(ctx, f'cast check unavailable ({str(exc)[:120]}); pictures kept unchecked')
                todo = {k: h for k, h in todo.items() if k in verdict}
                break
        for k, h in todo.items():
            v = verdict.get(k) or {}
            retried = bool((record.get(k) or {}).get('retried'))
            record[k] = {'sha': h, 'match': bool(v.get('match', True)), 'why': str(v.get('why') or '')[:300],
                         'retried': retried, 'at': now_iso()}
            if not record[k]['match'] and not retried:
                record[k]['retried'] = True
                _set_aside(ctx.dir, [k], 'likeness')
                corrections[k] = record[k]['why'] or 'a different person'
        write_json(likeness_path, record)
        redrawn = [k for k in todo if k in corrections and not (inbox / f'{k}.png').is_file()]
        for k in redrawn:
            picture_progress(f'{k}: redrawing because the cast did not match the character sheet')
            if draw_scene(k):
                record[k] = {**record[k], 'sha': _sha(inbox / f'{k}.png')}   # the one retry is kept as drawn
        write_json(likeness_path, record)
        return bool(redrawn)

    def draw_group(pending, required):
        if concurrency == 1:
            for key in pending:
                ok = draw_scene(key)
                verify([key])
                if not ok and required:
                    return False
            return True
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            for start in range(0, len(pending), concurrency):
                wave = pending[start:start + concurrency]
                picture_progress(f'checking {len(wave)} picture requests in parallel')
                futures = [pool.submit(draw_scene, key) for key in wave]
                # A wait, limit, or refusal drains only this already-started wave.
                saved = [future.result() for future in futures]
                verify(wave)
                if required and not all(saved):
                    return False
        return True

    def draw_many(keys, *, required=False):
        pending = [key for key in keys if not (inbox / f'{key}.png').is_file()]
        if pending and callable(getattr(ctx.cfg, 'on', None)) and ctx.cfg.on('picture_check'):
            _sharpen_briefs(ctx, sc, plan, pending)   # the brief meets the review standard before a picture is spent
        if any(plan['scenes'][key].get('characters') for key in pending):
            ensure_sheet()  # only one sheet and one set of cropped references, before any concurrent tabs
        # The first picture of each place is drawn before the pictures that use it as their setting reference.
        later = [k for k in pending if anchor_of(k) in pending]
        for group in ([k for k in pending if k not in later], later):
            if group and not draw_group(group, required):
                return
        verify(list(keys))                          # pictures drawn before this run are checked once too

    if comic_pilot.enabled(sc):
        clip_budget = opening_budget['clips'] if opening_budget is not None else _budget(ctx)['clips']
        while True:
            comic_pilot.screen(ctx.dir, sc, plan['scenes'], clip_budget=clip_budget, draw=draw_scene,
                               draw_many=lambda keys: draw_many(keys, required=True),
                               generate=_pilot_generator(ctx, clip_budget), progress=lambda note: _status(ctx, note))
            if opening_budget is not None or sc.get('format_review_version') != FORMAT_REVIEW_VERSION:
                break
            # The cast is checked before the review, also for pictures drawn earlier: the reviewer must never
            # take an off-model picture as the look the others should copy. A redraw means a new screening.
            shown = [t[0] for t in (read_json(ctx.dir / comic_pilot.REPORT) or {}).get('timeline') or []]
            if verify([k for k in shown if k in plan['scenes']]):
                continue
            try:
                _review_opening(ctx)
                break
            except Hold:
                if not _repair_opening(ctx):
                    raise
                redraw = read_json(ctx.dir / 'art' / 'redraw.json') or {}
    if opening_budget is not None:
        if not comic_pilot.enabled(sc) or not comic_pilot.valid_pass(ctx.dir, sc):
            raise Hold('No verified opening preview was produced')
        return comic_pilot.VIDEO
    ensure_sheet()
    bulk = True
    keys = list(dict.fromkeys(k for c in sc['chapters'] for k in c['art']))
    # Pictures never drawn come first (the video needs every one), then redraws the check left pending (the art
    # step stopped in between), worst flaw first - if the allowance runs out, the mildest flaws keep the old picture.
    pending_fix = (read_json(ctx.dir / 'art' / PICTURE_CHECK) or {}).get('pending') or {}
    redraws = [k for k in most_serious_first({k: str(v) for k, v in pending_fix.items() if k in keys})]
    draw_many([k for k in keys if k not in redraws] + redraws)
    opening = {t[0] for t in (read_json(ctx.dir / comic_pilot.REPORT) or {}).get('timeline') or []}
    check_on = callable(getattr(ctx.cfg, 'on', None)) and ctx.cfg.on('picture_check')
    fixes = _check_pictures(ctx, sc, plan, [k for k in keys if k not in opening and (inbox / f'{k}.png').is_file()]
                            ) if check_on else {}
    flagged: dict[str, str] = {}
    for _round in range(PICTURE_CHECK_TRIES):   # a redrawn picture is checked again (a redraw can repeat the flaw)
        if not fixes:
            break
        flagged.update(fixes)
        _set_aside(ctx.dir, list(fixes), 'picturecheck')
        redraw = read_json(ctx.dir / 'art' / 'redraw.json') or {}
        redraw['keys'] = sorted(set(redraw.get('keys') or []) | set(fixes))
        redraw['notes'] = {**(redraw.get('notes') or {}), **fixes}
        write_json(ctx.dir / 'art' / 'redraw.json', redraw)
        _status(ctx, f"picture check: redrawing {', '.join(fixes)}")
        draw_many(most_serious_first(fixes))   # a short allowance goes to the worst flaws
        done = read_json(ctx.dir / 'art' / PICTURE_CHECK) or {}
        done['pending'] = {k: v for k, v in fixes.items() if not (inbox / f'{k}.png').is_file()}
        write_json(ctx.dir / 'art' / PICTURE_CHECK, done)
        fixes = _check_pictures(ctx, sc, plan, [k for k in fixes if (inbox / f'{k}.png').is_file()])
    restored = []
    for k in keys:                   # a picture set aside for a redraw that could not be made keeps its old version
        if not (inbox / f'{k}.png').is_file() and str((receipts['pictures'].get(k) or {}).get('why') or '').startswith(
                'picture budget used'):
            old = sorted((ctx.dir / 'art' / 'replaced').glob(f'{k}-*-{k}.png'))
            if old:
                shutil.copy2(old[-1], inbox / f'{k}.png')
                restored.append(k)
                _status(ctx, f'{k}: no picture budget left for the redraw - the earlier version is used again')
    known_bad = [k for k in restored if k in flagged]
    if known_bad:                    # never render a cut with pictures the check already found wrong: the review fails
        done = read_json(ctx.dir / 'art' / PICTURE_CHECK) or {}
        done['pending'] = {**(done.get('pending') or {}), **{k: flagged[k] for k in known_bad}}
        write_json(ctx.dir / 'art' / PICTURE_CHECK, done)
        b = _budget(ctx)['images']
        raise Hold(f"{len(known_bad)} picture(s) the picture check found wrong could not be redrawn - the picture "
                   f"allowance is used up ({b}): {', '.join(known_bad[:12])}. Give this video more pictures, then "
                   'retry the art stage (they are redrawn first)')
    unfixed = (read_json(ctx.dir / 'art' / PICTURE_CHECK) or {}).get('unfixed') or []
    if unfixed:                      # said plainly in the log and on the dashboard: the review will likely name them
        _status(ctx, f"picture check: {len(unfixed)} picture(s) still wrong after {PICTURE_CHECK_TRIES} redraws: "
                     f"{', '.join(unfixed[:12])}")
    missing = [k for k in keys if not (inbox / f'{k}.png').is_file()]
    unsent = [k for k in missing if BROWSER_DOWN.search(str((receipts['pictures'].get(k) or {}).get('why') or ''))
              and not (receipts['pictures'].get(k) or {}).get('chat')]
    failed = [k for k in missing if (receipts['pictures'].get(k) or {}).get('failed')
              and _failures(ctx.dir, k) < FAILED_PER_PICTURE]
    if failed:                       # no picture was made (not charged): draw them again
        raise Wait(f"Failed to draw {len(failed)} picture(s) ({', '.join(failed[:8])}) - drawing them again")
    if unsent:                       # never sent (the browser could not be reached): try again later, never carry on
        raise Wait(f"paused: ChatGPT/the browser could not be reached for {len(unsent)} picture(s) "
                   f"({', '.join(unsent[:8])}); nothing was sent - drawing continues by itself when it is back")
    for c in sc['chapters']:
        if all(k in missing for k in c['art']):
            raise Hold(f"chapter {c['id']} has no picture ({', '.join(c['art'])} failed) - raise the budget or edit "
                       'the script, then retry the art stage')
    receipts.update(drawn=len(keys) - len(missing), missing=missing, budget=budget, at=now_iso())
    write_json(ctx.dir / 'art_receipts.json', receipts)
    _tidy_chats(ctx)
    return f"{len(keys) - len(missing)}/{len(keys)} pictures" + (f"; missing {', '.join(missing)}" if missing else '')


# ------------------------------------------------------------------ animate
def _comic_actions(sc: dict, keys: list[str]) -> dict[str, str]:
    """Only safe keys present in that chapter may attach an existing episode illustration."""
    valid = set(keys)
    result = {}
    for chapter in sc['chapters']:
        actions = chapter.get('action')
        if not isinstance(actions, dict):
            continue
        for key, brief in actions.items():
            if (isinstance(key, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,32}', key)
                    and key in valid and key in chapter['art'] and isinstance(brief, str) and brief.strip()):
                result.setdefault(key, brief.strip()[:500])
    return result


def _local_clip(folder: Path, key: str, why: str) -> Path | None:
    """The owner's rule: when Codex makes no clip, the shot gets a local 2.5D move of its picture instead (no AI call).
    Recorded in animation-test/local-<key>.json so the pilot and the review know it is not a character-action clip."""
    import motion25d
    work = folder / 'animation-test'
    out = work / 'mp4' / f'{key}.mp4'
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        motion25d.render_shot(folder / 'art' / 'inbox' / f'{key}.png', out, 1620, 1080, 90, 30, frame='wide',
                              move='in', cache=folder / 'art' / 'layers')
    except Exception:                            # noqa: BLE001 - no stand-in: the pilot reports the Codex reason
        out.unlink(missing_ok=True)
        return None
    write_json(work / f'local-{key}.json', {'key': key, 'method': 'local 2.5D', 'codex': why, 'at': now_iso()})
    return out


def _pilot_generator(ctx, budget):
    """Use the normal Codex quota ledger and persistent per-picture attempt debits. When Codex returns no clip, the
    shot gets a local 2.5D move instead (owner rule); it comes back with a note saying so."""
    work = ctx.dir / 'animation-test'

    def generate(key, action):
        path = work / 'mp4' / f'{key}.mp4'
        marker = read_json(work / f'local-{key}.json')
        if path.is_file() and path.resolve().is_relative_to(work.resolve()):
            return path, (f"local 2.5D move (Codex: {marker.get('codex', '')})" if marker else '')
        route, why = codex(key, action)
        if route is not None:
            return route, ''
        local = _local_clip(ctx.dir, key, why)
        return (local, f'local 2.5D move (Codex: {why})') if local is not None else (None, why)

    attempts_path = work / 'factory_attempts.json'
    provider_unavailable = ''

    def codex(key, action):
        nonlocal provider_unavailable
        import codex_animate as ca
        path = work / 'mp4' / f'{key}.mp4'
        if provider_unavailable:
            return None, provider_unavailable
        attempts = set(read_json(attempts_path) or [])
        if key in attempts:
            return None, 'this action already used its recorded attempt and returned no clip'
        if len(attempts) >= budget:
            return None, 'the authorized job clip budget was used'
        attempts.add(key)
        write_json(attempts_path, sorted(attempts))
        try:
            rec = ca.animate(ctx.dir, key, action, 'hold', landscape=True,
                             ledger=Path(ctx.cfg.studio_dir) / 'comic_calls.jsonl')
        except (OSError, subprocess.SubprocessError):
            provider_unavailable = 'Codex or clip conversion is unavailable'
            return None, provider_unavailable
        if rec.get('limit'):
            provider_unavailable = 'Codex usage limit reached'
            return None, provider_unavailable
        if not rec.get('files') or not path.is_file():
            provider_unavailable = 'Codex returned no finished clip'
            return None, provider_unavailable
        return path, ''

    return generate


def _clip_usable(path: Path) -> bool:
    """Require a decoded, changing clip (motion QA and editorial review remain separate)."""
    if not path.is_file():
        return False
    try:
        p = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '1', '-i', str(path),
                            '-an', '-t', '2.6', '-vf', 'fps=5,scale=96:54,format=gray',
                            '-threads', '1', '-f', 'rawvideo', '-'],
                           capture_output=True, timeout=22, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    n = 96 * 54
    frames = [p.stdout[i:i + n] for i in range(0, len(p.stdout), n) if len(p.stdout[i:i+n]) == n]
    if len(frames) < 9:
        return False
    baseline = frames[0]
    return any(sum(abs(a - b) >= 11 for a, b in zip(baseline, frame)) > n * .022 for frame in frames[2:])


def animate(ctx: Ctx) -> str:
    """Prepare local depth for every picture; optionally animate selected action beats via Codex."""
    _lib()
    import motion25d
    sc = read_json(ctx.dir / 'script.json')
    if not comic_pilot.valid_pass(ctx.dir, sc):
        raise Hold('Opening pilot proof is missing or stale; rerun art before preparing the full video')
    keys = list(dict.fromkeys(k for c in sc['chapters'] for k in c['art']
                              if (ctx.dir / 'art' / 'inbox' / f'{k}.png').is_file()))
    layered = 0
    for i, key in enumerate(keys):                 # cut-outs prepared once here, so the render only moves them
        _status(ctx, f'preparing depth layers {i + 1} of {len(keys)} ({key})')
        _, fg, _, _ = motion25d.layers(ctx.dir / 'art' / 'inbox' / f'{key}.png', ctx.dir / 'art' / 'layers')
        layered += fg is not None
    budget = max(0, min(20, _budget(ctx)['clips'])) if ctx.cfg is not None else 0
    clips, rejected = [], {}
    pilot_report = (read_json(ctx.dir / comic_pilot.REPORT) or {}) if comic_pilot.enabled(sc) else {}
    approved = pilot_report.get('approved_action_keys') or []
    if approved:
        if budget < len(approved):
            raise Hold('The current clip budget is smaller than the approved opening pilot; restore that budget before rendering')
        clips.extend(approved)
    if budget:
        import codex_animate as ca
        work = ctx.dir / 'animation-test'
        actions = _comic_actions(sc, keys)
        # A persistent debit before a paid-in-quota call prevents retrying a stopped worker past the cap.
        attempts_path = work / 'factory_attempts.json'
        attempts = set(read_json(attempts_path) or [])
        pilot_rejected = {key for key, rec in (pilot_report.get('motion') or {}).items() if not rec.get('accepted')}
        for key, action in actions.items():
            if key in clips:
                continue
            if key in pilot_rejected:
                rejected[key] = 'failed the opening pilot motion gate'
                continue
            path = work / 'mp4' / f'{key}.mp4'
            if _clip_usable(path):
                if len(clips) < budget:
                    clips.append(key)
                continue
            if key in attempts:
                rejected[key] = 'previous attempt did not produce a usable clip'
                continue
            if len(attempts) >= budget or len(clips) >= budget:
                break
            _status(ctx, f'animating action {key} with Codex ({len(attempts) + 1}/{budget})')
            work.mkdir(parents=True, exist_ok=True)
            attempts.add(key)
            write_json(attempts_path, sorted(attempts))
            try:
                rec = ca.animate(ctx.dir, key, action, 'hold', landscape=True,
                                 ledger=Path(ctx.cfg.studio_dir) / 'comic_calls.jsonl')
            except (OSError, subprocess.SubprocessError):
                rejected[key] = 'Codex or clip conversion failed'
                break
            if rec.get('limit'):
                rejected[key] = 'Codex usage limit; remaining pictures use local motion'
                break
            if rec.get('files') and _clip_usable(path):
                clips.append(key)
            else:
                rejected[key] = 'no usable moving clip returned'
                if not rec.get('files'):
                    break  # fail soft without burning successive requests when the provider is unavailable
    write_json(ctx.dir / 'animation.json', {'clips': clips, 'local_motion': [k for k in keys if k not in clips],
                                            'layered': layered, 'budget': budget, 'rejected': rejected,
                                            'method': ('Codex action clips + local 2.5D' if clips
                                                       else '2.5D camera + pose sequences (no Codex)'),
                                            'at': now_iso()})
    return (f'{len(clips)} accepted Codex action clips; ' if budget else '') + (
        f'{len(keys)} pictures ready for motion ({layered} with a separate figure layer)')


# ------------------------------------------------------------------ voice
def voice(ctx: Ctx) -> str:
    _lib()
    import longform
    _status(ctx, 'recording the narration')
    sc = longform.load(ctx.dir)
    reuse = comic_pilot.copy_voice(ctx.dir, sc)
    if reuse:
        longform.narrate(ctx.dir, skip_chapters=reuse)
    else:
        longform.narrate(ctx.dir)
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
                                                'provider': 'codex' if r.get('host') == 'codex-image' else 'chatgpt',
                                                'prompt_sha256': r.get('prompt_sha256', '')}
    assets = []
    for k in keys:
        p = art_dir / f'{k}.png'
        if not p.is_file():
            continue
        r = receipts.get(k, {})
        assets.append({'file': f'art/inbox/{k}.png', 'sha256': _sha(p), 'provider': r.get('provider', 'chatgpt'),
                       'media_kind': 'illustration',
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
    current_script = longform.load(ctx.dir)
    if not comic_pilot.valid_pass(ctx.dir, current_script):
        raise Hold('Opening pilot proof is missing or stale; rerun art before any full production render')
    if comic_pilot.enabled(current_script):
        pilot_report = read_json(ctx.dir / comic_pilot.REPORT) or {}
        approved = set(pilot_report.get('approved_action_keys') or [])
        assembly = set((read_json(ctx.dir / 'animation.json') or {}).get('clips') or [])
        if len(approved) < 2 or not approved <= assembly:
            raise Hold('The full video has not inherited all approved opening action clips; rerun animate')
        if not comic_pilot.voice_matches(ctx.dir, current_script):
            raise Hold('The full video has not inherited the exact approved opening narration; rerun voice')
    _status(ctx, 'clearing this video\'s ChatGPT chats')
    _tidy_chats(ctx)
    _status(ctx, 'rendering the long video only; Shorts wait for creative review')
    stage = (read_json(ctx.dir / 'state.json') or {}).get('stages', {}).get('render', {})
    def report(event):
        write_json(ctx.dir / 'reports' / 'render_progress.json',
                   {**event, 'started': stage.get('started'), 'at': now_iso()})
    try:
        report({'phase': 'start'})
    except OSError:
        pass
    longform.render(ctx.dir, include_shorts=False, progress=report)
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
    return f"{qc['duration'] / 60:.1f} min, {qc['integrated_lufs']} LUFS, {len(shots['chapters'])} Shorts deferred"


# ------------------------------------------------------------------ review
def _frames(video: Path, out: Path, every: float, max_n: int = 36,
            timestamps: dict[Path, str] | None = None, at: list[float] | None = None) -> list[Path]:
    """Frames of the export: at the given times (at most max_n, evenly thinned), else evenly every `every` s."""
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob('f*.jpg'):
        old.unlink(missing_ok=True)
    if at:
        step = max(1.0, len(at) / max_n)
        times = [at[int(i * step)] for i in range(min(max_n, len(at)))]
    else:
        dur = measure(video)['duration']
        n = max(1, min(max_n, int(dur / every)))
        times = [(i + 0.5) * dur / n for i in range(n)]
    files = []
    for i, sec in enumerate(times):
        t = f'{sec:.2f}'
        f = out / f'f{i:03d}.jpg'
        f.unlink(missing_ok=True)
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', t, '-i', str(video), '-frames:v', '1',
                        '-vf', 'scale=480:-1', str(f)], check=False)
        if f.is_file():
            files.append(f)
            if timestamps is not None:
                timestamps[f] = t
    return files


def _set_aside(folder: Path, keys: list[str], reason: str) -> None:
    """Move pictures (and any clip made from them) to art/replaced/ so they are drawn again; nothing is deleted."""
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    out = folder / 'art' / 'replaced'
    out.mkdir(parents=True, exist_ok=True)
    anim = folder / 'animation-test'
    for k in keys:
        for src in (folder / 'art' / 'inbox' / f'{k}.png', anim / f'{k}.gif', anim / 'mp4' / f'{k}.mp4',
                    anim / f'receipt-{k}.json', anim / f'local-{k}.json'):
            if src.is_file():
                shutil.move(str(src), str(out / f'{k}-{reason}-{stamp}-{src.name}'))
    attempts_path = anim / 'factory_attempts.json'
    attempts = read_json(attempts_path)
    if isinstance(attempts, list) and set(attempts) & set(keys):
        write_json(attempts_path, sorted(set(attempts) - set(keys)))   # a new picture needs its own clip


PICTURE_CHECK = 'picture_check.json'
PICTURE_CHECK_BATCH = 12
PICTURE_CHECK_TRIES = 2                      # check rounds per art step; a picture is redrawn at most twice
PICTURE_CHECK_RULE = 2      # 2: a redraw is judged against the instruction it was drawn from (5 Dec 2026)
CORRECTION = re.compile(r'CORRECTION: an earlier version of this picture was rejected in review: (.+?) Fix that\. ',
                        re.S)


def _sentence_for(sc: dict, key: str) -> str:
    """The narration sentence a picture illustrates (its cue's sentence), else its chapter's title."""
    for ch in sc.get('chapters') or []:
        if key in (ch.get('art') or []):
            cue = str((ch.get('cues') or {}).get(key) or '').lower()
            for sent in re.split(r'(?<=[.!?])\s+', ch.get('text') or ''):
                if cue and cue in sent.lower():
                    return sent.strip()
            return str(ch.get('title') or '')
    return ''


SHARPENED = 'sharpened.json'
SHARPEN_BATCH = 20
# the standard every picture is held to - the same words for the brief check, the picture check and the review
PICTURE_STANDARD = (
    '(1) TEXT - no readable lettering anywhere: words, names, titles, dates, numbers, signs, bylines or fake '
    'handwriting (the video adds its own text graphics); (2) MISMATCH - a viewer must connect the picture with its '
    'sentence (right person, action and object); (3) UNCLEAR - the picture shows the specific change or event the '
    'sentence states (a power draining away, a transformation, an injury, who is reacting), not a neutral pose of the '
    'character, and the people the sentence names are recognisable.')


def _brief(folder: Path, key: str, prompt: str) -> str:
    """The scene brief to draw: the sharpened one when the brief check rewrote it."""
    return str(((read_json(folder / 'art' / SHARPENED) or {}).get(key) or {}).get('prompt') or prompt)


def _sharpen_briefs(ctx: Ctx, sc: dict, plan: dict, keys: list[str]) -> None:
    """Before any picture is drawn, an AI reads each scene brief with its sentence against PICTURE_STANDARD and rewrites
    the weak ones: a brief that invites lettering (a book, comic, tag or file box as the subject), one that shows a
    neutral pose instead of the sentence's event, or one that does not name who must be recognisable. Costs no
    picture; a redraw note (the review's or the picture check's) is folded into the new brief. An unavailable checker
    pauses the art step (no picture is drawn from an unchecked brief)."""
    path = ctx.dir / 'art' / SHARPENED
    done = read_json(path) or {}
    notes = (read_json(ctx.dir / 'art' / 'redraw.json') or {}).get('notes') or {}

    def src(k: str) -> str:
        return str((plan['scenes'].get(k) or {}).get('prompt') or '')

    def sig(k: str) -> str:
        return hashlib.sha256((src(k) + '|' + str(notes.get(k) or '')).encode()).hexdigest()[:16]
    todo = [k for k in keys if k in plan['scenes'] and (done.get(k) or {}).get('sig') != sig(k)]
    for i in range(0, len(todo), SHARPEN_BATCH):
        batch = todo[i:i + SHARPEN_BATCH]
        _status(ctx, f'checking picture briefs: {i + len(batch)}/{len(todo)}')
        lines = '\n'.join(f'- {k}: narration: "{_sentence_for(sc, k)[:240]}"; brief: "{src(k)[:500]}"'
                          + (f'; rejected before: "{str(notes[k])[:300]}"' if notes.get(k) else '') for k in batch)

        def problems(answer, batch=batch):
            if (not isinstance(answer, dict) or set(answer) != set(batch)
                    or any(not isinstance(v, dict) or not isinstance(v.get('ok'), bool)
                           or (not v['ok'] and not str(v.get('prompt') or '').strip()) for v in answer.values())):
                return [f'answer every key {batch} with {{"ok": true|false, "prompt": "...", "why": "..."}}']
            return []
        try:
            answer = _ask(
                'You prepare illustration briefs for a narrated YouTube video. A final reviewer will hold the video if a '
                'picture breaks this standard: ' + PICTURE_STANDARD + ' Read each brief with the sentence it '
                'illustrates. ok=true only if a picture drawn from this brief alone will meet the standard. Otherwise '
                'rewrite the brief (same characters, place and landscape framing) so it does: show the sentence\'s '
                'event itself; draw a story moment instead of a printed object where a book, comic, tag, file or sign '
                'would be the subject (an object may appear only with blank or illustrated surfaces); say which '
                'character does what and how the change is visible. Where a brief was rejected before, the new brief '
                'fixes that rejection.\n' + lines + '\nReturn JSON {"<key>": {"ok": true|false, "prompt": "the new '
                'brief for ok=false, one paragraph", "why": "short reason"}}.',
                problems, model=ai_model(), effort='low', timeout=15 * 60)
        except Exception as exc:                 # noqa: BLE001 - never spend pictures on unchecked briefs
            _status(ctx, f'brief check unavailable ({str(exc)[:120]}); paused until the AI answers again')
            raise Wait(f'paused: the picture brief check is unavailable ({str(exc)[:160]}) - no picture is drawn '
                       'from an unchecked brief; continues by itself when Claude or Codex answers again') from exc
        done = read_json(path) or {}
        for k in batch:
            res = answer[k]
            done[k] = {'sig': sig(k), 'ok': res['ok'], 'why': str(res.get('why') or '')[:300], 'at': now_iso(),
                       **({'prompt': str(res['prompt']).strip()[:1500]} if not res['ok'] else {})}
        write_json(path, done)


SEVERITY = {'text': 0, 'mismatch': 1, 'unclear': 2}   # lettering and wrong scenes fail a review; unclear costs a point


def most_serious_first(fixes: dict[str, str]) -> list[str]:
    """Redraw order when pictures may run out: drawn-in text, then a picture that shows the wrong thing, then an
    unclear beat; story order within each kind. A note of unknown kind counts as serious."""
    order = list(fixes)
    return sorted(order, key=lambda k: (SEVERITY.get(fixes[k].split(':', 1)[0].strip().lower(), 0), order.index(k)))


def _drawn_from(folder: Path, key: str, sha: str) -> str:
    """The correction the current picture was drawn to carry out (from its own request), or '' for a first drawing."""
    for f in sorted((folder / 'art' / 'raw').glob(f'*-{key}.json'), reverse=True):
        rec = read_json(f) or {}
        if any(img.get('sha256') == sha for img in rec.get('images') or []):
            prompt = f.with_name(f'{f.stem}.prompt.txt')
            found = CORRECTION.search(prompt.read_text()) if prompt.is_file() else None
            return found.group(1).strip() if found else ''
    return ''


def _check_pictures(ctx: Ctx, sc: dict, plan: dict, keys: list[str]) -> dict[str, str]:
    """Every drawn picture is looked at once, right after drawing (the final review only samples ~36 frames, so it
    found flaws a few at a time): drawn-in lettering, a picture that does not show its sentence, or a beat that does
    not read. Returns {key: redraw note} for pictures to redraw - each key at most PICTURE_CHECK_TRIES times. A picture
    is checked again only when it changed. An unavailable checker stops the art step for a later retry."""
    path = ctx.dir / 'art' / PICTURE_CHECK
    state = read_json(path) or {}
    seen, redrawn = state.get('checked') or {}, set(state.get('redrawn') or [])
    tries: dict[str, int] = {**{k: 1 for k in redrawn}, **(state.get('tries') or {})}
    unfixed = set(state.get('unfixed') or [])
    inbox = ctx.dir / 'art' / 'inbox'
    if state.get('rule') != PICTURE_CHECK_RULE:  # redraws judged by an older rule are judged again (no picture spent)
        for k in set(state.get('pending') or {}) | unfixed:
            if k in seen and _drawn_from(ctx.dir, k, seen[k]):
                seen.pop(k)
    todo = [k for k in keys if seen.get(k) != _sha(inbox / f'{k}.png')]
    # flagged earlier but not yet redrawn (the art step stopped in between): still to redraw
    fixes: dict[str, str] = {k: v for k, v in (state.get('pending') or {}).items() if k in keys and isinstance(v, str)}
    for i in range(0, len(todo), PICTURE_CHECK_BATCH):
        batch = todo[i:i + PICTURE_CHECK_BATCH]
        _status(ctx, f'picture check: {i + len(batch)}/{len(todo)} pictures')
        drawn_from = {k: _drawn_from(ctx.dir, k, _sha(inbox / f'{k}.png')) for k in batch}
        lines = '\n'.join(f'- {k}: picture {inbox / f"{k}.png"}; narration: "{_sentence_for(sc, k)[:240]}"; planned shot: '
                          f'"{_brief(ctx.dir, k, str((plan["scenes"].get(k) or {}).get("prompt") or ""))[:240]}"'
                          + (f'; REDRAWN to carry out: "{drawn_from[k][:400]}"' if drawn_from[k] else '') for k in batch)

        def problems(answer, batch=batch):
            if (not isinstance(answer, dict) or set(answer) != set(batch)
                    or any(not isinstance(v, dict) or not isinstance(v.get('ok'), bool) for v in answer.values())):
                return [f'answer every key {batch} with {{"ok": true|false, "problem": "...", "fix": "..."}}']
            return []
        try:
            answer = _ask(
                'Read every image below. Each is one illustration of a narrated YouTube video, with the sentence it '
                'illustrates. Mark ok=false when it breaks this standard: ' + PICTURE_STANDARD + ' Judge as strictly '
                'as a final reviewer who holds the video for misleading imagery. Style, small details and camera angle '
                'are fine. A picture marked REDRAWN was drawn to carry out that instruction: judge it against it - '
                'ok=true when it does what the instruction asked, shows its narration and has no lettering; never '
                'reject it only because you would now picture the scene differently.\n' + lines + '\nReturn JSON '
                '{"<key>": {"ok": true|false, "problem": "text|mismatch|unclear or empty", "fix": "for ok=false: one '
                'sentence telling the illustrator what to draw instead, keeping the same story beat and no lettering"}}.',
                problems, model=ai_model(), effort='low', tools=('Read',), tools_required=True, timeout=15 * 60)
        except Exception as exc:                 # noqa: BLE001 - never render unchecked pictures; checks done are kept
            _status(ctx, f'picture check unavailable ({str(exc)[:120]}); paused until the AI answers again')
            raise Wait(f'paused: the picture check is unavailable ({str(exc)[:160]}) - continues by itself when '
                       'Claude or Codex answers again (pictures already checked are kept)') from exc
        for k in batch:
            res = answer[k]
            seen[k] = _sha(inbox / f'{k}.png')
            unfixed.discard(k)
            if res['ok']:
                fixes.pop(k, None)               # flagged earlier but right now: nothing left to redraw
            elif tries.get(k, 0) < PICTURE_CHECK_TRIES and str(res.get('fix') or '').strip():
                fixes[k] = f"{res.get('problem') or 'problem'}: {str(res['fix']).strip()[:400]}"
                redrawn.add(k)
                tries[k] = tries.get(k, 0) + 1
            else:                                # redrawn as often as allowed and still wrong: shown, never hidden
                unfixed.add(k)
        write_json(path, {'rule': PICTURE_CHECK_RULE, 'checked': seen, 'redrawn': sorted(redrawn), 'tries': tries,
                          'pending': fixes, 'unfixed': sorted(unfixed),
                          'last': {**(state.get('last') or {}), **{k: answer[k] for k in batch}}, 'at': now_iso()})
        state = read_json(path) or {}
    return fixes


def ai_model() -> str:
    from studio.pro import ai
    return ai.SONNET


def _likeness(folder: Path, cast: dict[str, list[str]]) -> dict[str, dict]:
    """AI check: does each picture show its named characters as the character sheet does? {key: {match, why}}"""
    from studio.pro import ai
    lines = '\n'.join(f"- {k}: picture {folder / 'art' / 'inbox' / f'{k}.png'}; reference "
                      f"{folder / 'art' / 'refs' / f'ref-{k}.png'} (left to right: {', '.join(names)})"
                      for k, names in cast.items())

    def problems(answer):
        if (not isinstance(answer, dict) or set(answer) != set(cast)
                or any(not isinstance(v, dict) or not isinstance(v.get('match'), bool) for v in answer.values())):
            return [f'answer every key {sorted(cast)} with {{"match": true|false, "why": "..."}}']
        return []

    return _ask('Read every image below. For each picture, compare the people drawn with its CHARACTER REFERENCE '
                '(a strip per character, in the order given):\n' + lines + '\nAnswer match=false only when a named '
                'character is clearly a different person: another face, skin, hair, age, glasses or clothes than the '
                'reference. A new pose, angle, expression, light, or a mask the story calls for is fine. Return JSON '
                '{"<key>": {"match": true|false, "why": "what differs, or empty"}}.',
                problems, model=ai.SONNET, effort='low', tools=('Read',), tools_required=True, timeout=15 * 60)


def _locations(ctx: Ctx, plan: dict, order: list[str]) -> dict[str, str]:
    """For a script written without scene location ids: one text-only AI call names the place of every picture, saved
    in art/locations.json (the script and picture plan stay unchanged). Pictures of the same place then share a setting
    reference. A failed call never blocks art: the pictures are drawn without one."""
    path = ctx.dir / 'art' / 'locations.json'
    saved = (read_json(path) or {}).get('places') or {}
    if saved and set(saved) >= set(order):
        return saved
    try:
        places = _name_places(plan, order)
    except Exception as exc:                     # noqa: BLE001 - recorded; art goes on without setting references
        _status(ctx, f'location ids unavailable ({str(exc)[:120]}); pictures drawn without setting references')
        return {}
    if places:
        write_json(path, {'places': places, 'at': now_iso()})
    return places


def _name_places(plan: dict, order: list[str]) -> dict[str, str]:
    """AI: {art key: location id}, the same id for pictures of the same physical place."""
    from studio.pro import ai
    shots = '\n'.join(f"- {k}: {str((plan['scenes'].get(k) or {}).get('prompt') or '')[:220]}" for k in order)

    def problems(answer):
        if (not isinstance(answer, dict) or set(answer) != set(order)
                or any(not isinstance(v, str) or not _LOCATION_ID.fullmatch(v.strip().lower()) for v in answer.values())):
            return [f'answer every key ({len(order)} keys, {order[0]}...) with a location id '
                    '(lowercase letters, digits, - or _)']
        return []

    answer = _ask('These are the pictures of an illustrated video, in story order (art key: picture brief):\n'
                  + shots + '\nGive every picture a location id naming the physical place it shows, for example '
                  '"lab_entrance" or "workshop_aisle". Pictures of the same place (one doorway, one room, one street) '
                  'share the same id, even when seen from inside and outside or in other chapters; inserts such as a '
                  'map, document or close-up object get their own id. Return JSON {"<key>": "<location id>"}.',
                  problems, model=ai.SONNET, effort='low', timeout=10 * 60)
    return {k: answer[k].strip().lower() for k in order}


def _reword(prompt: str, why: str) -> str:
    """AI: the same picture brief, described without anything that makes ChatGPT refuse (owner rule: the factory
    fixes a refused picture by itself)."""
    from studio.pro import ai

    def problems(answer):
        new = answer.get('prompt') if isinstance(answer, dict) else None
        if not isinstance(new, str) or not 20 <= len(new.strip()) <= 600:
            return ['return {"prompt": "..."} with the reworded brief (20-600 characters)']
        if new.strip() == prompt.strip():
            return ['the reworded brief must differ from the original']
        return []

    answer = _ask('ChatGPT gave no image for this picture brief of an illustrated video'
                  + (f' (it said: {why[:200]})' if why else '') + f':\n{prompt}\n'
                  'Rewrite the brief so it shows the same story moment, but with no names of existing comic, film or '
                  'game characters, teams, titles, brands or logos other than the video\'s own lead character, and no '
                  'feature that copies a famous costume. Describe people by look and role instead (for example "an '
                  'armoured rival"). Keep the camera, place and props. Return JSON {"prompt": "..."}.',
                  problems, model=ai.SONNET, effort='low', timeout=10 * 60)
    return answer['prompt'].strip()


def _repair_opening(ctx: Ctx) -> bool:
    """After an opening review hold: set aside the pictures the reviewer named, with its reasons as the redraw notes.
    Returns False when there is nothing to redraw or FIX_ROUNDS repairs were already made (the owner decides)."""
    review = read_json(ctx.dir / 'reports' / 'opening_creative_review.json') or {}
    shots = [t[0] for t in (read_json(ctx.dir / comic_pilot.REPORT) or {}).get('timeline') or []]
    fixes = {f['key']: str(f['why']).strip()[:400] for f in review.get('fixes') or []
             if isinstance(f, dict) and f.get('key') in shots and str(f.get('why') or '').strip()}
    path = ctx.dir / 'art' / 'redraw.json'
    state = read_json(path) or {}
    rounds = int(state.get('rounds') or 0)
    if not fixes or rounds >= FIX_ROUNDS:
        return False
    _set_aside(ctx.dir, list(fixes), f'review{rounds + 1}')
    history = (state.get('history') or []) + [{'round': rounds + 1, 'fixes': fixes,
                                               'findings': review.get('findings') or [], 'at': now_iso()}]
    write_json(path, {'keys': list(fixes), 'notes': fixes, 'rounds': rounds + 1, 'history': history})
    _status(ctx, f"opening repair {rounds + 1}/{FIX_ROUNDS}: redrawing {', '.join(fixes)} from the review's findings")
    return True


def _review_opening(ctx):
    """Hold bulk art unless the exact screened long-format opening passes a creative review. A hold names the
    pictures to redraw (fixes), so the art step can repair the opening itself (_repair_opening)."""
    from studio.pro import ai

    video = ctx.dir / comic_pilot.VIDEO
    digest = _sha(video)
    report = ctx.dir / 'reports' / 'opening_creative_review.json'
    result = read_json(report) or {}
    if result.get('video_sha256') != digest or result.get('version') != OPENING_REVIEW_VERSION:
        _status(ctx, 'checking the opening story and action before bulk artwork')
        frames = _frames(video, ctx.dir / 'reports' / 'opening-review-frames', every=.75)
        if len(frames) < 5:
            raise Hold('Opening creative review needs readable frame samples')
        scenes = (read_json(ctx.dir / 'art_plan.json') or {}).get('scenes') or {}
        timeline = (read_json(ctx.dir / comic_pilot.REPORT) or {}).get('timeline') or []
        keys = {t[0] for t in timeline}
        moving = {k for k, rec in ((read_json(ctx.dir / comic_pilot.REPORT) or {}).get('motion') or {}).items()
                  if isinstance(rec, dict) and rec.get('accepted') is True and not rec.get('local')}
        shots = '\n'.join(f"- {k} {a:.1f}-{b:.1f}s ({'moving clip' if k in moving else 'still picture'}): "
                           f"{str((scenes.get(k) or {}).get('prompt') or '')[:160]}" for k, a, b, *_ in timeline)
        cast = [c.get('name') for c in (read_json(ctx.dir / 'art_plan.json') or {}).get('cast') or []]
        sheet = ctx.dir / 'art' / 'inbox' / 'sheet.png'
        authority = (f'The character sheet {sheet} shows the cast left to right: {", ".join(map(str, cast))}. It is the '
                     'only authority for how each character looks: when shots disagree, fix the shot that differs from '
                     'the sheet, and never ask a picture to copy a look that differs from the sheet. '
                     if sheet.is_file() and cast else '')
        past = '\n'.join(f"- round {h.get('round')}: " + '; '.join(f'{k}: {w}' for k, w in (h.get('fixes') or {}).items())
                          for h in ((read_json(ctx.dir / 'art' / 'redraw.json') or {}).get('history') or [])[-3:])[:3000]
        memory = ('Earlier reviews of this opening asked for these redraws, and those pictures were redrawn as asked:\n'
                  + past + '\nA shot drawn the way an earlier review asked is not a new problem: never fail it for '
                  'that, and never ask for the opposite of an earlier fix. ' if past else '')

        def problems(answer):
            if (not isinstance(answer, dict) or answer.get('decision') not in ('PASS', 'HOLD')
                    or not isinstance(answer.get('findings'), list)
                    or any(not isinstance(item, str) or not item.strip() for item in answer['findings'])
                    or (answer['decision'] == 'HOLD' and not answer['findings'])):
                return ['decision must be PASS or HOLD, with specific findings for a hold']
            if not isinstance(answer.get('notes', []), list):
                return ['"notes" is a list of smaller craft notes']
            fixes = answer.get('fixes', [])
            if (not isinstance(fixes, list) or any(not isinstance(f, dict) or f.get('key') not in keys
                                                   or not str(f.get('why') or '').strip() for f in fixes)):
                return [f'"fixes" is a list of {{"key": one of {sorted(keys)}, "why": "what the new picture must show"}}']
            return []

        result = _ask(
            'Review the long-format opening using these frames in timeline order: '
            + ', '.join(str(frame) for frame in frames) + '. Shots (art key, time, picture brief):\n' + shots + '\n'
            'HOLD only for a serious problem a viewer would notice on the first watch: a character who looks like a '
            'different person, the same place clearly changing between its shots, an intended action that never '
            'visibly happens in a moving-clip shot, important faces or hands hidden, a visual hook of unrelated '
            'generic inserts, or a story the viewer cannot follow. Everything smaller (framing emphasis, how detailed '
            'a prop or map is, two similar poses, a shot that lingers a little) goes in "notes", which never hold; '
            'with no serious problem the decision is PASS. ' + memory + 'A still picture is one frozen moment with a gentle camera '
            'move: judge whether that moment reads clearly, and never hold a still or ask its fix for movement inside '
            'it (a step landing, a turn completing). Only moving-clip shots must show the action happen; across '
            'stills, the story moves from one moment to the next. A date or short factual label is appropriate, '
            'but burned-in narration subtitles are not. Camera drift alone is not character movement. '
            + authority +
            'For each serious finding a new picture would fix, add a fix naming that shot\'s art key and what the new picture '
            'must show or match (for example the same metal door as A1); leave out problems that need a new script. '
            'Pictures never contain text, labels or lettering (the video adds short factual labels itself), so never '
            'ask for text in a picture. '
            'Return JSON {"decision":"PASS or HOLD","findings":["serious issue with approximate timestamp"],'
            '"notes":["smaller craft note"],"fixes":[{"key":"A3","why":"what the redrawn picture must show"}]}.',
            problems, model=ai.SONNET, effort='medium', tools=('Read',), tools_required=True, timeout=20 * 60)
        if _sha(video) != digest:
            raise Hold('the opening changed during creative review')
        result = {**result, 'video_sha256': digest, 'version': OPENING_REVIEW_VERSION, 'at': now_iso()}
        write_json(report, result)
    if result.get('decision') != 'PASS':
        raise Hold('Opening creative review held bulk artwork: ' + '; '.join(result.get('findings') or [])[:400])


def measured_editing(edit: dict) -> int | None:
    """Editing rating (1-5) from the measured edit against the reference channels: every measure within reference 5,
    one outside 4, two or more 3; a bouncing still or frozen shots 3 at most. None when nothing was measured."""
    ref = edit.get('verdict') or {}
    if not ref:
        return None
    off = [k for k, v in ref.items() if v != 'ok']
    rating = 5 if not off else 4 if len(off) == 1 else 3
    if {'same_picture_run', 'frozen_share'} & set(off):
        rating = min(rating, 3)
    return rating


def _edit_findings(rv: dict, edit: dict) -> None:
    """Measured edit faults the reviewer cannot judge from sampled frames (skill judge-video): a picture shown in
    too many cuts in a row (the "bouncing still") or frozen shots cap editing at 3; too few different pictures is
    reported (it is the owner's picture budget, not an editing fault). The editing rating is the lower of the
    reviewer's (visible variety) and the measured one (pacing, holds, motion) - stills never judge motion."""
    ref = edit.get('verdict') or {}
    measured = measured_editing(edit)
    r = rv['ratings'].get('editing') or {}
    if measured is not None and measured < 5 and isinstance(r.get('rating'), (int, float)):
        seen = r['rating']
        r['rating'] = min(seen, measured)
        off = ', '.join(k for k, v in ref.items() if v != 'ok') or 'none'
        r['note'] = (r.get('note') or '') + (f' [variety seen in the frames: {seen}; measured pacing and motion: '
                                             f'{measured} (outside reference: {off}); editing = the lower]')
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


BROWSER_DOWN = re.compile(r'session start failed|connection pool|Connection refused|timed out|URLError|'
                          r'composer did not load|Network is unreachable|name resolution', re.I)


REVIEW_MAX_FRAMES = 160      # the final review sees every picture of a long video (one frame each)


def _timeline(ctx: Ctx) -> list[tuple[float, float, str]]:
    """(start s, end s, picture key) of every shot in the exported video. The renderer concatenates frame-rounded
    clips, collapsing gaps in the planned timings; review timestamps refer to that concatenated video."""
    shots = (read_json(ctx.dir / 'storyboard.json') or {})
    shots = shots.get('shots') if isinstance(shots, dict) else shots
    _lib()
    from ffrender import FPS, shot_frames
    timeline, end = [], 0
    for shot in sorted((s for s in shots or [] if isinstance(s, dict) and 'start' in s), key=lambda s: s['start']):
        start = end
        end += shot_frames(shot)
        timeline.append((start / FPS, end / FPS, Path(str(shot.get('src') or '')).stem))
    return timeline


def _picture_times(ctx: Ctx) -> list[float]:
    """One moment per distinct picture (the middle of its first shot), in video order."""
    seen: set[str] = set()
    out = []
    for start, end, key in _timeline(ctx):
        if key and key not in seen:
            seen.add(key)
            out.append(round((start + end) / 2, 2))
    return out


def _repair_review(ctx: Ctx, rv: dict) -> tuple[str, str] | None:
    """After a full-video review hold: the pictures the reviewer named (picture or on-picture text problems, medium or
    worse) are set aside and redrawn with its note as the correction, then the video is rendered and reviewed again.
    The opening keeps its own repair loop. Returns (stage to run again from, why), or None when nothing can be
    redrawn or REVIEW_FIX_ROUNDS repairs were already made - then the owner decides."""
    path = ctx.dir / 'art' / 'review_repair.json'
    state = read_json(path) or {}
    rounds = int(state.get('rounds') or 0)
    if rounds >= REVIEW_FIX_ROUNDS:
        return None
    timeline = _timeline(ctx)
    opening = {t[0] for t in (read_json(ctx.dir / comic_pilot.REPORT) or {}).get('timeline') or []}
    scenes = (read_json(ctx.dir / 'art_plan.json') or {}).get('scenes') or {}
    fixes: dict[str, str] = {}
    for d in rv.get('defects') or []:
        if (not isinstance(d, dict) or d.get('severity') not in ('critical', 'high', 'medium')
                or d.get('root_cause') not in ('asset', 'graphic', 'crop') or not str(d.get('note') or '').strip()):
            continue
        try:
            at = float(d.get('start'))
        except (TypeError, ValueError):
            continue
        key = next((key for start, end, key in timeline if start <= at < end), '')
        if key in scenes and key not in opening and key not in fixes:
            fixes[key] = str(d['note']).strip()[:400]
    if not fixes:
        return None
    _set_aside(ctx.dir, list(fixes), f'videoreview{rounds + 1}')
    redraw_path = ctx.dir / 'art' / 'redraw.json'
    redraw = read_json(redraw_path) or {}
    redraw['keys'] = sorted(set(redraw.get('keys') or []) | set(fixes))
    redraw['notes'] = {**(redraw.get('notes') or {}), **fixes}
    write_json(redraw_path, redraw)
    write_json(path, {'rounds': rounds + 1, 'history': (state.get('history') or []) + [
        {'round': rounds + 1, 'fixes': fixes, 'at': now_iso()}]})
    return 'art', (f"review repair {rounds + 1}/{REVIEW_FIX_ROUNDS}: redrawing {', '.join(fixes)} from the review's "
                   'notes, then rendering and reviewing again')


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
    timestamps: dict[Path, str] = {}
    at = _picture_times(ctx)                  # every picture once (the middle of its first shot), not a sample
    frames = _frames(ctx.dir / 'video.mp4', ctx.dir / 'reports' / 'review-frames', every=12, timestamps=timestamps,
                     at=at or None, max_n=REVIEW_MAX_FRAMES if at else 36)
    subtitles = ctx.dir / 'subtitles.srt'
    if subtitles.is_file():
        narration = ('Use these timed narration cues to match each frame timestamp to the spoken story beat. '
                     'These cues are from the separate subtitle file.\n' + subtitles.read_text(encoding='utf-8'))
    else:
        narration = 'Narration by chapter:\n' + '\n'.join(f"{c['title']}: {c['text']}" for c in sc['chapters'])
    prompt = (f'You review an illustrated YouTube video "{sc["title"]}" before it is published. Look at these frames '
              f'(Read each file): {", ".join(f"{f} at {timestamps[f]}s" for f in frames)}\n{narration}\n'
              '\nRate 0-5 (5 = excellent): story, visual_storytelling (pictures match the narration, consistent '
              'characters, no wrong person/object in a scene), factual_integrity (no claim beyond the narration), '
              'editing (visual variety you can see: settings, compositions and shot sizes across the frames; cut timing, '
              'pacing and motion are measured from the video file and scored separately, so never lower this rating '
              'because still frames cannot show motion), captions. ON-SCREEN TEXT RULES for this long video (the house style, like '
              'the reference channels Rover Explains and Born in Lore): the video title card at the start and a chapter '
              'title card plus occasional accurate factual labels for dates, places or names are intended graphics. '
              'Check their accuracy. Lettering drawn into an illustration (such as invented bylines on a book) is '
              'an asset defect: describe the offending lettering and ask for the same story beat with a text-free '
              'prop. For a defect seen in a sampled frame, use its listed timestamp verbatim as the numeric start '
              'so an artwork repair targets the picture actually shown. '
              'Word captions are deliberately NOT burned in: the subtitles are a separate '
              '.srt file uploaded to YouTube. So rate captions 5 unless you see word-by-word caption text or slam-in '
              'words in the frames, or a title card that is cut off, misspelt or unreadable. '
              'Use null for voice and audio (you cannot hear). Return JSON {"ratings": {"story": {"rating": n, '
              '"note": ".."}, ...all of story, visual_storytelling, factual_integrity, voice, editing, captions, audio}, '
              '"defects": [{"id": "d1", "severity": "critical|high|medium|low", "root_cause": "script|asset|crop|'
              'motion|graphic|captions|voice|audio", "start": seconds, "note": ".."}], '
              '"hard_gates": {"misleading_imagery": false, "factual_contradiction": false}}')
    # a different, stronger model than the brief and picture checks (Sonnet): its blind spots are not theirs
    rv = _ask(prompt, cq.validate, model=ai.OPUS, effort='medium', tools=('Read',), tools_required=True,
              timeout=40 * 60)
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
        why = (f"creative review {score['decision']} ({score['total']}/100): "
               + '; '.join([*score['hard_failures'], *[f'{k} below minimum' for k in score['below_minimum']],
                            *[d.get('note', '')[:120] for d in rv.get('defects') or []
                              if d.get('severity') in ('critical', 'high')]])[:600])
        repair = _repair_review(ctx, rv)
        if repair:
            _status(ctx, repair[1])
            raise Rewind(repair[0], f'{why[:300]} -> {repair[1]}', keep=('voice',))
        raise Hold(why)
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


def _vertical_review(ctx, qc):
    """Judge the exact rendered vertical export against the approved Shorts criteria."""
    from sections.review import creative_v2 as cq
    from sections.setup import profile as profiles
    from studio.pro import ai

    frames = _frames(ctx.dir / 'video.mp4', ctx.dir / 'reports' / 'short-review-frames', 1.5)
    if len(frames) < 2:
        raise Hold('too few vertical frames for a separate creative review')
    prompt = (
        'Review this exact vertical Short, sampled at evenly spaced points across the video. '
        'Read these images in order: ' + ', '.join(str(frame) for frame in frames) + '. '
        'Apply the approved Hulk and Yinsen standards: the first shot establishes a visual question or stakes, '
        'distinct setups carry the story, faces and the hands performing the action are readable on a phone, '
        'and the ending shows a consequence. Do not credit a zoom as character movement. Check the word-by-word '
        'red highlight and short hook for readability and whether either covers important action. '
        'Use null for audio and voice because these are frame samples. '
        'Return JSON with ratings for story, visual_storytelling, factual_integrity, voice, editing, captions and audio '
        '(each {"rating": number or null, "note": "..."}), defects [{"id":"d1","severity":"high",'
        '"root_cause":"crop","start":0,"note":"..."}] and hard_gates '
        '{"misleading_imagery":false,"factual_contradiction":false}.'
    )
    reviewed = _ask(prompt, cq.validate, model=ai.SONNET, effort='medium', tools=('Read',), tools_required=True,
                    timeout=20 * 60)
    rubric = profiles.PROFILES[PROFILE]['creative_rubric']
    score = cq.score(reviewed, rubric, {'technical': qc['pass'], 'rights': [], 'facts': [],
                                       'listened': ('automated', 'narration reused from the reviewed long chapter'),
                                       'evidence': []})
    return reviewed, score


def cut(ctx: Ctx) -> str:
    """A chapter Short takes its rendered video and records from the long video it was cut from."""
    _lib()
    job = ctx.job()
    parent, ch = Path(job['parent_dir']), job['chapter']
    prior_upload = read_json(ctx.dir / 'upload.json') or {}
    if prior_upload.get('ready'):
        write_json(ctx.dir / 'upload.json', {**prior_upload, 'ready': False})
    st = read_json(parent / 'state.json') or {}
    if (st.get('stages', {}).get('review') or {}).get('status') != 'done':
        raise Wait(f"waiting for {job['parent']} to pass its review")
    pq = read_json(parent / 'creative_qc.json') or {}
    if (pq.get('score') or {}).get('decision') != 'PASS':
        raise Hold(f"the long video {job['parent']} did not pass its creative review")
    manifest = read_json(parent / 'renders' / 'shots.json') or {}
    shots = (manifest.get('chapters') or {}).get(ch)
    if not shots:
        raise Hold(f'the reviewed long video is missing its shot plan for chapter {ch}')
    if manifest.get('shorts_deferred'):
        long_video = parent / 'video.mp4'
        if not long_video.is_file() or pq.get('video_sha256') != _sha(long_video):
            raise Hold('the current long export has not passed its exact creative review')
        import longform
        _status(ctx, f'rendering Shorts chapter {ch} after the long video passed review')
        longform.render_reviewed_short(parent, ch, shots, ctx.dir)
    else:
        # Preserve compatibility with long videos rendered before the formats were split.
        src = parent / 'renders' / f'short-{ch}.mp4'
        if not src.is_file():
            raise Hold(f'{src.name} is missing in {job["parent"]} - re-run its render stage')
        shutil.copy2(src, ctx.dir / 'video.mp4')
        shutil.copy2(parent / 'renders' / f'short-{ch}.srt', ctx.dir / 'subtitles.srt')
    shutil.copy2(parent / 'narration' / ch / 'narration.wav', ctx.dir / 'narration.wav')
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
    upload = {'file': str(ctx.dir / 'video.mp4'), 'title': title, 'description': desc,
              'tags': sc.get('tags', []), 'format': 'short', 'ai_disclosure': True,
              'made_for_kids': False, 'ready': False}
    write_json(ctx.dir / 'upload.json', upload)
    if not qc['pass']:
        raise Hold('technical QC: ' + '; '.join(qc['fail_reasons']))
    from sections.review import creative_v2 as cq
    if sc.get('format_review_version') == FORMAT_REVIEW_VERSION:
        export_hash = _sha(ctx.dir / 'video.mp4')
        review, score = _vertical_review(ctx, qc)
        if _sha(ctx.dir / 'video.mp4') != export_hash:
            raise Hold('the Short export changed during its vertical review')
        source = {'layout': 'short', 'benchmark': ['Hulk', 'Yinsen']}
    else:
        review, score = pq.get('review'), pq.get('score')
        source = {'inherited_from': {'video': job['parent'], 'video_sha256': pq.get('video_sha256')}}
    write_json(ctx.dir / 'creative_qc.json', {'video_sha256': _sha(ctx.dir / 'video.mp4'), 'inputs': cq.fingerprints(ctx.dir),
                                              'review': review, 'score': score, 'profile': PROFILE,
                                              'at': now_iso(), **source})
    if (score or {}).get('decision') != 'PASS':
        raise Hold(f"vertical creative review {(score or {}).get('decision', 'missing')}")
    write_json(ctx.dir / 'upload.json', {**upload, 'ready': True})
    return f"Short of chapter {ch}: {qc['duration']:.0f} s"
