"""Verified, licensed visual sourcing (owner, 26 Nov, after the Apollo 13 pilot: every picture of both final cuts came
from web pages without a stated licence, and the film trailer was searched for a real-history topic).

* **Topic → source policy.** A factual topic (history, science, documentary) is pictured with authentic primary
  sources (NASA, Library of Congress, Wikimedia Commons, Openverse); Pixabay / Pexels only as labelled, supplementary
  B-roll for sentences that state no specific fact; fictional footage (film stills, trailers) never. A fiction /
  commentary topic keeps its film sources, but those carry no verified licence and are held at release.
* **Discovery is not a licence.** Google, Reddit, YouTube and other web pages only help to find things; an asset from
  them is ``unknown`` until its reuse rights are verified from the rights holder's own API or page.
* **Every selected asset has a record:** original source URL, page, creator, licence (normalised: commercial use,
  modification, attribution, share-alike), the attribution text, its role (authentic / illustrative / graphic /
  discovery / commentary) and the verification evidence (which API field said what, when).
* **Duplicates** are found across resizes, crops and enhancement (perceptual hash on an equalised picture, then ORB
  feature matching with a RANSAC homography for crops).
* **Release:** ``problems(folder)`` holds a video whose export uses an asset with an unknown or incompatible licence,
  fictional material in a factual video, or generic footage on a sentence that states a fact without the
  "illustrative" label. ``provenance.json`` is bound to the export's SHA-256 like QC and review.
* A small local cache (``work/sources/_provenance``) keeps verified records and archive search results, so a
  re-render or a review round does not search or verify the same thing again. No keys are ever stored in it.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

from sections.base import Problem

FILE = 'provenance.json'
CACHE_DAYS = 30
FACTUAL, FICTION, DEMO, ILLUSTRATED = 'factual', 'fiction', 'demo', 'illustrated'
AUTHENTIC, ILLUSTRATIVE, GRAPHIC, DISCOVERY, COMMENTARY = 'authentic', 'illustrative', 'graphic', 'discovery', 'commentary'
ARCHIVE_PROVIDERS = ('nasa', 'commons', 'loc', 'openverse')
STOCK_PROVIDERS = ('pixabay', 'pexels')
TAGS = {'en': 'ILLUSTRATIVE FOOTAGE', 'de': 'SYMBOLBILD'}


# ---------------------------------------------------------------- licences
@dataclass(frozen=True)
class Licence:
    id: str                    # pd | nasa | cc-by | cc-by-sa | pixabay | pexels | nc | nd | unknown
    name: str
    commercial: bool | None    # None = not known
    modify: bool | None
    attribution: bool
    share_alike: bool = False

    @property
    def compatible(self) -> bool:
        """Usable in a monetised, edited video without binding the video's own licence."""
        return self.commercial is True and self.modify is True and not self.share_alike

    def problem(self) -> str:
        if self.id == 'unknown':
            return 'licence unknown (no verified licence from the rights holder)'
        if self.commercial is False:
            return f'{self.name} does not allow commercial use'
        if self.modify is False:
            return f'{self.name} does not allow modified versions (crops, moves, captions)'
        if self.share_alike:
            return f'{self.name} is share-alike: it would bind the whole video to that licence'
        return ''


UNKNOWN = Licence('unknown', 'unknown', None, None, False)
_RULES: tuple[tuple[str, Licence], ...] = (
    (r'\b(nc|non[- ]?commercial)\b', Licence('nc', 'Creative Commons NonCommercial', False, None, True)),
    (r'\b(nd|no[- ]?deriv)', Licence('nd', 'Creative Commons NoDerivatives', True, False, True)),
    (r'\bby[- ]?sa\b|sharealike|share[- ]alike', Licence('cc-by-sa', 'CC BY-SA', True, True, True, share_alike=True)),
    (r'\bcc[- ]?by\b|creative commons attribution(?! ?-?share)', Licence('cc-by', 'CC BY', True, True, True)),
    (r'\bcc0\b|public domain|\bpdm\b|^pd\b|^pd-|\bpd-(usgov|nasa|old|art)',
     Licence('pd', 'Public domain', True, True, False)),
    (r'\bnasa\b', Licence('nasa', 'NASA media (US Government work, NASA media guidelines)', True, True, False)),
    (r'made here|original graphic|original artwork|own work', Licence('own', 'Original graphic made by the factory', True, True, False)),
    (r'pixabay', Licence('pixabay', 'Pixabay Content License', True, True, False)),
    (r'pexels', Licence('pexels', 'Pexels License', True, True, False)),
)


