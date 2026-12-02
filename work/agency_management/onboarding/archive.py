"""Find real, reusable pictures for a shot BEFORE any script is written, and record the licence of each one.

Two free archives, no keys:

* NASA Image and Video Library (images-api.nasa.gov) - NASA media is generally not copyrighted in the US; the
  NASA media guidelines still apply (no endorsement, no NASA logo use). Recorded as ``licence = 'NASA media'``.
* Wikimedia Commons (commons.wikimedia.org) - every file carries its own licence; only files whose licence allows
  reuse (public domain or CC BY / CC BY-SA) are accepted, and the attribution text is kept for the description.

Requests carry only the search words - never anything about the owner or their channel - and a generic User-Agent.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

UA = 'VideoFactory/1.0 (+https://github.com/; onboarding asset check)'
FREE_LICENCES = re.compile(r'public domain|^pd|cc0|cc[ -]by(?:[ -]sa)?(?:[ -]\d|$| )', re.I)

Http = Callable[[str], dict]


@dataclass
class Asset:
    source: str           # nasa | commons
    title: str
    url: str              # full-size (or 1280 px) image to download
    page: str             # human page that documents the asset
    licence: str
    credit: str
    width: int | None = None
    height: int | None = None
    description: str = ''

    def to_dict(self) -> dict:
        return asdict(self)


TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}


def is_network(exc: BaseException) -> bool:
    """A failure of the connection or a temporarily overloaded service (worth retrying / waiting for), as opposed to a
    refusal that will not change by itself (403, 404, a licence problem)."""
    import socket
    import urllib.error
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in TRANSIENT_HTTP
    return isinstance(exc, (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError))


def _get(url: str, timeout: float = 20, tries: int = 3, sleep: Callable[[float], None] | None = None) -> dict:
    """GET JSON with bounded retries for connection failures and 408/429/5xx (1 s, then 3 s; a Retry-After up to 10 s
    is honoured). Anything else fails at once."""
    import time
    import urllib.error
    sleep = sleep or time.sleep
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as exc:
            if attempt == tries - 1 or not is_network(exc):
                raise
            wait = (1.0, 3.0)[min(attempt, 1)]
            if isinstance(exc, urllib.error.HTTPError) and str(exc.headers.get('Retry-After') or '').isdigit():
                wait = min(10.0, float(exc.headers['Retry-After']))
            sleep(wait)
    raise RuntimeError('unreachable')


def _clean(html: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', html or '')).strip()[:200]


def search_nasa(query: str, limit: int = 6, http: Http = _get) -> list[Asset]:
    data = http('https://images-api.nasa.gov/search?' + urllib.parse.urlencode({'q': query, 'media_type': 'image', 'page_size': 20}))
    out = []
    for item in (data.get('collection') or {}).get('items') or []:
        meta = (item.get('data') or [{}])[0]
        thumb = next((l.get('href') for l in item.get('links') or [] if l.get('rel') == 'preview'), None)
        if not thumb or not meta.get('nasa_id'):
            continue
        nid = meta['nasa_id']
        # the asset manifest holds the large rendition; "~medium" is a stable, CDN-served 1280 px variant
        big = thumb.replace('~thumb', '~medium') if '~thumb' in thumb else thumb
        out.append(Asset('nasa', _clean(meta.get('title')), big, f'https://images.nasa.gov/details/{urllib.parse.quote(nid)}',
                         'NASA media (not copyrighted in the US; NASA media guidelines apply)',
                         _clean(meta.get('photographer') or meta.get('center') or 'NASA'),
                         description=_clean(meta.get('description'))))
        if len(out) >= limit:
            break
    return out


def search_nasa_video(query: str, limit: int = 6, http: Http = _get) -> list[Asset]:
    """NASA video library, metadata only (title, description, page): what archive FILM exists for a subject, before
    anything is downloaded (Phase 8.10c visual inventory). The clip itself is fetched later by footage.nasa."""
    data = http('https://images-api.nasa.gov/search?' + urllib.parse.urlencode({'q': query, 'media_type': 'video', 'page_size': 20}))
    out = []
    for item in (data.get('collection') or {}).get('items') or []:
        meta = (item.get('data') or [{}])[0]
        nid = meta.get('nasa_id')
        if not nid:
            continue
        page = f'https://images.nasa.gov/details/{urllib.parse.quote(nid)}'
        out.append(Asset('nasa_video', _clean(meta.get('title')), page, page,
                         'NASA media (not copyrighted in the US; NASA media guidelines apply)',
                         _clean(meta.get('center') or 'NASA'), description=_clean(meta.get('description'))))
        if len(out) >= limit:
            break
    return out


COMMONS_API = 'https://commons.wikimedia.org/w/api.php?'
# Official Wikimedia routes on other hosts, used when commons.wikimedia.org itself cannot be reached (27 Nov: the local
# router refused its DNS name and the network reset TLS connections that name it, while every other Wikimedia host
# worked). Search: the Wikimedia API Portal's Commons search. Metadata: any Wikipedia's API serves Commons files
# through the shared file repository ("imagerepository": "shared") with the same licence fields. Files come from
# upload.wikimedia.org either way.
PORTAL_SEARCH = 'https://api.wikimedia.org/core/v1/commons/search/page?'
SHARED_REPO_API = 'https://en.wikipedia.org/w/api.php?'


def search_commons(query: str, limit: int = 6, http: Http = _get) -> list[Asset]:
    try:
        return _commons_assets(_commons_primary(query, http), limit)
    except Exception as exc:
        if not is_network(exc):
            raise
        return _commons_assets(_commons_via_portal(query, http), limit)


def _commons_primary(query: str, http: Http) -> list[dict]:
    params = {'action': 'query', 'format': 'json', 'generator': 'search', 'gsrsearch': f'{query} filetype:bitmap',
              'gsrnamespace': 6, 'gsrlimit': 20, 'prop': 'imageinfo', 'iiprop': 'url|extmetadata|size', 'iiurlwidth': 1280}
    data = http(COMMONS_API + urllib.parse.urlencode(params))
    return sorted(((data.get('query') or {}).get('pages') or {}).values(), key=lambda p: p.get('index', 0))


def _commons_via_portal(query: str, http: Http) -> list[dict]:
    found = http(PORTAL_SEARCH + urllib.parse.urlencode({'q': f'{query} filetype:bitmap', 'limit': 20}))
    titles = [str(p.get('key') or p.get('title')).replace('_', ' ') for p in found.get('pages') or [] if p.get('key')]
    if not titles:
        return []
    params = {'action': 'query', 'format': 'json', 'titles': '|'.join(titles[:20]), 'prop': 'imageinfo',
              'iiprop': 'url|extmetadata|size', 'iiurlwidth': 1280}
    data = http(SHARED_REPO_API + urllib.parse.urlencode(params))
    order = {t: k for k, t in enumerate(titles)}
    norm = {n.get('to'): n.get('from') for n in (data.get('query') or {}).get('normalized') or []}
    pages = [p for p in ((data.get('query') or {}).get('pages') or {}).values()
             if p.get('imagerepository') == 'shared']          # a Commons file, not a local Wikipedia upload
    return sorted(pages, key=lambda p: order.get(norm.get(p.get('title'), p.get('title')), 99))


def _commons_assets(pages: list[dict], limit: int) -> list[Asset]:
    out = []
    for p in pages:
        info = (p.get('imageinfo') or [{}])[0]
        meta = info.get('extmetadata') or {}
        licence = _clean((meta.get('LicenseShortName') or {}).get('value', ''))
        if not licence or not FREE_LICENCES.search(licence):
            continue                                    # unknown or non-free licence: never used
        if (meta.get('Restrictions') or {}).get('value'):
            continue                                    # trademark / personality rights flagged on the file page
        out.append(Asset('commons', _clean(p.get('title', '').removeprefix('File:')), info.get('thumburl') or info.get('url', ''),
                         info.get('descriptionurl', ''), licence, _clean((meta.get('Artist') or {}).get('value', '')) or 'Wikimedia Commons',
                         info.get('thumbwidth') or info.get('width'), info.get('thumbheight') or info.get('height'),
                         _clean((meta.get('ImageDescription') or {}).get('value', ''))))
        if len(out) >= limit:
            break
    return out


# Openverse licence codes that allow BOTH commercial use (a monetised channel) and editing (crops, moves, captions).
# "nc" (non-commercial) and "nd" (no derivatives) licences are never used.
OPENVERSE_OK = {'cc0', 'pdm', 'by', 'by-sa'}


def search_openverse(query: str, limit: int = 6, http: Http = _get) -> list[Asset]:
    """Openverse (WordPress Foundation) indexes ~800 million openly licensed images, Flickr Commons and museums
    included. Free, no key, rate limited."""
    data = http('https://api.openverse.org/v1/images/?' + urllib.parse.urlencode(
        {'q': query, 'page_size': 20, 'license': ','.join(sorted(OPENVERSE_OK)), 'mature': 'false'}))
    out = []
    for r in data.get('results') or []:
        code = str(r.get('license', '')).lower()
        if code not in OPENVERSE_OK or not r.get('url'):
            continue
        name = 'Public domain' if code in ('cc0', 'pdm') else f'CC {code.upper()} {r.get("license_version") or ""}'.strip()
        out.append(Asset('openverse', _clean(r.get('title')), r['url'], r.get('foreign_landing_url') or r.get('detail_url', ''),
                         name, _clean(r.get('creator')) or _clean(r.get('source')) or 'Openverse', r.get('width'), r.get('height')))
        if len(out) >= limit:
            break
    return out


STOP = {'the', 'a', 'an', 'of', 'in', 'on', 'or', 'and', 'as', 'at', 'to', 'for', 'from', 'with', 'by', 'its', 'shown',
        'photo', 'photograph', 'image', 'picture'}


# words that describe the KIND of record, not what is in it (a director's query is full of them)
GENERIC = {'nasa', 'mission', 'film', 'footage', 'archive', 'archival', 'original', 'onboard', 'in-flight', 'inflight',
           'documentary', 'report', 'record', 'equipment', 'artifact', 'verified', 'during', 'after', 'before', 'view',
           'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october',
           'november', 'december', 'contemporaneous', 'actual', 'real', 'authentic', 'still', 'shot', 'scene'}


def relaxed(query: str) -> list[str]:
    """The exact query, then shorter versions: specific archive phrases often match nothing, their key words do.
    Phase 8.10c (27 Nov Apollo): a director's query is a long sentence whose distinctive words come LAST ("NASA Apollo
    13 April 1970 ... improvised mailbox lithium hydroxide canister"); its first words alone ("NASA Apollo 13 April")
    find portraits and emblems. So the subject anchor is also tried with each distinctive word ("Apollo 13 mailbox")."""
    words = [w for w in re.findall(r"[\w'-]+", query) if w.lower() not in STOP]
    tries = [query, ' '.join(words[:4]), ' '.join(words[:3]), ' '.join(words[:2])]
    plain = [w for w in words if w.lower() not in GENERIC and not re.fullmatch(r'1[89]\d\d|20\d\d', w)]
    if len(words) > 6 and len(plain) > 3:          # a director's sentence, not a short archive phrase
        anchor = plain[:2]
        distinct = [w for w in plain[2:] if len(w) > 3 and w.lower() not in {a.lower() for a in anchor}]
        # a proper-noun pair stays together ("Lunar Module", "Mission Control"): one term, not two weak ones
        terms: list[str] = []
        for w in distinct:
            if terms and w[:1].isupper() and terms[-1][:1].isupper() and ' ' not in terms[-1] \
                    and f'{terms[-1]} {w}' in ' '.join(plain):
                terms[-1] = f'{terms[-1]} {w}'
            else:
                terms.append(w)
        focused = [' '.join(anchor + [w]) for w in terms[:10]]
        focused.insert(min(2, len(focused)), ' '.join(anchor + distinct[:2]))
        tries = tries[:1] + focused + tries[1:]
    return [q for q in dict.fromkeys(t.strip() for t in tries) if q]


def distinctive(query: str) -> set[str]:
    """The words of a shot query that say WHAT must be in the picture (not the kind of record, year or filler)."""
    flat = re.sub(r'[-_]+', ' ', query.lower())
    return {w for w in re.findall(r"[a-z][a-z']{3,}", flat) if w not in STOP and w not in GENERIC}


def _text(asset: Asset) -> str:
    text = re.sub(r'[-_]+', ' ', (asset.title + ' ' + asset.description).lower())
    return text + ' ' + re.sub(r'[^a-z0-9]', '', text)          # "mail box" also matches "mailbox"


def overlap(asset: Asset, keys: set[str], weights: dict[str, float] | None = None) -> float:
    """How much of what the shot needs appears in the picture's own title and description: each distinctive word,
    weighted by how rare it is among the candidates (a word every result has, like the mission name, tells nothing)."""
    text = _text(asset)
    return sum((weights or {}).get(k, 1.0) for k in keys if k in text)


def rarity(assets: list[Asset], keys: set[str]) -> dict[str, float]:
    texts = [_text(a) for a in assets]
    return {k: 1.0 / (1 + sum(1 for t in texts if k in t)) for k in keys}


def relevant(asset: Asset, query: str) -> bool:
    """The picture's own title must share a key word with what the shot needs. Broad archives return loosely related
    pictures (a grass-fire photo for a spacecraft fire); an unrelated picture is worse than an honest 'not found'."""
    # hyphens and underscores are spaces on both sides ("Ideal-X" must find "Ideal X", Containers pilot 27 Nov)
    flat = lambda t: re.sub(r'[-_]+', ' ', t.lower())
    keys = {flat(w) for w in re.findall(r"[\w'-]{4,}", query) if w.lower() not in STOP}
    title = flat(asset.title + ' ' + asset.description)
    return not keys or any(k in title for k in keys)


def find(query: str, prefer_nasa: bool = False, limit: int = 6, http: Http = _get) -> list[Asset]:
    """Reusable images for one shot. Archives are tried in order of fit; an archive that is down or blocked never hides
    the others' results; a query that finds nothing is retried with its key words; off-topic pictures are dropped."""
    # NASA only for space topics: its archive answers almost any short query with a space photo (a lunar crater
    # turned up in a spreadsheet tutorial on 21 Nov). Its own captions are trusted for space topics.
    order = (search_nasa, search_openverse, search_commons) if prefer_nasa else (search_openverse, search_commons)
    found: list[Asset] = []
    for q in relaxed(query):
        for search in order:
            try:
                found += [a for a in search(q, limit, http) if (prefer_nasa and a.source == 'nasa') or relevant(a, query)]
            except Exception:
                continue
            if len(found) >= limit:
                return found[:limit]
        if found:
            break
    return found[:limit]


def download(asset: Asset, folder: Path, name: str, fetch: Callable[[str], bytes] | None = None) -> Path:
    """Save one asset with its licence record next to it (``<name>.json``)."""
    fetch = fetch or (lambda url: urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=60).read())
    folder.mkdir(parents=True, exist_ok=True)
    data = fetch(asset.url)
    if len(data) < 5_000:
        raise ValueError(f'asset too small to be a usable picture: {asset.url}')
    ext = '.png' if data[:8] == b'\x89PNG\r\n\x1a\n' else '.jpg'
    path = folder / f'{name}{ext}'
    path.write_bytes(data)
    import time
    record = {**asset.to_dict(), 'retrieved_at': time.strftime('%Y-%m-%dT%H:%M:%S')}   # when the API stated the licence
    path.with_suffix('.json').write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding='utf-8')
    return path


def is_space_topic(text: str) -> bool:
    return bool(re.search(r'\b(nasa|apollo|space|rocket|orbit|moon|lunar|mars|astronaut|shuttle|satellite|iss|gemini|'
                          r'mercury|spacecraft|capsule|splashdown)\b', text, re.I))
