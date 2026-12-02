"""Execution entry points for the tiktok section."""
import json
import re
from pathlib import Path

from sections.engine.context import Ctx, Hold, _pro_job
from studio import legacy
from studio.limits import raise_if_limit
from studio.resources import Wait
from studio.state import read_json, write_json


def package_tiktok(ctx: Ctx) -> str:
    from sections.writing.editorial_v2 import diagnostic_problem
    why = diagnostic_problem(ctx.dir)
    if why:
        raise Hold(why)
    up = read_json(ctx.dir / 'upload.json') or {}
    hard = []
    try:
        text = legacy.tiktok_schedule().post_text(up)       # refuses a caption without hashtags (18 Nov bare captions)
    except RuntimeError as e:
        hard.append(str(e)); text = ''
    tags = re.findall(r'#(\w+)', text)
    if len(tags) > 5:
        hard.append(f'{len(tags)} hashtags (max 5)')
    if any(c in t for t in tags for c in 'äöüßÄÖÜ'):
        hard.append('a hashtag has ä/ö/ü/ß (the phone cannot type it)')
    f = Path(up.get('file') or '')
    if not f.is_file() or f.stat().st_size < 100_000:
        hard.append(f'video file missing or tiny: {f}')
    if hard:
        raise RuntimeError('packaging check: ' + '; '.join(hard))
    return 'ok'


def _translit(t: str) -> str:
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss'), ('Ä', 'ae'), ('Ö', 'oe'), ('Ü', 'ue')):
        t = t.replace(a, b)
    return t


def translate(ctx: Ctx) -> str:
    """German job from the English Short: tiktok_de.translate() + make_job() (Claude low, Codex fallback)."""
    td = legacy.tiktok_de()
    jid = ctx.dir.name
    target = Path(td.JOBS) / f'{jid}.json'
    if target.exists():
        ctx.video.update(lambda s: s.__setitem__('job', str(target)))
        return 'German job already there'
    src = json.loads(Path(ctx.st['src']).read_text(encoding='utf-8-sig'))
    de = src.get('de')
    if not de:
        try:
            de = td.translate(src, prior_error=ctx.last_error) if ctx.last_error else td.translate(src)
        except RuntimeError as exc:
            raise_if_limit('claude/codex', str(exc), fallback_minutes=ctx.cfg.limit_wait_minutes or 60)
            raise
    words = len(re.sub(r'\*', '', de.get('script', '')).split())
    en_words = len(re.sub(r'\*', '', src.get('script', '')).split()) or 100
    lo, hi = max(18, int(en_words * .6)), max(110, int(en_words * 1.5))     # 21 Nov: Shorts are 20-30 s, "Copied?" 10-15 s
    if not lo <= words <= hi:
        raise RuntimeError(f'German script has {words} words (want {lo}-{hi}, the English has {en_words})')
    de['tags'] = [_translit(t) for t in (de.get('tags') or [])]
    td.make_job(src, de)
    ctx.video.update(lambda s: s.__setitem__('job', str(target)))
    return f'{words} words'


