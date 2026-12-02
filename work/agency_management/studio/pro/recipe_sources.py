"""Ordered per-beat media providers. Source weights bound each provider's candidate count."""
import json
import subprocess
from pathlib import Path

from onboarding import archive
from . import graphics, owner_media
from .. import legacy


def loc(query, limit):
    from urllib.parse import urlencode
    data = archive._get("https://www.loc.gov/photos/?" + urlencode(dict(fo="json", q=query, c=limit)))
    out = []
    for item in data.get("results", []):
        rights = str(item.get("rights", "") or item.get("rights_information", ""))
        if not archive.FREE_LICENCES.search(rights):
            continue
        urls = item.get("image_url") or []
        if urls:
            out.append(archive.Asset("loc", item["title"], urls[-1], item["id"], rights, "Library of Congress"))
    return out


def _cache():
    from sections.pictures import provenance
    return provenance.Cache(legacy.PROJECT / "work" / "sources" / "_provenance")


SEARCH_REVISION = 2


def _search(cache, provider, term, count):
    """Archive search through the local cache (owner, 26 Nov: repeated searches cost time and API calls)."""
    name = getattr(provider, "__name__", "archive")
    # the revision is part of the key: results cached before a search fix (27 Nov: Commons descriptions were not
    # read) must not hide what the fixed search finds
    rows = cache.search(f"{name}@{SEARCH_REVISION}", f"{term}|{count}", lambda: [a.to_dict() for a in provider(term, count)])
    return [archive.Asset(**r) for r in rows]


