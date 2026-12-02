"""Screenshots of the real website for special videos about a site or product (owner, 22 Nov: SilverSafe showed a
rhinoceros, a Khan Academy logo and a sports car instead of the product it was about).

When the order names a website, its home page and up to 4 key sub-pages (pricing, FAQ, how it works, features,
security, privacy, about) are opened in the factory's browser (BrowserOS neo) and captured section by section. Each
section keeps the text that is visible in it, so every sentence of the script gets the section of the site that talks
about the same thing. The strict picture check (matchcheck.py) still looks at every chosen section.
"""
import base64
import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

KEY_PAGES = re.compile(r'pricing|price|plans?|faq|how|works|feature|security|privacy|about|support|product', re.I)
STOP = {'that', 'this', 'with', 'from', 'your', 'they', 'what', 'when', 'have', 'will', 'into', 'than', 'then', 'them',
        'their', 'there', 'about', 'just', 'like', 'more', 'only', 'also', 'does', 'says', 'said', 'which', 'were', 'been'}
MAX_SECTIONS = 10


def url_in(text):
    m = re.search(r'https?://[^\s"\'<>]+', text or '')
    return m.group(0).rstrip('.,);') if m else None


def words(text):
    return {w for w in re.findall(r'[a-z0-9]{4,}', (text or '').lower()) if w not in STOP}


def _capture_page(neo, url, folder, tag, portrait, limit):
    page = neo.run(f"const p=await browser.open({json.dumps(url)});await p.waitForTime(2000);return p.id;")
    try:
        meta = neo.run(f"""const p=browser.page({page});const r=await p.evaluateInPage(()=>{{
          const blocks=[...document.querySelectorAll('h1,h2,h3,h4,p,li,button,a,td,th,figcaption')].map(e=>{{const b=e.getBoundingClientRect();
            return {{y:Math.round(b.top+scrollY),t:(e.innerText||'').replace(/\\s+/g,' ').trim().slice(0,200)}};}}).filter(x=>x.t.length>3).slice(0,500);
          const links=[...document.querySelectorAll('a[href]')].map(a=>a.href).slice(0,300);
          return {{w:document.documentElement.clientWidth,h:document.documentElement.scrollHeight,blocks,links}};}});return r.value;""")
        w, total = int(meta['w']), int(meta['h'])
        h = int(w * (1.6 if portrait else 9 / 16))
        out = []
        for k, y in enumerate(range(0, max(1, total - h // 3), int(h * .9))):
            if k >= limit:
                break
            clip = json.dumps({'format': 'jpeg', 'quality': 82, 'captureBeyondViewport': True,
                               'clip': {'x': 0, 'y': y, 'width': w, 'height': h, 'scale': 1.5}})
            r = neo.call('run', {'code': f"const p=browser.page({page});const r=await p.cdp('Page.captureScreenshot',{json.dumps(clip)});"
                                         "return r.data||(r.result&&r.result.data);", 'maxChars': 2_000_000, 'timeout': 30000})
            if not r:
                continue
            f = Path(folder) / f'site_{tag}_{k:02d}.jpg'
            f.write_bytes(base64.b64decode(r))
            text = ' '.join(b['t'] for b in meta['blocks'] if y <= b['y'] < y + h)
            out.append({'file': str(f), 'url': url, 'y': y, 'text': text[:2000]})
        return out, meta.get('links') or []
    finally:
        try:
            neo.run(f'await browser.page({page}).close();return 1;')
        except Exception:
            pass


def capture(url, folder, portrait=False, neo=None):
    """Sections of the home page and up to 4 key sub-pages: [{file, url, y, text}]."""
    if neo is None:
        import sys
        from .. import legacy
        from neo_transport import Neo
        neo = Neo()
    Path(folder).mkdir(parents=True, exist_ok=True)
    sections, links = _capture_page(neo, url, folder, 'home', portrait, MAX_SECTIONS)
    host = urlparse(url).netloc
    subs = [l.split('#')[0] for l in links if urlparse(l).netloc == host and KEY_PAGES.search(urlparse(l).path)]
    for k, sub in enumerate(list(dict.fromkeys(s for s in subs if s.rstrip('/') != url.rstrip('/')))[:4]):
        try:
            more, _ = _capture_page(neo, urljoin(url, sub), folder, f'p{k + 1}', portrait, 4)
            sections += more
        except Exception:
            continue                                   # one broken sub-page never loses the others
    (Path(folder) / 'site_sections.json').write_text(json.dumps(sections, indent=1, ensure_ascii=False), encoding='utf-8')
    return sections


def assign(plan, beats, sections, min_overlap=2):
    """Each sentence gets the site section that shares the most words with it (at least `min_overlap`).
    Sentences about something the site does not show (an FBI statistic, a general warning) keep their other
    pictures - the strict check then keeps or replaces those. Returns how many sentences got a site section."""
    used, n = set(), 0
    for pb, vb in zip(plan['beats'], beats):
        want = words(pb['text']) | words(pb.get('must_show'))
        ranked = sorted(((len(want & words(s['text'] + ' ' + urlparse(s['url']).path)), s['file']) for s in sections
                         if s['file'] not in used), reverse=True)
        good = [f for score, f in ranked if score >= min_overlap]
        if good:
            vb['still'], vb['site'] = good[0], True
            used.add(good[0])
            if len(good) > 1:
                vb['still2'] = good[1]
                used.add(good[1])
            n += 1
    return n
