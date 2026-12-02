"""Phase 8.10b fact-check hardening (owner, 27 Nov): a cited source counts as evidence only after the factory itself
downloaded the page and found the quoted excerpt on it. A search-result snippet, "general knowledge" or a page that
could not be opened is never evidence for a FACT. Deterministic and local: no AI is asked here.

Every check is recorded on the source: fetched URL, HTTP status, sha256 of the page text, the matched excerpt and why
it failed if it did, so the owner (and the next repair round) can see exactly what was and was not confirmed."""
from __future__ import annotations

import hashlib
import html
import http.client
import ipaddress
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

MIN_EXCERPT_WORDS = 4          # "mailbox" alone proves nothing; a quoted phrase of at least four words must be on the page
MAX_BYTES = 6_000_000
TIMEOUT_S = 25
USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) faceless-video-factory fact check'

# words in a checker note that say the evidence is NOT a page that was read
NOT_EVIDENCE = re.compile(r'search (result|snippet)s?|snippet|general knowledge|from memory|widely known|common knowledge|'
                          r'could not (open|access|fetch|load|verify)|not (opened|accessible|fetched)|paywall|'
                          r'unable to (open|access|fetch|load)', re.I)
# the "I could not open the page" part of NOT_EVIDENCE: it does not block when every confirmed excerpt of the claim is
# text the FACTORY itself downloaded for that claim (factcheck_v2.lead_pages) - the factory opened the page, the checker
# did not need to. Snippet, general knowledge and memory always block.
UNOPENED = re.compile(r'could not (open|access|fetch|load)|not (opened|accessible|fetched)|unable to (open|access|fetch|load)',
                      re.I)


class _Text(HTMLParser):
    SKIP = {'script', 'style', 'noscript', 'svg', 'template'}
    # inline markup sits inside a word or sentence ("CO<sub>2</sub>", "<em>Aqua</em>rius"): no word break there.
    # Every other tag (p, li, td, br, div, h1 ...) separates text.
    INLINE = {'a', 'abbr', 'b', 'bdi', 'bdo', 'cite', 'code', 'data', 'dfn', 'em', 'i', 'kbd', 'mark', 'q', 's', 'samp',
              'small', 'span', 'strong', 'sub', 'sup', 'time', 'u', 'var', 'wbr'}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag not in self.INLINE:
            self.parts.append(' ')

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag not in self.INLINE:
            self.parts.append(' ')

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_text(raw: str) -> str:
    p = _Text()
    try:
        p.feed(raw)
        p.close()
    except Exception:              # malformed markup: fall back to a crude strip, never crash the check
        return re.sub(r'<[^>]+>', ' ', html.unescape(raw))
    return ''.join(p.parts)


def pdf_text(data: bytes) -> str:
    exe = shutil.which('pdftotext')
    if not exe:
        return ''
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / 'page.pdf'
        f.write_bytes(data)
        p = subprocess.run([exe, '-q', '-layout', str(f), '-'], capture_output=True, timeout=60)
        return p.stdout.decode('utf-8', 'replace') if p.returncode == 0 else ''


def _web_url(url: str) -> None:
    parts = urlsplit(url)
    if (parts.scheme not in ('http', 'https') or not parts.hostname
            or parts.username is not None or parts.password is not None):
        raise ValueError('Only public HTTP or HTTPS citations without credentials are allowed')
    default_port = 443 if parts.scheme == 'https' else 80
    if parts.port is not None and parts.port != default_port:
        raise ValueError('The citation must use the standard HTTP or HTTPS port')