def tiktok_schedule(ctx: Ctx) -> str:
    vid = ctx.dir.name
    if (ctx.dir / 'tiktok.json').exists() or vid in {p['id'] for p in legacy.tiktok_de().posted()}:
        return 'already scheduled on TikTok - not posted again'
    from studio import editorial
    up = read_json(ctx.dir / 'upload.json') or {}
    video = Path(up.get('file') or ctx.dir / 'video.mp4')
    held = editorial.hold_reason(ctx.dir, video, {s['id'] for s in ctx.st.get('pipeline', [])}, ctx.cfg.root)
    if held:
        raise Wait(held)
    from studio import preflight
    preflight.require(ctx.dir, 'tiktok', ctx.cfg, {s['id'] for s in ctx.st.get('pipeline', [])})   # before the phone
    ts = legacy.tiktok_schedule()
    from studio import platforms
    tk = platforms.load(ctx.cfg)['tiktok']                 # the owner's posts per day and times (dashboard)
    if not legacy.adb().device():
        raise Wait('phone not connected')
    from studio import release
    try:                                                   # the intent is recorded before the phone does anything
        release.intend(ctx.dir, video, 'next free TikTok time', str(up.get('title') or ''), platform='tiktok')
    except release.Blocked as exc:
        raise Wait(f'held: {exc}') from exc
    try:
        out = ts.schedule_one(vid, ctx.dir / 'upload.json', times=tk['times'], per_day=tk['per_day'])
    except Exception as e:
        if str(e).startswith('phone not connected'):     # checked before the video is pushed: nothing was sent
            release.not_sent(ctx.dir, 'phone disconnected before transfer')
            raise Wait('phone not connected') from e
        if 'no free slot' in str(e):                      # nothing was sent: the queue is full for TikTok's 10 days
            release.not_sent(ctx.dir, 'no free scheduling slot')
            raise Wait(f'TikTok is booked for the next 10 days ({tk["per_day"]} a day) - waits in the queue') from e
        if str(e).startswith('not sent:'):               # stopped before the final tap (tiktok_schedule.NotSent)
            release.not_sent(ctx.dir, 'uploader stopped before submission')
            raise
        release.unknown(ctx.dir, str(e))                  # it may have been posted before the error: no blind retry
        raise Wait(f'held: TikTok posting ended unclearly ({str(e)[:120]}) - check TikTok, then '
                   f'python -m studio release {vid} --found <link> or --none') from e
    release.submitted(ctx.dir, f"tiktok {out.get('slot')}", out.get('slot'))
    return f"scheduled {out.get('slot')}"


def english_dir(ctx: Ctx) -> Path | None:
    """The English Short this German TikTok copy was made from (outputs/Daily/<day>/<id>)."""
    src = Path(ctx.st.get('src') or '')
    return src.parent.parent / src.stem if src.name else None


def english_ready(ctx: Ctx) -> Path:
    """The main Short's folder once it has passed its AI review (its pictures and video are then final).
    Waits while it is still being made; a main Short that was held or failed is never copied to another platform."""
    en = english_dir(ctx)
    if not en or not en.exists():
        raise RuntimeError(f'English Short folder not found for {ctx.dir.name}')
    est = read_json(en / 'state.json') or {}
    rev = est.get('stages', {}).get('review', {})
    if est.get('status') == 'failed' or rev.get('status') == 'failed':
        raise Hold(f'English Short {en.name} was held or failed - not copied: {str(rev.get("error") or "")[:160]}')
    if rev.get('status') not in ('done', 'skipped'):
        raise Wait(f'English Short {en.name} not reviewed yet')
    return en


def adopt_same(ctx: Ctx) -> str:
    """Copy mode "same": the platform posts the very same video file as the main Short (owner, 22 Nov)."""
    import shutil
    from studio import platforms
    en = english_ready(ctx)
    src = en / 'video.mp4'
    if not src.is_file():
        raise RuntimeError(f'English Short {en.name} has no video.mp4')
    out = ctx.dir / 'video.mp4'
    if not out.exists() or out.stat().st_size != src.stat().st_size:
        shutil.copy2(src, out)                            # own copy: the main folder may be cleaned independently
    # the same bytes: the main Short's QC, review and fact reports (each bound to the video's SHA-256) are this
    # copy's evidence too - the release check compares their fingerprints with this file
    for name in ('qc.json', 'review.json', 'media_probe.json', 'storyboard.json', 'opening.json', 'factcheck.json'):
        if (en / name).is_file():
            shutil.copy2(en / name, ctx.dir / name)
    job = read_json(en / 'pro_job.json') or json.loads(Path(ctx.st['src']).read_text(encoding='utf-8-sig'))
    text = platforms.caption(job)
    write_json(ctx.dir / 'upload.json', {'file': str(out), 'title': job.get('title', '')[:90], 'caption': text,
                                         'description': text, 'lang': job.get('lang', 'en'), 'copy_of': en.name,
                                         'ai_disclosure': True})
    return f'same video as {en.name}; caption: {text[:80]}'


