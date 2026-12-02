"""Phase 8.10c visual feasibility research (owner, 27 Nov): before the director plans a single shot, the factory asks
the archives what REALLY exists for this story - licensed, downloadable photographs and NASA archive film, metadata
only (nothing is downloaded here) - and hands that verified inventory to the director. The director then plans
around real assets instead of imagining shots no archive can provide (Apollo: a "Mission Report passage" photo;
Wonder Woman: comic pages and 1917 journal bylines).

* Seeds: the research brief first (job broll / beat visual hints, photo numbers, named people), then the subject
  anchor with each beat's distinctive words.
* Search: the existing cached archive search (recipe_sources._search, one disk cache) - a replan reuses it at no cost;
  an archive that fails is skipped for the rest of the build and recorded.
* Inventory: every licensed result relevant to the story, scored against each beat (rare distinctive words weigh
  more); assets matching a brief hint are marked and ranked first.
* Coverage: a story whose beats cannot be covered by real assets plus the allowed share of original graphics is
  rejected BEFORE any AI is asked to plan it (recovery: simplify the angle or a new topic).
Licence and relevance checks of the visuals stage (the AI picture critic) are unchanged: the inventory only decides
what to look at, never what is accepted."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from onboarding import archive


FILE = 'visual_inventory.json'
REVISION = 2
MAX_SEEDS = 18
PER_QUERY = 6
MAX_ASSETS = 40
MIN_BEAT_SCORE = 0.25


def _words(text):
    return [w for w in re.findall(r"[\w'’-]+", str(text or '')) if w.lower() not in archive.STOP]


def _short(text, n=6):
    """The distinctive words of a hint, shortened to a query an archive search engine can answer."""
    keep = [w for w in _words(text) if w.lower() not in archive.GENERIC and len(w) > 2
            and w.lower() not in ('original', 'labelled', 'labeled', 'graphic', 'checked', 'licence', 'license',
                                  'public', 'domain', 'wikimedia', 'commons', 'library', 'congress', 'photo', 'only')]
    return ' '.join(keep[:n])


ROMAN = {str(i): r for i, r in enumerate(['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X', 'XI', 'XII',
                                           'XIII', 'XIV', 'XV', 'XVI', 'XVII', 'XVIII', 'XIX', 'XX']) if i}
GRAPHIC_HINT = re.compile(r'\b(graphic|diagram|timeline|card|qualitative|readings|mock-up|outline|silhouette)\b', re.I)


def topic_names(pro):
    """The story's real subjects: proper names of the script (not sentence starts), with a number that follows them
    ("Apollo 13") - the anchor every search and every inventory asset must share."""
    from sections.writing import editorial_guard as guard
    script = str(pro.get('script') or '')
    out = []
    for n in guard.names(script):
        m = re.search(re.escape(n) + r'\s+(\d{1,3})\b', script)
        out.append(f'{n} {m.group(1)}' if m else n)
    counts = {n: len(re.findall(re.escape(n), script)) for n in out}
    calendar = {'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october',
                'november', 'december', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'}
    keep = [n for n in dict.fromkeys(out) if len(n) > 2 and n.upper() != n and n.split()[0].lower() not in calendar]
    keep = [n for n in keep if not any(n != o and re.search(r'\b' + re.escape(n) + r'\b', o) for o in keep)]   # "Woman" in "Wonder Woman"
    return sorted(keep, key=lambda n: (-counts[n], -len(n.split())))


def mentions(text, names):
    t = ' ' + re.sub(r'\s+', ' ', str(text or '').lower()) + ' '
    for n in names:
        variants = {n.lower()}
        m = re.fullmatch(r'(.+) (\d{1,2})', n)
        if m and m.group(2) in ROMAN:
            variants.add(f'{m.group(1).lower()} {ROMAN[m.group(2)].lower()}')
        if any(re.search(r'(?<![\w-])' + re.escape(v) + r'(?![\w-])', t) for v in variants):
            return True
    return False


def seeds(pro, beats):
    """Search terms, research brief first: photo numbers, named subjects, the brief's PICTURE hints (graphic
    descriptions are not searches), then the main subject with each beat's distinctive words."""
    names = topic_names(pro)
    anchor = names[0] if names else ' '.join(_words(pro.get('title'))[:2])
    hints = [str(h) for h in (pro.get('broll') or [])] + [str(b.get('visual') or '') for b in beats]
    brief = pro.get('brief') if isinstance(pro.get('brief'), dict) else {}
    hints.append(str(brief.get('visual_feasibility') or ''))
    # 28 Nov Comics Code: an editorial revision dropped "Fredric Wertham" from the script, and the inventory lost the
    # brief's own verified subjects (Wertham, Kefauver) - the research brief names subjects too, and they count
    for n in topic_names({'script': '. '.join(re.sub(r'\s*[,;:()]\s*', ' and ', h) for h in hints)}):   # list items apart
        if n not in names and len(n.split()) >= 2 and not GRAPHIC_HINT.search(n):     # names, not loose words
            names.append(n)
    photo_hints = [h for h in hints if h.strip() and not (GRAPHIC_HINT.search(h) and not re.search(r'\b(photo|film|footage)', h, re.I))]
    out = []
    for h in hints:
        out += re.findall(r'\b(?:AS\d{2}-\d{2,3}-\d{3,5}|S\d{2}-\d{4,6})\b', h)           # NASA photo numbers
    out += names[:5]
    for h in photo_hints:
        q = _short(re.sub(r'\(.*?\)|;.*$', '', h))
        if q:
            out.append(q if mentions(q, names) else f'{anchor} {q}'.strip())
    for b in beats:
        distinct = [w for w in _words(b.get('text')) if w.lower() not in archive.GENERIC and len(w) > 3
                    and not mentions(w, names)]
        if distinct:
            out.append(f"{anchor} {' '.join(distinct[:2])}".strip())
    terms = [q for q in dict.fromkeys(' '.join(o.split()[:7]).strip() for o in out) if q][:MAX_SEEDS]
    return terms, anchor, photo_hints, names


