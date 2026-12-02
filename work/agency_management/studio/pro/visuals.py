"""Item 2 - the right picture for every sentence.

For each sentence of plan.json: fetch film stills for its own still_query (source_pages.collect_stills, reused) and
stock clips for its own queries (footage.collect, reused); score every candidate against must_show (positive) and
must_not_show (negative) with SigLIP2; keep only candidates that beat the negatives; never reuse a clip or still.
Writes visuals.json (every score kept, so thresholds can be calibrated later)."""
import json
import re
from pathlib import Path

from .. import legacy
from . import match

SOURCES = legacy.PROJECT / 'work' / 'sources'
# stock sites that serve WATERMARKED previews (owner rule: never use watermarked images). source_pages.BLOCK covers the
# big agencies; these slipped through on 20 Nov (vecteezy) or are of the same kind.
WATERMARK_HOSTS = re.compile(r'vecteezy|freepik|stock\.adobe|adobestock|canstockphoto|pond5|storyblocks|pngtree|'
                             r'colourbox|photodune|envato|megapixl|featurepics|fotosearch|stockfresh|pixtastock|'
                             r'imago-images|ullsteinbild|mediastorehouse|granger|bridgemanimages|wireimage|zuma', re.I)


STOCK_PHOTO_HOSTS = re.compile(r'pixabay|pexels|unsplash|freepik|vecteezy|stockvault', re.I)


def clean_stills(records, folder):
    paths = []
    for record in records:
        source = record.get('url', '') + ' ' + record.get('host', '')
        if WATERMARK_HOSTS.search(source):
            continue
        path = Path(folder) / record['file']
        if STOCK_PHOTO_HOSTS.search(source) and stock_face(path):
            continue
        paths.append(str(path))
    return paths


def slug(text):
    from sections.common import slug as make_slug
    return make_slug(text)


def stock_face(clip):
    """True if a stock clip shows a person's face prominently: a stock actor must never stand in for a film character
    (20 Nov practice: a smiling stock man opened the Joker Short, a smiling stock girl appeared in the Jar Jar Short)."""
    import cv2
    from PIL import Image
    from .faces import film_faces
    if Path(clip).suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp'):
        try:
            with Image.open(clip) as image:
                boxes = film_faces(image.convert('RGB'), score=.75)
        except OSError:
            return False
        return any((b[2] - b[0]) * (b[3] - b[1]) > .015 for b in boxes)
    cap = cv2.VideoCapture(str(clip))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    hit = False
    for k in (.3, .7):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * k))
        ok, f = cap.read()
        if ok:
            boxes = film_faces(Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)), score=.75)
            if any((b[2] - b[0]) * (b[3] - b[1]) > .015 for b in boxes):
                hit = True
                break
    cap.release()
    return hit


def _ahash(path):
    from PIL import Image
    import numpy as np
    from sections.common import ahash
    with Image.open(path) as image:
        return np.asarray(ahash(image), dtype=bool)


def collect(job, plan, vid, log=print, progress=None):
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import footage
    import make_video
    import source_pages
    short = job.get('format') == 'short'
    orient = 'portrait' if short else 'landscape'
    base = SOURCES / f'pro_{slug(vid)}'
    pool = []
    if job.get('subject'):           # the film's general stills: a fallback pool for every sentence
        if progress:
            progress('Subject stills', 0, job['subject'])
        d = SOURCES / slug(job['subject'])
        try:
            pool = clean_stills(source_pages.collect_stills(job['subject'], d, 12), d)
        except Exception as e:
            log('stills pool failed', e)
    out = []
    for i, b in enumerate(plan['beats']):
        stills, clips = [], []
        from onboarding.recipes import RECIPES
        from . import recipe_sources
        for provider, weight in RECIPES['film_commentary'].sources:
            if provider not in ('film', 'stock'):
                continue
            params = dict(beat=b, count=weight, folder=base / f'b{i + 1:02d}', job=job)
            try:
                if provider == 'film':
                    if not b.get('still_query'):
                        continue
                    if progress:
                        progress('Searching stills', i + 1, b['still_query'])
                    stills, _ = recipe_sources.film(**params)
                else:
                    for k, q in enumerate(b['queries'][:2]):
                        if progress:
                            progress('Searching stock footage', i + 1, q)
                        try:
                            got = footage.collect(q, base / 'footage', n=weight, orient=orient, seed=k + 1)
                            clips.extend(str(base / 'footage' / c['file']) for c in got)
                        except Exception as exc:
                            log('footage failed', q, exc)
            except Exception as e:
                log(provider + ' failed', b['still_query'], e)
        clips = [c for c in dict.fromkeys(clips) if not make_video.flat_clip(c) and not stock_face(c)]
        out.append({'i': i + 1, 'stills': list(dict.fromkeys(stills)), 'clips': clips})
    return out, pool