def _public_connect(address: tuple[str, int], timeout: float | None = None,
                    source_address: tuple[str, int] | None = None) -> socket.socket:
    host, port = address
    targets = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for _, _, _, _, target in targets:
        ip = ipaddress.ip_address(target[0])
        checked = (ip.ipv4_mapped or ip) if isinstance(ip, ipaddress.IPv6Address) else ip
        if not checked.is_global or checked.is_multicast or checked.is_reserved:
            raise ValueError('The citation resolves to a non-public address')
    if not targets:
        raise OSError('The citation has no network address')
    deadline = time.monotonic() + (TIMEOUT_S if timeout is None else timeout)
    for family, socktype, protocol, _, target in targets:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        conn = socket.socket(family, socktype, protocol)
        try:
            conn.settimeout(remaining)
            if source_address:
                conn.bind(source_address)
            conn.connect(target)  # use the checked address directly, with no second DNS lookup
        except OSError:
            conn.close()
        else:
            return conn
    raise OSError('Could not connect to the public citation')


class _HTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _public_connect


class _HTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # HTTPSConnection retains the original host for certificate verification and SNI.
        self._create_connection = _public_connect


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        _web_url(req.full_url)
        return self.do_open(_HTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        _web_url(req.full_url)
        return self.do_open(_HTTPSConnection, req)


class _RedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int,
                         msg: str, headers: Any, newurl: str) -> urllib.request.Request | None:
        _web_url(newurl)
        if req.type == 'https' and urlsplit(newurl).scheme != 'https':
            raise ValueError('HTTPS citations cannot redirect to insecure HTTP')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_page(url: str) -> dict[str, Any]:
    """Download one cited page. {'ok', 'status', 'final_url', 'text', 'error', 'ms'}; never raises."""
    t = time.time()
    out: dict[str, Any] = {'ok': False, 'status': None, 'final_url': url, 'text': '', 'error': None}
    try:
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'text/html,application/pdf,*/*'})
        _web_url(url)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _HTTPHandler(), _HTTPSHandler(),
                                             _RedirectHandler())
        with opener.open(req, timeout=TIMEOUT_S) as r:
            out['status'], out['final_url'] = r.status, r.geturl()
            data = r.read(MAX_BYTES)
            ctype = (r.headers.get('Content-Type') or '').lower()
        if 'pdf' in ctype or data[:5] == b'%PDF-':
            text = pdf_text(data)
            if not text:
                out['error'] = 'PDF could not be read (pdftotext missing or failed)'
        else:
            charset = re.search(r'charset=([\w-]+)', ctype)
            text = html_text(data.decode(charset.group(1) if charset else 'utf-8', 'replace'))
        out['text'] = text
        out['ok'] = bool(text.strip())
        if not out['ok'] and not out['error']:
            out['error'] = 'the page has no readable text'
    except urllib.error.HTTPError as e:
        out['status'], out['error'] = e.code, f'HTTP {e.code}'
    except Exception as e:                                                   # DNS, timeout, TLS ...
        out['error'] = f'{type(e).__name__}: {str(e)[:160]}'
    out['ms'] = int((time.time() - t) * 1000)
    return out


MAX_IMAGE_BYTES = 30_000_000


def fetch_image(url: str) -> dict[str, Any]:
    """Download one public source image through the same secure opener as fetch_page (public addresses only, no
    credentials, standard ports, no HTTPS-to-HTTP redirect). {'ok', 'status', 'final_url', 'content_type', 'bytes',
    'error'}; never raises. An image larger than MAX_IMAGE_BYTES is refused rather than truncated."""
    out: dict[str, Any] = {'ok': False, 'status': None, 'final_url': url, 'content_type': '', 'bytes': b'',
                           'error': None}
    try:
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'image/jpeg,image/png'})
        _web_url(url)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _HTTPHandler(), _HTTPSHandler(),
                                             _RedirectHandler())
        with opener.open(req, timeout=TIMEOUT_S) as r:
            out['status'], out['final_url'] = r.status, r.geturl()
            out['content_type'] = (r.headers.get('Content-Type') or '').lower()
            data = r.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            out['error'] = 'image larger than the limit'
        else:
            out['bytes'], out['ok'] = data, bool(data)
    except urllib.error.HTTPError as e:
        out['status'], out['error'] = e.code, f'HTTP {e.code}'
    except Exception as e:                                                   # DNS, timeout, TLS ...
        out['error'] = f'{type(e).__name__}: {str(e)[:160]}'
    return out


