"""Items 1 + 2 - the pro storyboard: one or more shots per SENTENCE, each showing that sentence's own picture.

Opening (item 1): frame 0 is the strongest picture already moving (no fade), the hook text (2-6 words) is on screen
from frame 0, and the first cut comes at about 1.2 s. Pacing (shot length) and opening style come from variety.py.
Output has the same format as make_video.storyboard_v3, so comic_video.render draws it."""
import re
from pathlib import Path

from . import faces, variety

FIRST_CUT = 1.2


def sentence_spans(words, sentences, total):
    """Start/end time of each sentence from the word timings (words are in script order)."""
    spans, k = [], 0
    for s in sentences:
        n = len(s.split())
        start = words[k]['start'] if k < len(words) else (spans[-1][1] if spans else 0)
        k += n
        spans.append([start, None])
    for i in range(len(spans)):
        spans[i][1] = spans[i + 1][0] if i + 1 < len(spans) else total
    spans[0][0] = 0.0
    return spans


def build(job, plan, vis, narration, cv, mv, music, mood):
    short = job.get('format') == 'short'
    total = cv.duration(narration)
    words = cv.with_script_spelling(cv.spoken_words(narration, job.get('lang', 'en')), job['script'])
    sents = [b['text'] for b in plan['beats']]
    spans = sentence_spans(words, sents, total)
    a = variety.assign(job['id'])
    pace = variety.PACES[a['pacing']] if short else 4.5
    cards = list(job.get('cards') or [])
    # each card goes to the sentence it shares most words with
    norm = lambda s: set(re.findall(r'[a-z]{4,}', s.lower()))
    card_at = {}
    for c in cards[:max(1, len(sents) // 4)]:
        best = max(range(1, len(sents)), key=lambda i: len(norm(c['text']) & norm(sents[i])) - (i in card_at) * 99, default=None)
        if best is not None and best not in card_at:
            card_at[best] = c
    beats = []
    flip = 0
    for i, ((s0, s1), v) in enumerate(zip(spans, vis['beats'])):
        order = ('clip', 'still', 'still2') if v.get('trailer') else ('still', 'still2', 'clip')
        pics = [v[key] for key in order if v.get(key) and Path(v[key]).is_file()]
        if v.get('nomatch') or not pics:
            title = plan['beats'][i].get('title_words') or v.get('title_words') or ''
            if isinstance(title, list):
                title = ' '.join(map(str, title))
            text = title or ' '.join(re.sub(r'\*', '', v.get('text', '')).split()[:7])
            beat = {'mode': 'card', 'text': text, 'stamp': '', 'start': s0, 'end': s1, 'card_variant': i % 3}
            if i > 0 and (job.get('recipe_id') or 'film_commentary') == 'film_commentary':
                excerpt = re.sub(r'\*', '', sents[i]).strip()
                beat['graphic'] = (plan['beats'][i].get('graphic') or
                                   {'type': 'statement', 'text': excerpt, 'variant': i % 3})
            beats.append(beat)
            flip += 1
            continue
        # owner review 20 Nov: a face that will look smeared on screen is dropped when this sentence has another picture
        ow, oh = (1080, 1920) if short else (1920, 1080)
        sharp_pics = [p for p in pics if p and (p.lower().endswith('.mp4') or Path(p).name.startswith('compare_')
                                                or not faces.face_quality(p, ow, oh)['soft'])]
        if sharp_pics:
            pics = sharp_pics
        cuts = [s0]
        if i == 0 and len(pics) > 1 and s1 - s0 > FIRST_CUT + .4:
            cuts.append(min(FIRST_CUT, s1 - .4))
        n_more = max(1, round((s1 - cuts[-1]) / pace)) if len(pics) > 1 else 1
        step = (s1 - cuts[-1]) / n_more
        cuts += [cuts[-1] + step * k for k in range(1, n_more)]
        cuts = [c for c in cuts if c < s1 - .3] + [s1]
        for k in range(len(cuts) - 1):
            st, en = cuts[k], cuts[k + 1]
            g = plan['beats'][i].get('graphic') if i < len(plan['beats']) else None
            if g and k == len(cuts) - 2 and en - st > 1.6 and i not in card_at and (k > 0 or i > 0):
                # an animated card drawn here (year / counter / timeline / map); the image is only a placeholder
                beats.append({'mode': 'still', 'graphic': g, 'image': pics[0], 'start': st, 'end': en})
                continue
            if i in card_at and k == len(cuts) - 2 and en - st > 1.4:
                c = card_at.pop(i)
                bg = next((x for x in pics if x.lower().endswith(('.jpg', '.png', '.jpeg', '.webp'))), None)
                beats.append({'mode': 'card', 'text': c['text'], 'stamp': c.get('stamp', ''), 'start': st, 'end': en, 'bg': bg})
                continue
            p = pics[(k + (flip if len(pics) > 2 else 0)) % len(pics)]
            prev = beats[-1].get('image') or beats[-1].get('clip') if beats else None
            if p == prev and len(pics) > 1:              # never cut to the same picture (a cut must change the picture)
                p = pics[(pics.index(p) + 1) % len(pics)]
            if i == 0 and k == 0 and v.get('still') in pics:     # frame 0 is always the film itself, never stock footage
                p = v['still']
            if p.lower().endswith('.mp4'):
                beats.append({'mode': 'clip', 'clip': p, 'ss': 0 if k == 0 else 1.2, 'start': st, 'end': en})
            else:
                # owner, 22 Nov: "images keep moving" - only the opening shot moves (and gets the 3D depth move);
                # every other picture is held nearly still, so the cut on the next sentence is what moves the video
                beats.append({'mode': 'still', 'image': p, 'dir': 1 if len(beats) % 2 else -1, 'start': st, 'end': en,
                              'parallax': not beats, 'calm': bool(beats)})
        flip += 1
    if beats and beats[0]['mode'] == 'still':
        beats[0]['moving'] = True        # camera already in motion at frame 0 (no slow ease-in)
        # opening styles all start on the film picture; they differ in motion and sound only:
        # face = smooth push onto the face, action = a punch (shake + boom) at 0.35 s, evidence = punch + stamp sound
        if a['opening'] in ('action', 'evidence'):
            beats[0]['impact'] = [0.35]
        if a['opening'] == 'evidence':
            beats[0]['stamp_at'] = 0.35
    for b in beats:
        b['start'], b['end'] = round(b['start'], 2), round(b['end'], 2)
        mid = (b['start'] + b['end']) / 2          # which sentence each shot belongs to (for the visual review)
        b['sent'] = max([k for k, (s0, _) in enumerate(spans) if s0 <= mid] or [0])
    chapters = []
    if not short:      # long videos: chapters (also listed in the description) open with a lower-third title
        from . import publish_kit
        chapters = publish_kit.chapters(plan['beats'], [s0 for s0, _ in spans], total)
        for t, title in chapters[1:]:
            first = next((b for b in beats if b['start'] >= t - .05 and b['mode'] in ('still', 'clip')
                          and not b.get('graphic')), None)
            if first and first['start'] - t < 6:
                first['label'] = title.upper()
    slam_words = [w.strip().upper() for w in re.findall(r'\*(.+?)\*', job['script'])][:3]
    nz = lambda s: re.sub(r'[^a-z0-9]', '', s.lower())
    slams = []
    for w in slam_words:
        hit = next((x for x in words if nz(x['text']) == nz(w.split()[0]) and all(abs(x['start'] - s['at']) > 2 for s in slams)
                    and x['start'] > 2.8), None)        # never on top of the hook text
        if hit:
            slams.append({'text': w, 'at': round(max(0, hit['start'] - .05), 2), 'for': 1.4})
    return {'format': job['format'], 'lang': job.get('lang', 'en'), 'narration': narration, 'script': job['script'],
            'captions': short, 'music': music, 'mood': mood, 'beats': beats, 'slams': slams,
            'look': job.get('look') or mv.pick_look(job['id']), 'hook': plan['hook_text'].upper() if short else '',
            'pacing': a['pacing'], 'opening': a['opening'], 'chapters': [[round(t, 2), title] for t, title in chapters]}