def adopt_visuals(ctx: Ctx) -> str:
    """Copy mode "visuals": same script and voice as the main Short, different pictures (owner, 22 Nov). The main
    Short's pictures are banned for this copy, so the picture search, the strict check and the AI review all have to
    find others; its own job id gives it a different look, pacing and opening (variety.py)."""
    import shutil
    en = english_ready(ctx)
    job = read_json(en / 'pro_job.json')
    if not job or not (en / 'plan.json').exists() or not (en / 'narration.wav').exists():
        raise RuntimeError(f'English Short {en.name} has no pro job/plan/voice to reuse (made by the old editor?)')
    job.update(id=ctx.dir.name, copy_of=en.name)
    write_json(ctx.dir / 'pro_job.json', job)
    ctx.video.update(lambda s: s.__setitem__('job', str(ctx.dir / 'pro_job.json')))
    for f in ('plan.json', 'narration.wav'):
        shutil.copy2(en / f, ctx.dir / f)
    evis = read_json(en / 'visuals.json') or {}
    used = {b[k] for b in evis.get('beats', []) for k in ('still', 'still2', 'clip') if b.get(k)}
    used |= set(read_json(en / 'banned.json', []) or [])
    write_json(ctx.dir / 'banned.json', sorted(used))
    return f'script and voice of {en.name}; its {len(used)} pictures are excluded'


def tiktok_caption(ctx: Ctx) -> str:
    """Same-language copies: the platform caption (title + hashtags) on the rendered video's upload.json."""
    from studio import platforms
    up = read_json(ctx.dir / 'upload.json') or {}
    text = platforms.caption(_pro_job(ctx))
    up.update(file=up.get('file') or str(ctx.dir / 'video.mp4'), caption=text, description=text)
    write_json(ctx.dir / 'upload.json', up)
    return str(text[:100])


def de_hook(title: str | None) -> str:
    """2-6 German words for the opening hook card, from the German title."""
    import re
    t = re.split(r'[:?!.–-]', title or '')[0].strip()
    words = t.split()
    if not 2 <= len(words) <= 6:
        words = (title or '').replace(':', ' ').split()[:5]
    return ' '.join(words) if len(words) >= 2 else (title or 'Schau genau hin')


def adopt_english(ctx: Ctx) -> str:
    """German TikTok copy with the pro look at a fraction of the cost (owner, 20 Nov): reuse the English Short's checked
    pictures, clips, camera plan and music mood; only the voice, captions, cards, punch words and hook are German.
    German sentence k takes the pictures of the English sentence at the same relative position in the script.
    Waits until the English Short has passed its AI review (its visuals.json is then final)."""
    from studio.pro import plan as pl
    from studio.state import read_json as rj
    en = english_ready(ctx)
    eplan, evis = rj(en / 'plan.json'), rj(en / 'visuals.json')
    if not eplan or not evis or len(eplan['beats']) != len(evis['beats']):
        raise RuntimeError(f'English Short {en.name} has no usable plan/visuals (made by the old editor?)')
    job = ctx.job()
    # copy_of: a review round that replaces pictures searches the English Short's picture folder (same files, same bans)
    job.update(format='short', lang=job.get('lang') or 'de', copy_of=en.name)
    sents = pl.sentences(job['script'])
    n_en, n_de = len(eplan['beats']), len(sents)
    def pick(k: int) -> int:
        return min(n_en - 1, round(k * (n_en - 1) / max(1, n_de - 1)))
    beats, vbeats = [], []
    for k, s in enumerate(sents):
        j = pick(k)
        b = {key: v for key, v in eplan['beats'][j].items() if key not in ('graphic', 'title_words')}   # English labels: no
        b.update(i=k + 1, text=s)
        beats.append(b)
        vb = dict(evis['beats'][j]); vb.update(i=k + 1, text=s, title_words='')
        vbeats.append(vb)
    write_json(ctx.dir / 'pro_job.json', job)
    (ctx.dir / 'plan.json').write_text(pl.dump({'hook_text': de_hook(job.get('title')), 'mood': eplan['mood'], 'beats': beats}),
                                       encoding='utf-8')
    (ctx.dir / 'visuals.json').write_text(json.dumps({'beats': vbeats, 'on_topic': f'reused from {en.name}'}, indent=1,
                                                     ensure_ascii=False), encoding='utf-8')
    return f'reused {n_en} English shots of {en.name} for {n_de} German sentences, hook "{de_hook(job.get("title"))}"'