def licence(text: str | None) -> Licence:
    """Normalise the licence text a provider returned. Anything not recognised is unknown - never assumed free."""
    t = re.sub(r'\s+', ' ', str(text or '')).strip().lower()
    reserved = 'all rights reserved' in t or '©' in t or bool(re.search(r'\bcopyright(ed)?\b', t)) \
        and not re.search(r'not copyrighted|no known copyright|copyright[- ]free|public domain', t)
    ambiguous = re.search(r'no known (?:copyright )?restrictions|not (?:in |in the )?public domain', t)
    if not t or 'not stated' in t or 'unknown' in t or reserved or ambiguous:
        return UNKNOWN
    for pattern, lic in _RULES:
        if re.search(pattern, t):
            return lic
    return UNKNOWN


# ---------------------------------------------------------------- topics and policy
_FICTION = re.compile(r'\b(film|films|movie|movies|trailer|series|season|episode|sitcom|anime|manga|comic|comics|marvel|'
                      r'dc comics|superhero|villain|character|characters|actor|actress|cast|director|sequel|prequel|'
                      r'franchise|netflix|hbo|disney|pixar|fan theory|easter egg|plot|scene|canon|mcu|jedi|sith)\b', re.I)
_FACTUAL = re.compile(r'\b(1[5-9]\d\d|20[0-2]\d)\b|\b(history|historical|war|battle|empire|king|queen|president|'
                      r'missions?|nasa|astronauts?|spacecraft|rockets?|scientists?|discovered|discovery|experiments?|'
                      r'explo(?:sion|ded)|disasters?|expeditions?|archives?|museums?|century|ancient|real story|true story|'
                      r'documentary|invent(?:ed|ion|or)|engineers?|government|treaty|revolution)\b', re.I)
RECIPE_KIND = {'film_commentary': FICTION, 'archive_short': FACTUAL, 'pro_explainer_short': FACTUAL,
               'documentary_long': FACTUAL, 'motion_graphics': FACTUAL, 'animated_diagram': FACTUAL,
               'owner_demo': DEMO, 'screen_tutorial': DEMO, 'ai_image_story': ILLUSTRATED, 'ai_video': ILLUSTRATED}


def classify(job: dict[str, Any]) -> str:
    """factual | fiction | demo | illustrated.

    1. An explicit ``topic_kind`` (special order, channel plan) wins; 2. a chosen non-film recipe decides; 3. a film
    marker keeps the film channel's behaviour (the explicit film recipe, a release year in the film ``subject`` /
    ``story``, the nightly film writer's fields, or film words); 4. only clear factual words without any film marker
    make a topic factual. Checked against 44 real jobs of the film channel (26 Nov): all stay fiction."""
    explicit = str(job.get('topic_kind') or '').lower()
    if explicit in (FACTUAL, FICTION, DEMO, ILLUSTRATED):
        return explicit
    recipe = str(job.get('recipe_id') or '')
    if recipe and recipe != 'film_commentary' and recipe in RECIPE_KIND:
        return RECIPE_KIND[recipe]
    named = ' '.join(str(job.get(k) or '') for k in ('subject', 'story', 'series'))
    if recipe == 'film_commentary' or re.search(r'\b(19|20)\d\d\b', named) or job.get('hook_type') or job.get('series') \
            or job.get('story') or _FICTION.search(named + ' ' + str(job.get('title') or '')) \
            or isinstance(job.get('compare'), dict):
        return FICTION
    text = ' '.join(str(job.get(k) or '') for k in ('subject', 'title', 'script', 'extra_topic'))
    fiction, factual = len(_FICTION.findall(text)), len(_FACTUAL.findall(text))
    return FACTUAL if factual >= 2 and factual > fiction else FICTION