def _fetch(cache, asset, folder, name):
    """Download once: a file already fetched for the same source URL (and still on disk) is copied with its record."""
    import shutil
    hit = cache.get("asset", asset.url)
    # 26 Nov pilot: the cache pointed at a path that a later search had overwritten (files are named by position), so
    # another picture's bytes were copied under this asset's record. A hit now counts only if the bytes still match.
    if (isinstance(hit, dict) and Path(str(hit.get("path"))).is_file() and hit.get("sha256")
            and _sha(Path(hit["path"])) == hit["sha256"]):
        folder.mkdir(parents=True, exist_ok=True)
        src = Path(hit["path"])
        dst = folder / f"{name}{src.suffix}"
        if src.resolve() != dst.resolve():
            shutil.copyfile(src, dst)
        dst.with_suffix(".json").write_text(json.dumps(asset.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
        return dst
    path = archive.download(asset, folder, name)
    cache.put("asset", asset.url, {"path": str(path), "sha256": _sha(path)})
    return path


def _sha(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


PROVIDER_ERRORS: dict = {}     # provider -> last failure in this process (read by the visuals stage)


def unreachable(space: bool = False, http=None) -> dict:
    """Archives that cannot be reached right now because of the NETWORK (connection, timeout, 429/5xx after the
    bounded retries) - a refusal such as the Library of Congress's 403 is not a network state and is not listed.
    One tiny live search per archive, never cached."""
    providers = [archive.search_commons, loc, archive.search_openverse] + ([archive.search_nasa] if space else [])
    down = {}
    for provider in providers:
        try:
            provider("harbor", 1, http) if http else provider("harbor", 1)
        except Exception as exc:  # noqa: BLE001 - classified
            if archive.is_network(exc):
                down[provider.__name__] = f"{type(exc).__name__}: {str(exc)[:120]}"
    return down


def archives(beat, count, folder, **_):
    """Authentic primary-source pictures: NASA (space topics), Library of Congress, Wikimedia Commons, Openverse -
    each with the licence its own API states (archive.py records it next to the file)."""
    query = beat.get("still_query") or beat["text"]
    providers = [archive.search_commons, loc, archive.search_openverse]
    if archive.is_space_topic(query + " " + _.get("job", {}).get("subject", "")):
        providers.insert(0, archive.search_nasa)
    paths = []
    seen = set()
    cache = _cache()
    subject = _.get("job", {}).get("subject", "")
    # documentary_v2 (Phase 8.7): full-frame vertical shots need about 1920 px - ask for the larger rendition first
    hi_res = _.get("job", {}).get("profile") == "documentary_v2"
    queries = [query, subject, *archive.relaxed(query)]
    down = set()        # an archive that failed is not asked again for this shot's other search terms (still recorded)
    # Phase 8.10c (27 Nov Apollo): the first six results of broad terms ("Apollo 13 Aquarius": a mirror, a plaque) used to
    # fill the shot before the distinctive terms ("Apollo 13 canister": the mailbox rig) were ever asked. Candidates of
    # every term are gathered first, ranked by how many of the shot's distinctive words their own title/description
    # contain, and only the best are downloaded. The relevance and licence checks are unchanged.
    found = []
    for term in dict.fromkeys(q for q in queries if q):
        for provider in providers:
            if provider in down:
                continue
            try:
                results = _search(cache, provider, term, count)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                # 26 Nov pilots: Library of Congress answered 403 and Wikimedia Commons did not resolve - silently
                # skipped, so "no picture" looked like "nothing exists". Every provider failure is now recorded.
                PROVIDER_ERRORS[getattr(provider, '__name__', 'archive')] = f'{type(exc).__name__}: {str(exc)[:120]}'
                down.add(provider)
                continue
            for asset in results:
                if asset.url in seen:
                    continue
                seen.add(asset.url)
                if archive.relevant(asset, query):
                    found.append((provider, asset))
        if len(found) >= 4 * count:
            break
    keys = archive.distinctive(query)
    weights = archive.rarity([a for _, a in found], keys)
    ranked = sorted(found, key=lambda pa: -archive.overlap(pa[1], keys, weights))   # stable: archive order breaks ties
    for provider, asset in ranked:
        name = f"{getattr(provider, '__name__', 'archive')}_{len(paths)}"
        path = None
        for variant in (larger(asset) if hi_res else []) + [asset]:
            try:
                path = _fetch(cache, variant, folder, name)
                break
            except (OSError, ValueError):
                continue
        if path is None:
            continue
        paths.append(str(path))
        if len(paths) == count:
            return paths, []
    return paths, []


def larger(asset):
    """Larger renditions of the same picture (same page, same licence): NASA ~large, Commons 2560 px thumbnail."""
    import dataclasses
    url = asset.url
    if "~medium" in url:                     # the asset manifest lists ~orig for every image; ~large only for some
        return [dataclasses.replace(asset, url=url.replace("~medium", v)) for v in ("~large", "~orig")]
    if "/thumb/" in url and "1280px-" in url:
        # 3840 px first: a panoramic picture (the 5184x1128 Ideal X drawing) needs it to pan sharply at full height
        return [dataclasses.replace(asset, url=url.replace("1280px-", f"{w}px-")) for w in (3840, 2560)]
    if "staticflickr.com" in url and "flickr.com/photos/" in (asset.page or ""):
        # Openverse hands out Flickr's 1024 px "_b" size; the photo page itself lists the 2048 px "_k" (and 1600 px
        # "_h") rendition of the same photo under the same licence (Hubble pilot 27 Nov: a 341 px tall payoff image)
        return [dataclasses.replace(asset, url=u) for u in flickr_sizes(asset.page)]
    return []


def flickr_sizes(page, get=None):
    """2048 px then 1600 px renditions listed on a public Flickr photo page (none: [])"""
    import re
    import urllib.request
    m = re.search(r"flickr\.com/photos/[^/]+/(\d+)", page or "")
    if not m:
        return []
    try:
        if get is None:
            req = urllib.request.Request(page, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                html = r.read(4_000_000).decode("utf-8", "replace")
        else:
            html = get(page)
    except (OSError, ValueError):
        return []
    html = html.replace("\\/", "/")
    out = []
    for size in ("k", "h"):
        hit = re.search(r"live\.staticflickr\.com/\d+/%s_[0-9a-f]+_%s\.jpg" % (m.group(1), size), html)
        if hit:
            out.append("https://" + hit.group(0))
    return out


def motion(beat, folder, ff, **_):
    g = beat.get("graphic")
    if not g or not graphics.valid(g):
        return [], []
    path = folder / "graphic.mp4"
    args = [ff, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "540x960",
            "-r", "15", "-i", "-", "-an", "-pix_fmt", "yuv420p", str(path)]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as proc:
        try:
            for frame in graphics.frames({**g, 'fixed_value': True}, 60, 540, 960):
                proc.stdin.write(frame.convert("RGB").tobytes())
        finally:
            proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Could not render the planned graphic")
    credit(path, "Factory motion graphic", "Original artwork")
    return [], [str(path)]


def credit(path, title, licence):
    path.with_suffix(".json").write_text(json.dumps(dict(title=title, credit="This channel", licence=licence)), encoding="utf-8")


def stock(beat, count, folder, job, **_):
    from . import visuals
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import footage, make_video
    out = []
    for q in beat.get("queries", [])[:2]:
        for rec in footage.collect(q, folder, n=count, orient="portrait" if job.get("format")=="short" else "landscape", seed=1):
            path = str(folder / rec["file"])
            if not make_video.flat_clip(path) and not visuals.stock_face(path):
                out.append(path)
    return [], out[:count]


def nasa_film(beat, count, folder, job=None, **_):
    """Authentic moving footage from the NASA image and video library (public domain; Phase 8.10). Only NASA is
    asked - stock sites are never offered as authentic footage. Each clip is cut to a short shot and recorded with
    its page, URL and licence in Footage_Record.json (provenance.py reads it); static or black stretches are skipped."""
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import footage, make_video
    out = []
    for q in beat.get("queries", [])[:2]:
        orient = "portrait" if (job or {}).get("format", "short") == "short" else "landscape"
        for rec in footage.collect(q, folder, n=count, orient=orient, seed=1, sources=(footage.nasa,)):
            path = str(folder / rec["file"])
            if not make_video.flat_clip(path):
                out.append(path)
    return [], out[:count]


def film(beat, count, folder, **_):
    from . import visuals
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import source_pages
    return visuals.clean_stills(source_pages.collect_stills(beat["still_query"], folder, count), folder), []


def recordings(beat, count, shots, folder, ff, **_):
    from . import match
    clips = owner_media.candidates(shots, beat, count)
    stills = []
    for clip in clips:
        path = Path(clip)
        still = folder / f"{path.parent.name}_{path.stem}.jpg"
        if not still.exists():
            frames = match.clip_frames(clip, ff)
            if not frames:
                continue
            frames[len(frames)//2].save(still)
            still.with_suffix('.json').write_bytes(path.with_suffix('.json').read_bytes())
        stills.append(str(still))
    return stills, clips


def collect(recipe, job, plan, base, ff, progress=None, policy=None):
    """Candidates per sentence from the recipe's providers. With a source policy (sections/pictures/provenance.py):
    excluded providers are skipped, and supplementary stock B-roll is searched only for sentences that state no
    specific fact - generic footage never stands in for a named person, object, place or date."""
    from .recipe_art import illustration, diagram
    providers = {"archive": archives, "graphics": motion, "stock": stock, "film": film, "owner": recordings,
                 "screen": recordings, "illustration": illustration, "manim": diagram}
    shots = []
    if any(source in ("owner", "screen") for source, _ in recipe.sources):
        shots = owner_media.index(job.get("footage_dir"), base.parent / "owner_index", ff)
        if not shots:
            raise ValueError("No usable recorded shots in the selected footage folder")
    out = []
    for i, beat in enumerate(plan["beats"], 1):
        row = {"i": i, "stills": [], "clips": []}
        sources = list(recipe.sources)
        if policy is not None:
            from sections.pictures import provenance
            sources = [(n, w) for n, w in sources if n not in policy.excluded]
            general = not provenance.states_fact(beat)
            sources = [(n, w) for n, w in sources if n not in policy.supplementary or general]
            if general and "stock" in policy.supplementary and all(n != "stock" for n, _w in sources):
                sources.append(("stock", 2))
        for name, weight in sources:
            if name not in providers:
                raise ValueError(f"Source unavailable on this installation: {name}")
            if progress:
                progress(name, i, beat["text"])
            folder = base / f"b{i:02}" / name
            folder.mkdir(parents=True, exist_ok=True)
            stills, clips = providers[name](beat=beat, count=weight, folder=folder, ff=ff, job=job, shots=shots)
            row["stills"].extend(stills)
            row["clips"].extend(clips)
        out.append(row)
    return out, []

