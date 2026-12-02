"""German TikTok versions of every YouTube Short (German channel). Called by factory.py; no LLM except translation.

Flow per English Short (outputs/Daily/<date>/jobs/S*.json):
  1. make_job  -> outputs/TikTok/jobs/<id>_DE.json  (German script/title/cards; same visuals; lang "de" =
                  Chatterbox Multilingual voice + German Whisper subtitles). German text comes from the job's "de"
                  field (written by daily_writer) or is translated here with the Claude CLI (Codex as fallback).
  2. factory.render_tick renders it like any job -> outputs/TikTok/<id>_DE/{video.mp4, upload.json}
  3. The studio scheduler uses the platform’s configured phone-time slots.

python tiktok_de.py jobs            # create missing German jobs now
python tiktok_de.py status
"""
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DAILY = ROOT / 'outputs' / 'Daily'
TT = ROOT / 'outputs' / 'TikTok'
JOBS = TT / 'jobs'
POSTED = TT / 'posted.json'
# German peak times 12:00 / 18:00 / 21:00 CET, written in this PC's local time (here CET + 4 h; CEST + 3 h in summer)
STAMPS = {'CONFIRMED': 'BESTÄTIGT', 'THEORY': 'THEORIE', 'DEBUNKED': 'WIDERLEGT'}

PROMPT = """Adapt this YouTube Short into natural, spoken GERMAN for a German TikTok channel about: {NICHE}.
Not a word-for-word translation: make it work for German TikTok. It is read by a text-to-speech voice, so:
- keep the channel's voice ({TONE}) in natural German (du, short punchy sentences); vary the wording,
  no stock phrases ("Und ehrlich?", "Stell dir vor", "Wusstest du").
- HOOK: the first 3-8 words must stop the scroll - a bold, specific claim with a name or number
  (the examples below come from a film channel - use this channel's own topic: "Du hast Fight Club falsch geschaut.").
- SHOWABLE FIRST LINE: the video opens on the same picture as the English original, so the first German sentence must
  name the SAME clue/scene/object as the original's first sentence, put the clue in frame at once
  ("Da liegt Thors Hammer. Das hier ist aber Iron Man 2."). Never open with an abstract line no picture can show.
- keep the open loop, the opinion and the facts; nothing invented; names of films/characters as known in Germany;
- ENDING: a debate answerable in ONE word or by picking a side ("Genial oder faul geschrieben? Ein Wort.",
  "Team Cap oder Team Stark?"); the last line should lead naturally back into the first line (loop).
- keep 1-3 punch phrases wrapped in *STARS* (2-4 words); years as digits.
- LENGTH: about the same number of words as the original (within 15%): short videos get watched to the end, and
  completion drives reach. A "Copied?" comparison Short stays very short (25-45 words).
TIKTOK SEARCH (TikTok transcribes the voice and reads on-screen text and the caption to match searches):
- say the film/series name (as known in Germany) in the FIRST sentence of the script;
- the FIRST card must contain the film/series name.
CAPTION (shown under the video, max 150 chars): START with the German phrase people would type into TikTok search
(film name + topic: "Sixth Sense Ende erklärt", "No Country for Old Men Münze Bedeutung", "Fight Club Easter Egg")
within the first 60 characters, then one curiosity line, then the debate question. No keyword stuffing.
HASHTAGS: exactly 5, lowercase, no #: 1 big German community tag (filmtok, serientok, animetok, marvelfans),
2 topic tags (film + character or director: sixthsense, shyamalan), 1 German search tag (filmfakten, filmtheorie,
filmwissen), 1 format tag (easteregg, versteckt, plottwist). Never fyp/fürdich/foryou/deutsch/viral. Hashtags must
not contain ä/ö/ü/ß (the posting phone cannot type them; pick a tag without them).
Reply with ONLY this JSON (no fence):
{"title": "<German hook title, max 70 chars, no hashtags>", "script": "...", "caption": "<search phrase + line + question>",
 "cards": [{"text": "<=12 German words", "stamp": "<same stamp as original>"}], "tags": ["5 hashtags without #"]}
ORIGINAL:
"""


from sections.platform.runtime import Paths, paths_for


def _paths():
    return paths_for(Paths(DAILY, DAILY.parent / 'Extra', DAILY.parent / 'Reserve', TT, HERE / 'Factory_Log.jsonl'))


def log(**kw):
    from studio.state import append_jsonl
    append_jsonl(_paths().log, kw)
    print(kw, flush=True)


def channel_prompt():
    """PROMPT with the active channel plan's niche and tone (22 Nov: the prompt used to describe one film channel for
    every installation). Without a plan: a neutral description."""
    niche, tone = 'the topic of the original video', 'a real person with opinions talking to a friend'
    try:
        import channel_rules
        key = channel_rules.active_key()
        p = channel_rules._profile(key) if key else None
        if p:
            niche, tone = p.niche or niche, p.tone or tone
    except Exception:
        pass
    return PROMPT.replace('{NICHE}', niche).replace('{TONE}', tone)