@dataclass(frozen=True)
class Policy:
    kind: str
    recipe_id: str
    primary: tuple[str, ...]          # providers whose assets may show what a sentence states
    supplementary: tuple[str, ...]    # B-roll, labelled illustrative, only on sentences that state no specific fact
    excluded: tuple[str, ...]         # never selected for this topic
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def policy(job: dict[str, Any]) -> Policy:
    kind = classify(job)
    long = job.get('format') == 'long'
    if kind == FACTUAL:
        recipe = str(job.get('recipe_id') or '')
        if recipe in ('', 'film_commentary') or RECIPE_KIND.get(recipe) != FACTUAL:
            recipe = 'documentary_long' if long else 'archive_short'
        return Policy(kind, recipe, ('archive', 'graphics'), ('stock',), ('film', 'trailer', 'site', 'web'),
                      'factual topic: authentic archive pictures first, labelled stock B-roll only for general sentences, '
                      'an original graphic when no licensed authentic picture exists; no film or trailer footage')
    if kind == FICTION:
        return Policy(kind, str(job.get('recipe_id') or 'film_commentary'), ('film', 'trailer', 'site', 'graphics'),
                      ('stock',), (), 'fiction / commentary topic: film sources have no verified licence and are held '
                      'at release until their reuse rights are verified')
    return Policy(kind, str(job.get('recipe_id') or ''), (), (), ('trailer',), f'{kind} topic: the recipe decides')


_PROPER = re.compile(r"(?<![.!?:]\s)(?<!^)\b[A-Z][a-zäöüß]+(?:\s[A-Z][a-zäöüß]+)*")
_COMMON_CAPS = {'I', 'The', 'A', 'An', 'In', 'On', 'At', 'It', 'This', 'That', 'They', 'We', 'You', 'He', 'She', 'But',
                'And', 'Die', 'Der', 'Das', 'Ein', 'Eine', 'Sie', 'Er', 'Es', 'Du', 'Und', 'Am', 'Im'}


def states_fact(beat: dict[str, Any]) -> bool:
    """A sentence that names a person, place, object, date or number states a fact: generic footage must not stand in
    for it. The plan may say so itself (``evidence``)."""
    if isinstance(beat.get('evidence'), bool):
        return bool(beat['evidence'])
    text = str(beat.get('text') or '')
    if re.search(r'\d', text):
        return True
    words = [w for w in _PROPER.findall(text) if w.split()[0] not in _COMMON_CAPS]
    if words:
        return True
    return bool(re.search(r'[A-Z]{2,}', text))


# ---------------------------------------------------------------- fiction signals
FICTION_HOSTS = re.compile(r'imdb\.|themoviedb|tmdb\.|rottentomatoes|fandom\.com|wikia\.|screenrant|cbr\.com|collider|'
                           r'movieweb|filmaffinity|letterboxd|moviestillsdb|film-grab|shotdeck|netflix|hbo|disneyplus|'
                           r'warnerbros|universalpictures|paramount|sonypictures|ytimg\.com|youtube\.com|youtu\.be|'
                           r'movie|cinema|filmstill|trailer', re.I)
FICTION_WORDS = re.compile(r'\b(movie|film still|still from|scene from|trailer|starring|actor|actress|re-?enactment|'
                           r'dramati[sz]ation|cast of|blu-?ray|dvd|screencap|screenshot from the film|'
                           r'tom hanks|kevin bacon|bill paxton|ed harris|gary sinise)\b', re.I)


def fiction_signals(record: dict[str, Any], image: Any = None) -> list[str]:
    """Why an asset looks like fictional / re-enacted material (empty = no sign). `image`: a PIL image, optional."""
    out = []
    if record.get('role') == COMMENTARY or str(record.get('provider')) in ('trailer', 'film') \
            or Path(str(record.get('file') or '')).name.startswith('trailer_'):
        out.append('taken from film or trailer material')
    url = ' '.join(str(record.get(k) or '') for k in ('source_url', 'page_url'))
    if FICTION_HOSTS.search(urlparse(str(record.get('source_url') or '')).netloc + ' ' + url):
        out.append('comes from a film, video or entertainment site')
    words = ' '.join(str(record.get(k) or '') for k in ('title', 'description', 'source_url', 'page_url'))
    if FICTION_WORDS.search(words):
        out.append(f'its description mentions "{FICTION_WORDS.search(words).group(0)}"')  # type: ignore[union-attr]
    if image is not None and letterboxed(image):
        out.append('cinemascope letterbox bars (a film frame)')
    return out