FOOTNOTE = re.compile(r'\[(?:\d{1,3}|[a-z]|citation needed|note \d+|nb \d+)\]', re.I)


def norm(text: str) -> str:
    """Comparable text: NFKC, curly quotes and dashes unified, lower case, punctuation removed, spaces collapsed."""
    t = unicodedata.normalize('NFKC', html.unescape(str(text or '')))
    # 28 Nov: Wikipedia footnote markers sit inside sentences ("December 20, 1940,[8][9] a year before") and are not
    # words of the sentence - "[8]", "[a]", "[citation needed]" are dropped on both sides of every comparison
    t = FOOTNOTE.sub(' ', t)
    t = t.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: '-', 0x2014: '-', 0x00A0: ' '})
    # "_" is a word character to \w but only markup in a quote (markdown _emphasis_), never part of a page's words
    t = re.sub(r"[^\w\s]|_", ' ', t.lower())
    return re.sub(r'\s+', ' ', t).strip()


def excerpt_on_page(excerpt: str, page_norm: str) -> tuple[bool, str]:
    """The quoted excerpt (fragments split at "..." each checked) is on the page, word for word after normalising."""
    frags = [norm(f) for f in re.split(r'\.\.\.|…|\[\.\.\.\]', str(excerpt or ''))]
    frags = [f for f in frags if f]
    words = sum(len(f.split()) for f in frags)
    if words < MIN_EXCERPT_WORDS:
        return False, f'excerpt too short to confirm ({words} word(s); at least {MIN_EXCERPT_WORDS} quoted words needed)'
    missing = [f for f in frags if f' {f} ' not in f' {page_norm} ']
    if missing:
        return False, f'excerpt not found on the page: "{missing[0][:80]}"'
    return True, ''


CONTEXT_CHARS = 700


def page_context(excerpt: str, text: str, limit: int = CONTEXT_CHARS) -> str:
    """The whole sentence(s) of the downloaded page around a matched quote, copied by the factory itself (not by the
    AI): a checker may quote only half a sentence, and the editor must see what the page says around it. '' if the
    quote cannot be located in the raw text."""
    frags = [norm(f) for f in re.split(r'\.\.\.|…|\[\.\.\.\]', str(excerpt or ''))]
    frags = [f for f in frags if f]
    if not frags:
        return ''
    raw = unicodedata.normalize('NFKC', html.unescape(str(text or '')))
    raw = re.sub(r'\s+', ' ', FOOTNOTE.sub('', raw))
    first = re.search(r'[\W_]+'.join(re.escape(w) for w in frags[0].split()), raw, re.I)
    if not first:
        return ''
    end = first.end()
    for f in frags[1:]:                                 # the quote may span several fragments ("a ... b")
        nxt = re.compile(r'[\W_]+'.join(re.escape(w) for w in f.split()), re.I).search(raw, end)
        if nxt and nxt.end() - first.start() <= limit:
            end = nxt.end()
    # the matched sentence plus ONE sentence before and after (27 Nov Superman: the date was in the sentence before
    # the quote, "the episodes aired" in the one after) - all of it copied from the page, at most `limit` characters
    room = max(0, limit - (end - first.start())) // 2
    window = max(0, first.start() - room)
    starts = [m.end() for m in re.finditer(r'[.!?]["”’)]?\s', raw[window:first.start()])]
    lo = window + (starts[-2] if len(starts) >= 2 else starts[-1] if starts else 0)
    if len(starts) < 2 and window == 0:
        lo = 0
    stops = list(re.finditer(r'[.!?](?=["”’)]?(\s|$))', raw[end:end + room]))
    hi = end + (stops[1].end() if len(stops) >= 2 else stops[0].end() if stops else min(room, len(raw) - end))
    return raw[lo:hi].strip()[:limit]


_STOP = {'the', 'a', 'an', 'in', 'on', 'of', 'and', 'but', 'with', 'its', 'it', 'this', 'that', 'there', 'when', 'after',
         'before', 'during', 'nasa'}


