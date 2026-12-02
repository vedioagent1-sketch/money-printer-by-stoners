"""Find and cut real moving footage for a beat (no LLM). Legal sources only.

python footage.py "surveillance cameras city night" OUT_DIR [--n 6] [--orient landscape|portrait]

Sources, in order:
  1. Pexels videos   (free licence, commercial OK)      needs key: settings.json "pexels_key"
  2. Pixabay videos  (free licence, commercial OK)      needs key: settings.json "pixabay_key"
  3. NASA image & video library (public domain)          no key
Each source video is downloaded once (cached by id) and cut into 3-6 s shots (no audio), skipping
static or black stretches. Writes Footage_Record.json with source URL + licence for every shot.
"""
import hashlib
import json
import random
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
from section_support import settings


def _media(key):
    return settings()[key]


def __getattr__(name):
    keys = {'FF': 'ffmpeg', 'FFPROBE': 'ffprobe'}
    if name in keys:
        return _media(keys[name])
    raise AttributeError(name)


UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36'}
CACHE = HERE.parents[2] / 'work' / 'footage_cache'


KEY = re.compile(r'^[A-Za-z0-9_-]{16,100}$')
DEAD = set()          # sources that refused their key in this run: not asked again (23 Nov: 108 refused searches)


def real_key(value):
    """A stock-site key, or '' for a missing one or a placeholder such as "FREE key from ..." or "(dev: ...)"."""
    value = str(value or '').strip()
    return value if KEY.match(value) else ''


