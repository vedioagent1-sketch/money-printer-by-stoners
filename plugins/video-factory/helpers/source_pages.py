"""Find and download real comic pages/panels for a story (no LLM, no API key).

python source_pages.py "JLA Tower of Babel" OUT_DIR [--want 40]

Searches Bing Images for interior pages, keeps images that look like comic art
(large, page/panel aspect, colourful, not a product photo), de-duplicates by perceptual hash,
and writes Source_Record.json (url, host, size) for every kept file.
Rule (playbook v2): comic art from any site is fine; video frames, other channels'
watermarks and merchandise photos are not.
"""
import hashlib
import html
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36'}
BLOCK = re.compile(r'youtube|ytimg|ebay|amazon|picclick|worthpoint|etsy|pinimg|redd\.it|tiktok|facebook|instagram|shopify|walmart|mercari|'
                   r'susercontent|ozone\.bg|eaglemoss|readcomic|comicextra|xoxocomic|comicpunch|getcomics|viewcomic|cgc|comicconnect|mycomicshop|ha\.com|heritage|comicsheatingup|cbcs|graded|'
                   # stock agencies serve watermarked previews: never use them
                   r'alamy|shutterstock|gettyimages|istockphoto|dreamstime|depositphotos|123rf|agefotostock|bigstockphoto|'
                   r'stock\.adobe|canstockphoto|superstock|mediastorehouse|photo12|imago-images|picture-alliance|rexfeatures', re.I)
QUERIES = ['{q} comic page', '{q} comic panels', '{q} interior art', '{q} comic preview pages']


def bing(query, count=60):
    url = 'https://www.bing.com/images/async?' + urllib.parse.urlencode({'q': query, 'first': 0, 'count': count, 'qft': '+filterui:imagesize-large'})
    req = urllib.request.Request(url, headers=UA)
    text = urllib.request.urlopen(req, timeout=30).read().decode('utf-8', 'replace')
    return [html.unescape(u) for u in re.findall(r'murl&quot;:&quot;(.*?)&quot;', text)]


def ahash(img):
    import section_support  # noqa: F401 - loading it sets up the factory's import paths
    from sections.common import ahash as section_ahash
    return ''.join('1' if pixel else '0' for pixel in section_ahash(img))


def looks_like_comic(img):
    w, h = img.size
    if min(w, h) < 600:
        return False
    a = w / h
    if not (.55 <= a <= 1.9):          # pages ~0.65, spreads ~1.3, wide panels up to ~1.9
        return False
    arr = np.asarray(img.convert('RGB').resize((128, 128)), np.float32)
    sat = (arr.max(axis=2) - arr.min(axis=2)).mean()
    edges = np.abs(np.diff(arr.mean(axis=2), axis=1)).mean()
    white = (arr.min(axis=2) > 235).mean()
    if sat <= 28 or edges <= 6 or white >= .55:      # colourful, line-art detail, not a white product shot
        return False
    # Product photos (a book on a table / in shrink-wrap): soft photographic border, low ink detail at edges.
    g = np.asarray(img.convert('L').resize((200, 200)), np.float32)
    ring = np.concatenate([g[:8].ravel(), g[-8:].ravel(), g[:, :8].ravel(), g[:, -8:].ravel()])
    edge_detail = np.abs(np.diff(np.concatenate([g[:8], g[-8:]]), axis=1)).mean()
    return not (ring.std() < 14 and edge_detail < 4)


def kind(img):
    """'page' = multi-panel story page (camera reads it); 'art' = cover/splash (hero shot)."""
    import page_reader
    return 'page' if len(page_reader.detect_panels(img)) >= 3 else 'art'


def collect(story, out_dir, want=40):
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    record_path = out / 'Source_Record.json'
    record = json.loads(record_path.read_text(encoding='utf-8')) if record_path.exists() else []
    seen = {r['hash'] for r in record}
    urls = []
    for q in QUERIES:
        try:
            urls += [u for u in bing(q.format(q=story)) if not BLOCK.search(u)]
        except Exception as e:
            print('search failed', q, e)
        time.sleep(1)
    for u in dict.fromkeys(urls):
        if len(record) >= want:
            break
        try:
            data = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=20).read()
            img = Image.open(io.BytesIO(data)); img.load()
        except Exception:
            continue
        if not looks_like_comic(img):
            continue
        hsh = ahash(img)
        if any(sum(a != b for a, b in zip(hsh, s)) < 20 for s in seen):
            continue
        name = f'p{len(record) + 1:03d}_{hashlib.md5(u.encode()).hexdigest()[:6]}.jpg'
        img.convert('RGB').save(out / name, quality=93)
        seen.add(hsh)
        record.append({'file': name, 'url': u, 'host': urllib.parse.urlparse(u).netloc, 'size': list(img.size), 'hash': hsh, 'story': story, 'kind': kind(img)})
        print('kept', name, img.size, urllib.parse.urlparse(u).netloc)
    record_path.write_text(json.dumps(record, indent=1), encoding='utf-8')
    return record


STILL_QUERIES = ['{q} movie still', '{q} scene screenshot', '{q} film still hd', '{q} official still']


def looks_like_still(img):
    """Film/TV frame: wide, big enough, photographic (not a poster wall of text, not a product shot)."""
    w, h = img.size
    if w < 1000 or not (1.3 <= w / h <= 2.5):
        return False
    arr = np.asarray(img.convert('RGB').resize((128, 72)), np.float32)
    white = (arr.min(axis=2) > 235).mean()
    edges = np.abs(np.diff(arr.mean(axis=2), axis=1)).mean()
    return white < .35 and edges > 3


def collect_stills(subject, out_dir, want=16):
    """Movie / TV stills for a subject (e.g. 'The Matrix 1999'). Same record format, kind='still'."""
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    record_path = out / 'Source_Record.json'
    record = json.loads(record_path.read_text(encoding='utf-8')) if record_path.exists() else []
    seen = {r['hash'] for r in record}
    urls = []
    for q in STILL_QUERIES:
        try:
            urls += [u for u in bing(q.format(q=subject)) if not BLOCK.search(u)]
        except Exception as e:
            print('search failed', q, e)
        time.sleep(1)
    kept = 0
    for u in dict.fromkeys(urls):
        if kept >= want:
            break
        try:
            data = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=20).read()
            img = Image.open(io.BytesIO(data)); img.load()
        except Exception:
            continue
        if not looks_like_still(img):
            continue
        hsh = ahash(img)
        if any(sum(a != b for a, b in zip(hsh, s)) < 20 for s in seen):
            continue
        name = f's{len(record) + 1:03d}_{hashlib.md5(u.encode()).hexdigest()[:6]}.jpg'
        img.convert('RGB').save(out / name, quality=93)
        seen.add(hsh); kept += 1
        record.append({'file': name, 'url': u, 'host': urllib.parse.urlparse(u).netloc, 'size': list(img.size), 'hash': hsh,
                       'story': subject, 'kind': 'still'})
    record_path.write_text(json.dumps(record, indent=1), encoding='utf-8')
    return [r for r in record if r['kind'] == 'still' and not BLOCK.search(r['url'])]


if __name__ == '__main__':
    a = sys.argv[1:]
    n = int(a[a.index('--want') + 1]) if '--want' in a else 40
    print(len(collect(a[0], a[1], n)), 'pages')