def admit(files, beat, rejected):
    """Factual topics: only assets whose licence was verified from the rights holder's API and that allow commercial
    use and modification; no fictional / re-enacted material; generic stock never for a sentence that states a fact.
    Every refusal is recorded (visuals.json "rejected_assets")."""
    from sections.pictures import provenance as pv
    keep = []
    for f in files:
        rec = pv.record_for(f)
        why = []
        if not rec['licence']['compatible']:
            why.append(pv.licence(rec['licence_text'] if rec['verification'].get('method') == 'provider_api' else '').problem()
                       or 'licence not verified')
        why += pv.fiction_signals(rec, pv._image(f))
        if rec['role'] in (pv.ILLUSTRATIVE, pv.DISCOVERY) and pv.states_fact(beat):
            why.append('generic footage cannot show a sentence that states a fact')
        if why:
            rejected.append({'sentence': beat.get('i'), 'file': Path(f).name, 'source': rec['source_url'] or rec['page_url'],
                             'reasons': why})
        else:
            keep.append(f)
    return keep


def build_factual(job, plan, vid, ff, pol, log=print, banned=(), progress=None):
    """History, science, documentary: authentic archive pictures, labelled stock B-roll for general sentences only, an
    original card where nothing licensed and authentic exists (matchcheck marks those sentences)."""
    from onboarding.recipes import RECIPES
    from . import recipe_sources
    recipe = RECIPES[pol.recipe_id]
    candidates, _pool = recipe_sources.collect(recipe, job, plan, SOURCES / f'pro_{slug(vid)}', ff, progress, policy=pol)
    rejected = []
    for row, beat in zip(candidates, plan['beats']):
        beat = {**beat, 'i': row['i']}
        row['stills'] = admit(row['stills'], beat, rejected)
        row['clips'] = admit(row['clips'], beat, rejected)
    if progress:
        progress('Scoring licensed candidates against the shot plan', 0, '')
    beats = rank(plan, candidates, [], ff, banned)
    count = sum(bool(b['still'] or b['clip']) for b in beats)
    log(f'factual sourcing: {count}/{len(beats)} sentences with a licensed picture, {len(rejected)} candidates refused')
    return {'beats': beats, 'on_topic': f'{count}/{len(beats)} sentences have a licensed matching picture; the rest get an '
                                        f'original card', 'source_policy': pol.to_dict(), 'rejected_assets': rejected[:300]}


def rank(plan, cands, pool, ff, banned=()):
    from PIL import Image
    from sections.pictures import provenance as pv
    used, res = set(banned), []      # banned = pictures the visual review rejected: never picked again
    # the same picture found twice (two websites, different crop/size) counts as used too: compared with the image
    # model's embedding (20 Nov: one Jar Jar frame appeared twice in a row from two files)
    import numpy as np
    chosen, emb_of, chosen_files, seen = [], {}, [], {}

    def dup(f):
        e = emb_of.get(f)
        if e is not None and any(float(np.dot(e, c)) > match.SAME_PICTURE for c in chosen):
            return True
        # the same photograph resized, cropped or enhanced (26 Nov pilot: one NASA photo appeared in four crops)
        try:
            return any(pv.same_photo(f, c, seen) for c in chosen_files)
        except (OSError, ValueError):     # an unreadable file is not a duplicate; matching decides about it
            return False

    def take(f):
        if f in emb_of:
            chosen.append(emb_of[f])
        if f:
            chosen_files.append(f)
    for b, c in zip(plan['beats'], cands):
        target = b.get('must_show') or b['text']
        pos = [str(x) for x in target] if isinstance(target, list) else [target]
        pos.append(b['text'])
        neg = b.get('must_not_show') or []
        still_files = c['stills'] + [p for p in pool if p not in c['stills']]
        imgs, keep = [], []
        for f in still_files:
            try:
                imgs.append(Image.open(f).convert('RGB')); keep.append(f)
            except Exception:
                pass
        embs = []
        st = [{'file': f, **s, 'own': f in c['stills']} for f, s in zip(keep, match.score(imgs, pos, neg, embs))]
        emb_of.update(zip(keep, embs))
        cl = []
        for f in c['clips']:
            fr = match.clip_frames(f, ff)
            if fr:
                s = match.score(fr, pos, neg)
                cl.append({'file': f, 'pos': sum(x['pos'] for x in s) / len(s), 'neg': max(x['neg'] for x in s),
                           'ok': all(x['ok'] for x in s)})
        # a sentence's own stills get a small bonus: they were searched for exactly this moment
        st.sort(key=lambda x: -(x['pos'] - max(0, x['neg']) * .5 + (.02 if x['own'] else 0)))
        cl.sort(key=lambda x: -(x['pos'] - max(0, x['neg']) * .5))
        pick_s = next((x['file'] for x in st if x['ok'] and x['file'] not in used and not dup(x['file'])), None)
        take(pick_s)
        pick_c = next((x['file'] for x in cl if x['ok'] and x['file'] not in used), None)
        for p in (pick_s, pick_c):
            if p:
                used.add(p)
        # a second matching still, so a sentence with no clip still gets a real cut (20 Nov: the 1.2 s cut went to the
        # same picture)
        extra = next((x['file'] for x in st if x['ok'] and x['file'] not in used and not dup(x['file'])), None)
        if extra:
            used.add(extra); take(extra)
        res.append({'i': b['i'] if 'i' in b else len(res) + 1, 'text': b['text'], 'title_words': (' '.join(b['title_words']) if isinstance(b.get('title_words'), list) else b.get('title_words', '')),
                    'still': pick_s, 'clip': pick_c, 'still2': extra, 'stills': st[:6], 'clips': cl[:6]})
    return res