def _get(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def pexels(q, orient):
    key = real_key(settings().get('pexels_key'))
    if not key or 'pexels' in DEAD:
        return []
    data = json.loads(_get('https://api.pexels.com/videos/search?' + urllib.parse.urlencode(
        {'query': q, 'per_page': 15, 'orientation': orient, 'size': 'medium'}), {'Authorization': key}))
    out = []
    for v in data.get('videos', []):
        files = sorted([f for f in v['video_files'] if f.get('file_type') == 'video/mp4' and (f.get('height') or 0) >= 720],
                       key=lambda f: abs((f.get('height') or 0) - 1080))
        if files:
            out.append({'id': f"pexels_{v['id']}", 'url': files[0]['link'], 'page': v['url'], 'licence': 'Pexels licence',
                        'credit': v.get('user', {}).get('name', ''), 'dur': v.get('duration', 0),
                        'desc': v.get('url', '').rstrip('/').rsplit('/', 1)[-1].replace('-', ' ')})   # page slug describes the clip
    return out


def pixabay(q, orient):
    key = real_key(settings().get('pixabay_key'))
    if not key or 'pixabay' in DEAD:
        return []
    data = json.loads(_get('https://pixabay.com/api/videos/?' + urllib.parse.urlencode({'key': key, 'q': q[:100], 'per_page': 15, 'safesearch': 'true'})))
    out = []
    for v in data.get('hits', []):
        f = v['videos'].get('large') or v['videos'].get('medium')
        if f and f.get('url') and (f.get('height') or 0) >= 720:
            out.append({'id': f"pixabay_{v['id']}", 'url': f['url'], 'page': v['pageURL'], 'licence': 'Pixabay licence',
                        'credit': v.get('user', ''), 'dur': v.get('duration', 0), 'desc': v.get('tags', '')})
    return out


SPACE = re.compile(r'space|rocket|launch|orbit|planet|moon|mars|satellite|astronaut|star|galaxy|nasa|earth from', re.I)
STOP = set('a an the of in on at with and or to for from by slow motion close up night dark dusk light lights old empty '
           'vintage dim'.split())


def relevance(query, desc):
    """How many content words of the query appear in the clip's own description (crude stem: first 4 letters).
    2026-11-19 review: loose stock matches put raw meat, a glass of water, grass and a space station into film Shorts."""
    words = [w for w in re.findall(r'[a-z]+', query.lower()) if w not in STOP and len(w) > 2]
    text = ' '.join(w[:4] for w in re.findall(r'[a-z]+', (desc or '').lower()))
    return sum(1 for w in words if w[:4] in text.split())


def nasa(q, orient):
    if not SPACE.search(q):
        return []   # NASA only has space footage: off-topic for anything else
    data = json.loads(_get('https://images-api.nasa.gov/search?' + urllib.parse.urlencode({'q': q, 'media_type': 'video'})))
    out = []
    for it in data.get('collection', {}).get('items', [])[:12]:
        nid = it['data'][0]['nasa_id']
        try:
            files = json.loads(_get(it['href']))
        except Exception:
            continue
        mp4 = [u for u in files if u.endswith('.mp4')]
        pick = next((u for u in mp4 if '~medium' in u), None) or next((u for u in mp4 if '~orig' not in u), None)
        if pick:
            out.append({'id': f'nasa_{nid}', 'url': pick.replace('http://', 'https://'), 'page': f'https://images.nasa.gov/details/{nid}',
                        'licence': 'NASA (public domain)', 'credit': 'NASA', 'dur': 0,
                        'desc': it['data'][0].get('title', '') + ' ' + ' '.join(it['data'][0].get('keywords') or [])})
    return out


def probe(path):
    r = subprocess.run([_media('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:format=duration',
                        '-of', 'json', str(path)], capture_output=True, text=True)
    j = json.loads(r.stdout or '{}')
    s = (j.get('streams') or [{}])[0]
    return float(j.get('format', {}).get('duration', 0) or 0), s.get('width', 0), s.get('height', 0)


def motion_ok(path, at, dur=4):
    """Reject black / frozen shots: mean frame difference and brightness over the window."""
    import numpy as np
    r = subprocess.run([_media('ffmpeg'), '-v', 'error', '-ss', str(at), '-i', str(path), '-t', str(dur), '-vf', 'fps=4,scale=96:54,format=gray',
                        '-f', 'rawvideo', '-'], capture_output=True)
    a = np.frombuffer(r.stdout, np.uint8)
    if a.size < 96 * 54 * 4:
        return False
    a = a[: a.size // (96 * 54) * 96 * 54].reshape(-1, 54, 96).astype(np.float32)
    return a.mean() > 22 and np.abs(np.diff(a, axis=0)).mean() > 1.2


def collect(query, out_dir, n=6, orient='landscape', seed=0, sources=None):
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True); CACHE.mkdir(parents=True, exist_ok=True)
    rec_path = out / 'Footage_Record.json'
    record = json.loads(rec_path.read_text(encoding='utf-8')) if rec_path.exists() else []
    have = [r for r in record if r['query'] == query]
    if len(have) >= n:
        return have
    cands = []
    for src in sources or (pexels, pixabay, nasa):
        try:
            cands += src(query, orient)
        except Exception as e:
            print('source failed', src.__name__, e)
            if getattr(e, 'code', None) in (400, 401, 403):      # the key was refused: stop asking this site
                DEAD.add(src.__name__)
                print(f'{src.__name__}: key refused - skipped for the rest of this video')
        if len(cands) >= n * 2:
            break
    rng = random.Random(seed or query)
    rng.shuffle(cands)
    # keep only clips whose own description matches the query (best matches first); fewer clips beats off-topic ones
    for c in cands:
        c['rel'] = relevance(query, c.get('desc', ''))
    dropped = [c.get('desc', '')[:40] for c in cands if c['rel'] < 1]
    if dropped:
        print('off-topic stock skipped for', repr(query), dropped[:5])
    cands = sorted((c for c in cands if c['rel'] >= 1), key=lambda c: -c['rel'])
    used = {r['id'] for r in record}
    for c in cands:
        if len(have) >= n:
            break
        if c['id'] in used:
            continue
        src_file = CACHE / f"{c['id']}.mp4"
        try:
            if not src_file.exists():
                data = _get(c['url'], timeout=120)
                if len(data) > 250_000_000:
                    continue
                src_file.write_bytes(data)
            dur, w, h = probe(src_file)
        except Exception as e:
            print('download failed', c['id'], e); continue
        if dur < 3 or min(w, h) < 480:
            continue
        starts = [dur * k for k in (.15, .45, .7)] if dur > 14 else [max(0, dur * .2)]
        for st in starts:
            if len(have) >= n:
                break
            if not motion_ok(src_file, st):
                continue
            name = f"f_{hashlib.md5((c['id'] + str(st)).encode()).hexdigest()[:8]}.mp4"
            shot = min(6.0, dur - st)
            subprocess.run([_media('ffmpeg'), '-v', 'error', '-ss', f'{st:.2f}', '-i', str(src_file), '-t', f'{shot:.2f}', '-an',
                            '-vf', 'fps=30', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-y', str(out / name)], check=True)
            item = {'file': name, 'query': query, 'id': c['id'], 'source': c['page'], 'licence': c['licence'],
                    'credit': c['credit'], 'len': round(shot, 2), 'size': [w, h]}
            record.append(item); have.append(item)
            print('shot', name, c['id'], round(shot, 1), 's')
    rec_path.write_text(json.dumps(record, indent=1), encoding='utf-8')
    return have


if __name__ == '__main__':
    a = sys.argv[1:]
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    print(len(collect(a[0], a[1], int(opt('--n', 6)), opt('--orient', 'landscape'))), 'shots')