def letterboxed(image: Any) -> bool:
    """Equal flat black bars above and below a picture of ~2.2-2.5 : 1 - a film frame, not a photograph on black
    space (bars of a photograph are noisy and uneven)."""
    import numpy as np
    g = np.asarray(image.convert('L').resize((160, max(20, int(160 * image.height / image.width)))), dtype=np.float32)
    rows = g.mean(axis=1)
    flat = (rows < 14) & (g.std(axis=1) < 3)
    top = int(np.argmax(~flat)) if (~flat).any() else 0
    bottom = int(np.argmax(~flat[::-1])) if (~flat).any() else 0
    if top < 2 or bottom < 2 or abs(top - bottom) > max(2, .06 * len(rows)):
        return False
    content = len(rows) - top - bottom
    return content > 0 and 2.15 <= g.shape[1] / content <= 2.6


# ---------------------------------------------------------------- duplicates
def _gray(path_or_image: Any, size: int) -> Any:
    from PIL import Image, ImageOps
    import numpy as np
    img = path_or_image if hasattr(path_or_image, 'convert') else Image.open(path_or_image)
    g = ImageOps.equalize(img.convert('L'))
    g.thumbnail((size, size))
    return np.asarray(g, dtype=np.uint8)


def phash(path_or_image: Any) -> int:
    """64-bit DCT perceptual hash of the equalised picture (robust to resizing, compression and colour or contrast
    enhancement)."""
    import cv2
    import numpy as np
    from PIL import Image
    g = _gray(path_or_image, 256)
    small = np.asarray(Image.fromarray(g).resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float32)
    d = cv2.dct(small)[:8, :8].flatten()
    med = float(np.median(d[1:]))
    return int(''.join('1' if v > med else '0' for v in d), 2)


def _orb(path_or_image: Any) -> tuple[Any, Any]:
    import cv2
    orb = cv2.ORB_create(nfeatures=1200)  # type: ignore[attr-defined]
    return orb.detectAndCompute(_gray(path_or_image, 720), None)  # type: ignore[no-any-return]


def same_photo(a: Any, b: Any, cache: dict[str, Any] | None = None) -> bool:
    """True when two files show the same photograph - also resized, cropped (to ~40 % of the area), re-encoded or
    enhanced. Different photographs of a similar subject stay different."""
    cache = {} if cache is None else cache

    def get(x: Any, what: str, fn: Callable[[Any], Any]) -> Any:
        key = f'{what}:{x}' if isinstance(x, (str, Path)) else None
        if key is None:
            return fn(x)
        if key not in cache:
            cache[key] = fn(x)
        return cache[key]
    if bin(get(a, 'p', phash) ^ get(b, 'p', phash)).count('1') <= 10:
        return True
    import cv2
    import numpy as np
    (ka, da), (kb, db) = get(a, 'o', _orb), get(b, 'o', _orb)
    if da is None or db is None or len(ka) < 30 or len(kb) < 30:
        return False
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m for m, *rest in (p for p in pairs if len(p) == 2) if m.distance < .75 * rest[0].distance]
    if len(good) < 25:
        return False
    src = np.array([ka[m.queryIdx].pt for m in good], dtype=np.float32).reshape(-1, 1, 2)
    dst = np.array([kb[m.trainIdx].pt for m in good], dtype=np.float32).reshape(-1, 1, 2)
    h, mask = cv2.findHomography(src, dst, cv2.RANSAC, 6.0)
    if h is None or mask is None:
        return False
    keep = mask.ravel().astype(bool)
    inliers = int(keep.sum())
    if inliers < 20 or inliers < .35 * len(good):
        return False
    scale = float(np.sqrt(abs(np.linalg.det(h[:2, :2]))))
    if not .15 <= scale <= 6.5:                  # degenerate or absurd mapping: matches on a logo, text or noise
        return False

    def spread(pts: Any, x: Any) -> float:
        # area the matches cover, relative to the picture's content (not its black space or plain background)
        g = get(x, 'g', lambda y: _gray(y, 720))
        lit = max(.05, float((g > 40).mean()))
        area = float(cv2.contourArea(cv2.convexHull(pts[keep].reshape(-1, 2))))
        return area / float(g.shape[0] * g.shape[1]) / lit
    return max(spread(src, a), spread(dst, b)) >= .12