def translate(src, *, prior_error=""):
    from sections.writing.cli import run_cli
    from platform_paths import binaries
    b = binaries()
    body = json.dumps({k: src.get(k) for k in ('title', 'script', 'cards', 'tags')}, ensure_ascii=False, indent=1)
    cmds = [[b['claude'], '-p', '--model', 'claude-sonnet-5-5', '--effort', 'low', '--output-format', 'text'],
            [b['codex'], 'exec', '--skip-git-repo-check', '--ephemeral', '-s', 'read-only', '-']]
    # owner (21 Nov): always split the load - Shorts 1, 3, 5 translate on Codex first, 2 and 4 on Claude first
    if re.search(r'_(1|3|5)$', str(src.get('id', ''))):
        cmds.reverse()
    err = ''
    for cmd in cmds:
        try:
            prompt = channel_prompt()
            if prior_error:
                prompt = prompt.replace('ORIGINAL:', f'YOUR PREVIOUS ANSWER WAS REJECTED: {prior_error[:400]}\nFix that.\nORIGINAL:')
            p = run_cli(cmd, input=prompt + body, capture_output=True, text=True, encoding='utf-8', timeout=15 * 60, cwd=str(HERE))
            m = re.search(r'\{.*\}', p.stdout or '', re.S)
            if m:
                de = json.loads(m.group(0))
                if de.get('script') and de.get('title'):
                    return de
            err = (p.stderr or p.stdout)[-200:]
        except Exception as e:
            err = str(e)[:200]
    raise RuntimeError('translation failed: ' + err)


def make_job(src, de):
    jid = src['id'] + '_DE'
    job = {k: v for k, v in src.items() if k in ('format', 'story', 'subject', 'broll', 'music')}
    cards = de.get('cards') or []
    for c in cards:
        c['stamp'] = STAMPS.get(c.get('stamp', ''), c.get('stamp', ''))
    words = len(re.sub(r'\*', '', de['script']).split())
    junk = {'fyp', 'fürdich', 'fuerdich', 'foryou', 'foryoupage', 'deutsch', 'viral'}
    tags = [t.lstrip('#').lower() for t in (de.get('tags') or src.get('tags') or []) if t.lstrip('#').lower() not in junk][:5]
    # the official "KI-generierter Inhalt" label is switched on at posting, so no extra text needed
    caption = (de.get('caption') or de['title']).strip() + ' ' + ' '.join('#' + re.sub(r'\W', '', t) for t in tags)
    job.update(id=jid, lang='de', script=de['script'], title=de['title'][:90], cards=cards, tags=tags, caption=caption[:2000],
               description=caption, out_dir=str(_paths().tiktok), src=src['id'], words=words)
    _paths().jobs.mkdir(parents=True, exist_ok=True)
    (_paths().jobs / f'{jid}.json').write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding='utf-8')
    log(event='tiktok_job', id=jid, words=words)
    return job


def ensure_jobs(days_back=1, limit=6):
    """German job for every English Short of yesterday/today (written at most `limit` per call)."""
    made = 0
    for k in range(days_back, -2, -1):   # yesterday, today, tomorrow (jobs are written the night before)
        d = _paths().daily / str(dt.date.today() - dt.timedelta(days=k)) / 'jobs'
        for f in sorted(d.glob('S*.json')) if d.exists() else []:
            src = json.loads(f.read_text(encoding='utf-8-sig'))
            if (_paths().jobs / f"{src['id']}_DE.json").exists() or made >= limit:
                continue
            try:
                make_job(src, src.get('de') or translate(src)); made += 1
            except Exception as e:
                log(event='tiktok_error', step='translate', id=src['id'], error=str(e)[:200])
                return made
    return made


def posted():
    return json.loads(_paths().posted.read_text(encoding='utf-8')) if _paths().posted.exists() else []


def ready_videos():
    """Rendered German videos not yet posted, oldest source first."""
    done = {p['id'] for p in posted()}
    out = []
    for up in sorted(_paths().tiktok.glob('*_DE/upload.json')):
        spec = json.loads(up.read_text(encoding='utf-8'))
        if spec.get('ready') and up.parent.name not in done:
            out.append((up.parent.name, up))
    return out


def record(vid_id, result):
    p = posted()
    p.append({'id': vid_id, 'at': dt.datetime.now().isoformat(timespec='seconds'), **result})
    _paths().posted.write_text(json.dumps(p, indent=1, ensure_ascii=False), encoding='utf-8')


def status():
    print('posted:', len(posted()))
    for i, up in ready_videos():
        print('  ready', i)
    for j in sorted(_paths().jobs.glob('*.json')):
        if not (_paths().tiktok / j.stem / 'upload.json').exists():
            print('  queued render', j.stem, '(FAILED)' if (_paths().tiktok / j.stem / 'FAILED').exists() else '')


if __name__ == '__main__':
    if sys.argv[1:2] == ['jobs']:
        print(ensure_jobs())
    else:
        status()