def _beat_score(asset, beat_text, weights):
    keys = archive.distinctive(beat_text)
    return archive.overlap(asset, keys, weights)


def build(pro, beats, search, space=False, providers=None):
    """-> inventory dict. `search(provider, term, count)` is the cached archive search; nothing is downloaded."""
    terms, anchor, hints, names = seeds(pro, beats)
    if providers is None:
        providers = ([archive.search_nasa, archive.search_nasa_video] if space else []) + \
            [archive.search_commons, archive.search_openverse]
    down, errors, found, seen = set(), {}, [], set()
    for term in terms:
        for provider in providers:
            if provider in down:
                continue
            try:
                results = search(provider, term, PER_QUERY)
            except Exception as exc:                       # recorded, never hides the other archives' results
                errors[getattr(provider, '__name__', 'archive')] = f'{type(exc).__name__}: {str(exc)[:120]}'
                down.add(provider)
                continue
            for a in results:
                # the asset must name one of the story's subjects ("Apollo 13", not any Apollo; "Marston")
                if a.url in seen or not mentions(a.title + ' ' + a.description, names or [anchor]):
                    continue
                seen.add(a.url)
                found.append((term, a))
    assets = [a for _, a in found]
    beat_keys = {str(b.get('id')): str(b.get('text') or '') + ' ' + str(b.get('visual') or '') for b in beats}
    weights = archive.rarity(assets, set().union(*(archive.distinctive(t) for t in beat_keys.values())) if beat_keys else set())
    # a brief hint that names a subject ("photo of William Moulton Marston") only matches assets OF that subject
    hint_specs = [(archive.distinctive(h), [n for n in names if mentions(h, [n])]) for h in hints if h.strip()]
    hint_weights = archive.rarity(assets, set().union(*(k for k, _ in hint_specs)) if hint_specs else set())
    rows = []
    for term, a in found:
        scores = {bid: round(_beat_score(a, t, weights), 3) for bid, t in beat_keys.items()}
        numbers = re.findall(r'\b(?:AS\d{2}-\d{2,3}-\d{3,5}|S\d{2}-\d{4,6})\b', a.title + ' ' + a.description)
        from_brief = bool(set(numbers) & set(re.findall(r'\b(?:AS\d{2}-\d{2,3}-\d{3,5}|S\d{2}-\d{4,6})\b', ' '.join(hints)))) \
            or any((not subj or mentions(a.title + ' ' + a.description, subj)) and archive.overlap(a, k, hint_weights) >= 0.5
                   for k, subj in hint_specs)
        rows.append({'kind': 'film' if a.source == 'nasa_video' else 'photo', 'source': a.source, 'title': a.title[:160],
                     'description': a.description[:300], 'licence': a.licence, 'credit': a.credit, 'page': a.page,
                     'url': a.url, 'found_with': term, 'from_brief': from_brief,
                     'beats': sorted([b for b, sc in scores.items() if sc >= MIN_BEAT_SCORE], key=lambda b: -scores[b]),
                     'best_score': max(scores.values(), default=0.0)})
    rows.sort(key=lambda r: (not r['from_brief'], -r['best_score']))
    rows = rows[:MAX_ASSETS]
    for i, r in enumerate(rows, 1):
        r['id'] = f'v{i:02d}'
    coverage = {bid: [r['id'] for r in rows if bid in r['beats']] for bid in beat_keys}
    return {'revision': REVISION, 'anchor': anchor, 'subjects': names, 'queries': terms, 'provider_errors': errors, 'assets': rows,
            'coverage': coverage, 'seed_hash': seed_hash(pro, beats)}


def seed_hash(pro, beats):
    return hashlib.sha256(json.dumps([seeds(pro, beats)[0], REVISION], ensure_ascii=False).encode()).hexdigest()[:16]



def coverage_problem(inv, beats, graphic_share_max=0.3):
    """Early rejection: more uncovered beats than original graphics may carry, or almost nothing real at all."""
    uncovered = [str(b.get('id')) for b in beats if not inv['coverage'].get(str(b.get('id')))]
    allowed = max(1, int(len(beats) * graphic_share_max + 0.5))
    real = len(inv['assets'])
    if real < 2:
        return f'only {real} licensed archive asset(s) found for this story - not enough to film it'
    if len(uncovered) > allowed:
        return (f'no licensed archive asset matches beat(s) {", ".join(uncovered)}; original graphics may carry at most '
                f'{allowed} beat(s) ({graphic_share_max:.0%} of the runtime)')
    return None


def for_director(inv):
    """The compact view the director plans from (ids, kind, what it shows, which beats it fits, brief priority)."""
    return [{'id': r['id'], 'kind': r['kind'], 'source': r['source'], 'title': r['title'],
             'shows': r['description'][:180], 'fits_beats': r['beats'][:4], 'from_brief': r['from_brief']}
            for r in inv['assets']]


def load(folder):
    try:
        return json.loads((Path(folder) / FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def asset(inv, ref):
    """The inventory row as an archive.Asset (for the cached download of exactly that file)."""
    row = next((r for r in (inv or {}).get('assets') or [] if r.get('id') == ref), None)
    if not row:
        return None, None
    return row, archive.Asset(row['source'], row['title'], row['url'], row['page'], row['licence'], row['credit'],
                              description=row.get('description') or '')