def duplicates(files: Iterable[str]) -> list[tuple[str, str]]:
    """Pairs of different files in `files` that show the same photograph."""
    stills = [f for f in dict.fromkeys(files) if Path(f).suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp') and Path(f).is_file()]
    cache: dict[str, Any] = {}
    return [(x, y) for i, x in enumerate(stills) for y in stills[i + 1:] if same_photo(x, y, cache)]


# ---------------------------------------------------------------- records
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _provider_of(text: str) -> str:
    t = text.lower()
    for name, pattern in (('nasa', r'nasa'), ('commons', r'commons|wikimedia'), ('loc', r'loc\.gov|library of congress|^loc$'),
                          ('openverse', r'openverse|flickr'), ('pixabay', r'pixabay'), ('pexels', r'pexels')):
        if re.search(pattern, t):
            return name
    return ''


def record_for(path: str | Path) -> dict[str, Any]:
    """Everything known about one file of the final cut, from the records written when it was downloaded:
    ``<file>.json`` (archive download: provider, page, licence, credit), ``Footage_Record.json`` (stock / NASA clips),
    ``Source_Record.json`` (web discovery: URL only), trailer / site / comparison files, or our own graphics."""
    p = Path(path)
    name = p.name
    base: dict[str, Any] = {'file': name, 'path': str(p), 'title': '', 'description': '', 'creator': '', 'source_url': '',
                            'page_url': '', 'provider': '', 'licence_text': '', 'verification': {'method': 'none'}}
    side = _read(p.with_suffix('.json')) if p.suffix.lower() != '.json' else None
    if isinstance(side, dict) and not side.get('url') and licence(str(side.get('licence') or '')).id == 'own':
        base.update(provider='graphic', title=str(side.get('title') or 'original graphic'), creator=str(side.get('credit') or 'made here'),
                    licence_text=str(side.get('licence')), verification={'method': 'own_work', 'note': 'drawn by the factory'})
    elif isinstance(side, dict) and (side.get('licence') or side.get('url')):
        provider = str(side.get('source') or _provider_of(str(side.get('page') or side.get('url'))))
        base.update(provider=provider, title=str(side.get('title') or ''), description=str(side.get('description') or ''),
                    creator=str(side.get('credit') or ''), source_url=str(side.get('url') or ''),
                    page_url=str(side.get('page') or ''), licence_text=str(side.get('licence') or ''))
        if provider in ARCHIVE_PROVIDERS and side.get('licence'):
            base['verification'] = {'method': 'provider_api', 'provider': provider, 'field': 'licence',
                                    'value': side.get('licence'), 'page': side.get('page') or ''}
    elif p.parent.name == 'graphics' or name.startswith(('graphic', 'card_')):
        base.update(provider='graphic', title='original graphic', creator='made here', licence_text='made here',
                    verification={'method': 'own_work', 'note': 'drawn by the factory (graphics.py)'})
    elif name.startswith('trailer_'):
        base.update(provider='trailer', title='official film trailer', licence_text='film studio copyright')
    elif name.startswith(('site_', 'compare_')):
        base.update(provider='site' if name.startswith('site_') else 'film', licence_text='')
    else:
        for rec_name in ('Footage_Record.json', 'Source_Record.json'):
            rows = _read(p.parent / rec_name)
            row = next((r for r in rows if isinstance(r, dict) and r.get('file') == name), None) if isinstance(rows, list) else None
            if not row:
                continue
            if rec_name == 'Footage_Record.json':
                provider = _provider_of(str(row.get('id') or '') + ' ' + str(row.get('source') or ''))
                base.update(provider=provider, creator=str(row.get('credit') or ''), source_url=str(row.get('url') or row.get('source') or ''),
                            page_url=str(row.get('source') or ''), licence_text=str(row.get('licence') or ''),
                            title=str(row.get('query') or ''))
                if provider and row.get('licence'):
                    base['verification'] = {'method': 'provider_api', 'provider': provider, 'field': 'licence',
                                            'value': row.get('licence'), 'id': row.get('id'), 'page': row.get('source') or ''}
            else:
                base.update(provider='web', source_url=str(row.get('url') or ''), page_url=str(row.get('page') or ''),
                            title=str(row.get('story') or ''), licence_text='')
            break
    return _finish(base)


def _finish(rec: dict[str, Any]) -> dict[str, Any]:
    lic = licence(rec.get('licence_text'))
    verified = rec.get('verification', {}).get('method') == 'provider_api'
    if not verified and rec.get('provider') != 'graphic':
        lic = UNKNOWN
    provider = str(rec.get('provider'))
    role = (AUTHENTIC if provider in ARCHIVE_PROVIDERS else ILLUSTRATIVE if provider in STOCK_PROVIDERS
            else COMMENTARY if provider in ('trailer', 'film') else GRAPHIC if provider == 'graphic' else DISCOVERY)
    rec.update(role=role, licence={**asdict(lic), 'compatible': lic.compatible}, attribution=attribution(rec, lic))
    return rec


def attribution(rec: dict[str, Any], lic: Licence) -> str:
    if lic.id == 'nasa':
        return f"{rec.get('title') or 'Image'} - Credit: NASA"
    if not lic.attribution:
        return ''
    who = rec.get('creator') or 'unknown author'
    return f"\"{rec.get('title') or rec.get('file')}\" by {who}, {lic.name} ({rec.get('page_url') or rec.get('source_url')})"


# ---------------------------------------------------------------- cache
class Cache:
    """Local cache: verified asset records by source URL, and archive search results by provider + query."""

    def __init__(self, root: Path, days: float = CACHE_DAYS, clock: Callable[[], float] = time.time) -> None:
        self.root, self.ttl, self.clock = Path(root), days * 86400, clock

    def _file(self, kind: str, key: str) -> Path:
        return self.root / kind / (hashlib.sha256(key.encode('utf-8')).hexdigest()[:32] + '.json')

    def get(self, kind: str, key: str) -> Any:
        data = _read(self._file(kind, key))
        if not isinstance(data, dict) or self.clock() - float(data.get('at') or 0) > self.ttl:
            return None
        return data.get('value')

    def put(self, kind: str, key: str, value: Any) -> None:
        f = self._file(kind, key)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix('.tmp')
        tmp.write_text(json.dumps({'at': self.clock(), 'key': key, 'value': value}, ensure_ascii=False), encoding='utf-8')
        tmp.replace(f)

    def search(self, provider: str, query: str, run: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
        hit = self.get('search', f'{provider}|{query.lower().strip()}')
        if isinstance(hit, list):
            return hit
        found = run()
        self.put('search', f'{provider}|{query.lower().strip()}', found)
        return found


# ---------------------------------------------------------------- the export's provenance
def used_files(storyboard: dict[str, Any]) -> list[dict[str, Any]]:
    """[{file, beats: [sentence numbers], tagged: bool}] for every picture or clip in the final cut."""
    out: dict[str, dict[str, Any]] = {}
    for b in storyboard.get('beats') or []:
        if not isinstance(b, dict):
            continue
        for key in ('image', 'clip', 'bg'):
            f = b.get(key)
            if isinstance(f, str) and f and not (key == 'image' and b.get('graphic')):   # a graphic beat shows the graphic
                row = out.setdefault(f, {'file': f, 'beats': [], 'tagged': True})
                if isinstance(b.get('sent'), int):
                    row['beats'].append(b['sent'])
                row['tagged'] = row['tagged'] and bool(b.get('tag'))
    return list(out.values())


def build(folder: Path, job: dict[str, Any], plan: dict[str, Any], video_sha256: str) -> dict[str, Any]:
    """provenance.json for one export: policy, every used asset with its record, duplicates, and the problems."""
    folder = Path(folder)
    pol = policy(job)
    sb = _read(folder / 'storyboard.json')
    sb = sb if isinstance(sb, dict) else {}
    beats = plan.get('beats') or []
    assets = []
    for use in used_files(sb):
        rec = record_for(use['file'])
        facts = [i for i in use['beats'] if 0 <= i < len(beats) and states_fact(beats[i])]
        rec.update(sentences=use['beats'], fact_sentences=facts, tagged=use['tagged'])
        if pol.kind == FACTUAL:
            rec['fiction_signals'] = fiction_signals(rec, _image(use['file']))
        assets.append(rec)
    dups = duplicates([a['path'] for a in assets])
    out = {'video_sha256': video_sha256, 'policy': pol.to_dict(), 'assets': assets,
           'duplicates': [[Path(x).name, Path(y).name] for x, y in dups], 'made_at': time.time()}
    out['problems'] = [p.what for p in _problems(out)]
    return out


def _image(path: str) -> Any:
    try:
        from PIL import Image
        if Path(path).suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp'):
            with Image.open(path) as img:
                return img.convert('RGB')
    except OSError:
        return None
    return None


def _problems(prov: dict[str, Any]) -> list[Problem]:
    found = []
    kind = (prov.get('policy') or {}).get('kind')
    for a in prov.get('assets') or []:
        lic = a.get('licence') or {}
        method = a.get('verification', {}).get('method')
        normalized = licence(a.get('licence_text')) if method in ('provider_api', 'own_work') else UNKNOWN
        if not lic.get('compatible') or not normalized.compatible:
            why = normalized.problem() \
                or 'licence not verified'
            src = urlparse(str(a.get('source_url') or '')).netloc or a.get('provider') or 'unknown source'
            found.append(Problem('hold', f"Picture {a.get('file')}: {why} (from {src})",
                                 'Replace it with an asset whose licence is verified (archive or free stock API), or an original graphic.'))
        if kind == FACTUAL and (a.get('fiction_signals') or a.get('role') == COMMENTARY):
            found.append(Problem('hold', f"Picture {a.get('file')} looks like fictional or re-enacted material in a factual video: "
                                         f"{'; '.join(a.get('fiction_signals') or ['film source'])}",
                                 'Use an authentic archive picture or an original graphic.'))
        if kind == FACTUAL and a.get('role') in (ILLUSTRATIVE, DISCOVERY) and a.get('fact_sentences') and not a.get('tagged'):
            found.append(Problem('hold', f"Generic footage {a.get('file')} stands in for a sentence that states a fact, without the "
                                         'illustrative label', 'Use an authentic picture, an original graphic, or label it as illustrative.'))
    for x, y in prov.get('duplicates') or []:
        found.append(Problem('warning', f'{x} and {y} show the same photograph', 'Replace one of them.'))
    return found


def problems(folder: Path, video_sha256: str | None = None) -> list[Problem]:
    """Require an export-bound licence ledger for either professional pipeline."""
    folder = Path(folder)
    pro = any((folder / marker).is_file() for marker in ('visuals.json', 'creative_profile.json', 'asset_decisions.json'))
    if not pro or not (folder / 'video.mp4').is_file():
        return []
    prov = _read(folder / FILE)
    if not isinstance(prov, dict):
        return [Problem('hold', 'No licence record (provenance.json) for this export',
                        'Render the video again: the render records the source and licence of every picture.')]
    digest = video_sha256 or sha256(folder / 'video.mp4')
    if prov.get('video_sha256') != digest:
        return [Problem('hold', 'The licence record belongs to another render of this video', 'Render the video again.')]
    return _problems(prov)


def doe_fixture_asset_problem(path: Path, record: dict[str, Any], admitted_hash: str) -> str | None:
    """Read-only private illustration admission against a separately reviewed record hash."""
    serialized = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    if not admitted_hash or hashlib.sha256(serialized.encode('utf-8')).hexdigest() != admitted_hash:
        return 'asset provenance is not pinned to an admitted record'
    if (record.get('recipe'), record.get('scope'), record.get('rights_status')) != (
        'original_illustration', 'private_fixture', 'cleared'
    ):
        return 'asset has no explicit private fixture clearance'
    if record.get('origin') not in ('original_stand_in', 'licensed_reusable') or record.get('media_kind') not in (
        'illustration', 'environment', 'prop'
    ):
        return 'only original stand-ins and individually licensed reusable artwork are eligible'
    if record.get('depiction') != 'original_or_generic' or record.get('presented_as') != 'illustration':
        return 'depiction must be identified as original illustration'
    if not all(isinstance(record.get(key), str) and record[key].strip()
               for key in ('source', 'creator', 'permission_reference', 'sha256')):
        return 'asset provenance is incomplete'
    if path.suffix.lower() not in ('.png', '.svg', '.webp', '.jpg', '.jpeg'):
        return 'unsupported illustration file type'
    try:
        if not path.is_file() or sha256(path) != record['sha256']:
            return 'asset is missing or changed'
    except OSError:
        return 'asset is unreadable'
    return None