def build(job, plan, vid, ff, log=print, banned=(), progress=None):
    from sections.pictures import provenance as pv
    pol = pv.policy(job)                 # owner, 26 Nov: the topic decides the sources (no film footage for history)
    if pol.kind == pv.FACTUAL and not isinstance(job.get('compare'), dict):
        return build_factual(job, plan, vid, ff, pol, log, banned, progress)
    recipe_id = job.get('recipe_id') or 'film_commentary'
    if recipe_id != 'film_commentary':
        from onboarding.recipes import RECIPES
        from . import recipe_sources
        recipe = RECIPES[recipe_id]
        candidates, pool = recipe_sources.collect(recipe, job, plan, SOURCES / f'pro_{slug(vid)}', ff, progress)
        beats = rank(plan, candidates, pool, ff, banned)
        count = sum(bool(b['still'] or b['clip']) for b in beats)
        if recipe.fallback == 'hold' and count < len(beats):
            raise ValueError(f'{recipe_id}: matching footage found for {count}/{len(beats)} sentences')
        return {'beats': beats, 'on_topic': f'{count}/{len(beats)} sentences have a matching picture'}
    if isinstance(job.get('compare'), dict):         # the daily "Copied?" episode: both scenes side by side throughout
        if progress:
            progress('Collecting comparison pictures', 0, '')
        from . import compare                          # (no per-sentence search needed: saves 20-40 min)
        from sections.platform.paths import add_import_paths
        add_import_paths()
        beats = [{'i': b.get('i', k + 1), 'text': b['text'], 'title_words': ''} for k, b in enumerate(plan['beats'])]
        beats = compare.apply(job, beats, SOURCES / f'pro_{slug(vid)}', log)
        return {'beats': beats, 'on_topic': f'Copied? episode: {len(beats)} sentences on the comparison pictures'}
    cands, pool = collect(job, plan, vid, log, progress)
    if progress:
        progress('Scoring candidates against the shot plan', 0, '')
    beats = rank(plan, cands, pool, ff, banned)
    note = ''
    from onboarding.recipes import RECIPES
    for provider, _ in RECIPES[recipe_id].sources:
        if provider == 'trailer':
            if job.get('format') == 'short' and job.get('subject'):     # owner, 22 Nov: real film clips, like Crazy Explain
                if progress:
                    progress('Matching trailer shots', 0, job['subject'])
                from . import trailers
                n = trailers.assign(job, plan, beats, SOURCES / f'pro_{slug(vid)}' / 'trailer', ff, log, banned=banned)
                note += f'; {n} sentences got a film clip from the trailer'
        elif provider == 'site':
            from . import sitecapture                          # owner, 22 Nov: a video about a website shows that website
            site = job.get('site') or sitecapture.url_in(job.get('extra_topic', ''))
            if site:
                if progress:
                    progress('Capturing the website', 0, site)
                try:
                    secs = sitecapture.capture(site, SOURCES / f'pro_{slug(vid)}' / 'site', portrait=job.get('format') == 'short')
                    note += f'; {sitecapture.assign(plan, beats, secs)} sentences show the website itself ({len(secs)} sections captured)'
                except Exception as e:
                    log('site capture failed', e)
                    note += f'; website capture failed: {str(e)[:80]}'
    on = sum(1 for b in beats if b['still'] or b['clip'])
    return {'beats': beats, 'on_topic': f'{on}/{len(beats)} sentences have a matching picture{note}'}


def dump(v):
    return json.dumps(v, indent=1, ensure_ascii=False)