def key_terms(claim: str) -> list[str]:
    """Numbers and proper names in a claim: they must appear on a checked page (catches "verified from general
    knowledge": a page about the accident that never names the crew does not confirm the crew's names)."""
    terms = []
    words = re.findall(r"[\w'’-]+", str(claim or ''))
    for i, w in enumerate(words):
        if re.fullmatch(r'\d[\d,.]*', w):
            terms.append(w.replace(',', ''))
        elif i > 0 and w[:1].isupper() and w.lower() not in _STOP and len(w) > 2:
            terms.append(re.sub(r"['’]s$", '', w))
    return list(dict.fromkeys(terms))


def validate_claim(claim: dict[str, Any], fetch: Callable[[str], dict[str, Any]],
                   cache: dict[str, dict[str, Any]], factory_text: list[str] | None = None) -> dict[str, Any]:
    """Fetch every cited source of one claim and record what was confirmed. Returns
    {'confirmed': bool, 'reasons': [...], 'sources': [<source + check record>]}."""
    reasons, checked, pages = [], [], []
    note = ' '.join([str(claim.get('note') or '')] + [str(s.get('note') or '') for s in claim.get('sources') or []
                                                      if isinstance(s, dict)])
    for s in claim.get('sources') or []:
        if not isinstance(s, dict):
            continue
        rec = dict(s)
        url = str(s.get('url') or '').strip()
        if str(s.get('kind') or '').lower() in ('search_snippet', 'snippet', 'search_result'):
            rec['check'] = {'ok': False, 'reason': 'a search-result snippet is not a checked page'}
        elif not re.match(r'https?://[^\s/]+\.[^\s]+$', url):
            rec['check'] = {'ok': False, 'reason': 'no http(s) URL'}
        else:
            page = cache.get(url)
            if page is None:
                page = cache[url] = fetch(url)
                page['norm'] = norm(page.get('text') or '')
            info: dict[str, Any] = {'status': page.get('status'), 'final_url': page.get('final_url'),
                                    'fetch_ms': page.get('ms')}
            if not page.get('ok'):
                rec['check'] = {**info, 'ok': False, 'reason': 'page could not be opened: ' + str(page.get('error'))}
            else:
                info['page_sha256'] = hashlib.sha256(page['norm'].encode()).hexdigest()
                ok, why = excerpt_on_page(str(s.get('excerpt') or ''), page['norm'])
                rec['check'] = {**info, 'ok': ok, **({'reason': why} if why else {'matched_excerpt': s.get('excerpt')})}
                if ok:
                    rec['check']['page_context'] = page_context(str(s.get('excerpt') or ''), page.get('text') or '')
                if ok:
                    pages.append(page['norm'])
        checked.append(rec)
    good = [r for r in checked if r['check']['ok']]
    if not good:
        reasons.append('no cited page was opened with the quoted excerpt on it'
                       + (': ' + '; '.join(f"{r.get('url')}: {r['check']['reason']}" for r in checked)[:300] if checked else ''))
    own = ' '.join(norm(t) for t in factory_text or [])
    from_factory = bool(own) and bool(good) and all(
        excerpt_on_page(str(r.get('excerpt') or ''), own)[0] for r in good)
    said = next((m for m in NOT_EVIDENCE.finditer(note) if not (from_factory and UNOPENED.fullmatch(m.group(0)))), None)
    if said:
        reasons.append('the checker says its evidence is a search snippet, general knowledge or an unopened page: '
                       f'"{said.group(0)}"')
    if good:
        text = ' '.join(pages)
        missing = [t for t in key_terms(str(claim.get('claim') or claim.get('text') or '')) if norm(t) and
                   f' {norm(t)} ' not in f' {text} ']
        if missing:
            reasons.append('names or numbers of the claim are not on any confirmed page: ' + ', '.join(missing[:8]))
    return {'confirmed': not reasons, 'reasons': reasons, 'sources': checked}
