"""Visual canon verification for the isolated DOE fixture (owner-approved proposal,
outputs/doe-v1/storyboard-preparation/production-prep/VISUAL_CANON_VERIFICATION_PROPOSAL.md).

When the original work is an image (a comic page), a canon claim may be certified by a visual-evidence record instead
of a text excerpt. A record binds:

* the exact claim (content hash), the narration fingerprint and the beat mode;
* the work, issue, story, continuity, repository and catalog identity, checked against a TRUSTED catalog entry;
* the source image fetched through the secure public opener, its final URL, raw SHA-256, type and decoded size;
* panel regions in original-image coordinates (and an optional crop that refers back to the full frame);
* a reviewer's written observation and verdict (supported | partial | contradicted | unreadable);
* a separate, claim-specific, independent corroboration.

The verdict is not trusted because a record says so. A trusted reviewer's approval is an HMAC-SHA256 signature,
made with that reviewer's secret key from the TRUSTED review store (ReviewTrust), over the exact record binding - so a
self-declared reviewer name or a recomputed hash proves nothing. The corroborating passage is fetched from its own
source through the secure opener, must appear on that page word for word, and carries its own signed review bound to
the page's content fingerprint. The image is fully decoded under a pixel bound (Pillow), not just header-read. Any later
change to the claim, narration, image, regions, observation, corroboration or corroborating page makes it stale.
Unreadable, partial, contradicted, unreviewed, stale and hypothetical evidence never passes. OCR is never confirmation.
Research evidence carries no asset-reuse permission."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import struct
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from . import sources_v2

VERDICTS = ('supported', 'partial', 'contradicted', 'unreadable')
IMAGE_TYPES = {'image/jpeg': 'jpeg', 'image/png': 'png'}
MAX_PIXELS = 80_000_000
DEPENDENT_KINDS = ('syndicated', 'repost', 'primary_copy', 'synopsis_copy')
BOUND = ('claim_id', 'claim_hash', 'script_hash', 'beat_mode', 'work', 'issue', 'story', 'continuity', 'repository',
         'catalog_id', 'page_printed', 'board_label', 'image', 'panels', 'crop', 'observation', 'verdict',
         'corroboration')


@dataclass(frozen=True)
class VisualCatalogEntry:
    """Trusted fixture catalog entry: the original work, continuity, repository item and the exact public scans
    (URL -> SHA-256) a reviewer inspected."""
    work: str
    issue: str
    continuity: str
    repository: str
    catalog_id: str
    images: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ReviewTrust:
    """The trusted review store: each authorised reviewer's secret signing key. Held outside any scene specification
    or record (the owner's private store); a reviewer absent here, or a signature not made with their key, is untrusted."""
    keys: dict[str, bytes] = field(default_factory=dict)


def content_hash(data: Any) -> str:
    """Canonical JSON SHA-256 (sorted keys, no whitespace), so equal records always hash equally."""
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
                          .encode('utf-8')).hexdigest()


def claim_hash(claim: dict[str, Any]) -> str:
    return content_hash({k: claim.get(k) for k in ('id', 'text', 'basis', 'source', 'continuity')})


def script_hash(script: str) -> str:
    return hashlib.sha256(script.encode('utf-8')).hexdigest()


def binding(record: dict[str, Any]) -> str:
    """The fingerprint a reviewer approves: every bound field of the record (the review itself excluded)."""
    return content_hash({k: record.get(k) for k in BOUND})


def _sign(key: bytes, reviewer: str, at: str, subject: str) -> str:
    return hmac.new(key, f'{reviewer}|{at}|{subject}'.encode(), hashlib.sha256).hexdigest()


def corroboration_binding(record: dict[str, Any], page_sha256: str) -> str:
    """What a corroboration review signs: the claim, the corroboration fields and the fetched page's fingerprint."""
    return content_hash({'claim_hash': record.get('claim_hash'), 'corroboration': record.get('corroboration'),
                         'page_sha256': page_sha256})


def page_fingerprint(text: str) -> str:
    return hashlib.sha256(sources_v2.norm(text).encode('utf-8')).hexdigest()


def approve(record: dict[str, Any], reviewer: str, at: str, key: bytes) -> dict[str, Any]:
    """A trusted reviewer's signed approval of this exact record (stored in the trusted review store)."""
    return {'reviewer': reviewer, 'at': at, 'signature': _sign(key, reviewer, at, binding(record))}


def approve_corroboration(record: dict[str, Any], page_text: str, reviewer: str, at: str,
                          key: bytes) -> dict[str, Any]:
    """A trusted reviewer's signed confirmation that the corroborating passage, read on its fetched page, supports the
    claim independently. Bound to the page content, so a changed page makes it stale."""
    page = page_fingerprint(page_text)
    return {'reviewer': reviewer, 'at': at, 'page_sha256': page,
            'signature': _sign(key, reviewer, at, corroboration_binding(record, page))}


def _signed(review: Any, subject: str, trust: ReviewTrust) -> bool:
    if not isinstance(review, dict):
        return False
    reviewer, at, sig = review.get('reviewer'), review.get('at'), review.get('signature')
    key = trust.keys.get(str(reviewer))
    if not key or not isinstance(at, str) or not isinstance(sig, str):
        return False
    return hmac.compare_digest(_sign(key, str(reviewer), at, subject), sig)


def decodes(data: bytes, size: tuple[int, int]) -> bool:
    """Full bounded decode with Pillow: the header size is checked against MAX_PIXELS BEFORE decoding (no
    decompression bomb), truncated data is never accepted, and the decoded size must equal the header size."""
    from PIL import Image, ImageFile
    if size[0] * size[1] > MAX_PIXELS or ImageFile.LOAD_TRUNCATED_IMAGES:
        return False
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            return im.size == size
    except Exception:                                    # noqa: BLE001 - any decoder failure means not decodable
        return False


def image_size(data: bytes, kind: str) -> tuple[int, int] | None:
    """(width, height) from the PNG or JPEG header without decoding pixels; None when the bytes do not match."""
    if kind == 'png':
        if data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR' or len(data) < 24:
            return None
        w, h = struct.unpack('>II', data[16:24])
        return int(w), int(h)
    if kind == 'jpeg':
        if data[:2] != b'\xff\xd8':
            return None
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                return None
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg = struct.unpack('>H', data[i + 2:i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack('>HH', data[i + 5:i + 9])
                return int(w), int(h)
            i += 2 + seg
    return None


def _host(url: Any) -> str:
    return (urlsplit(str(url or '')).hostname or '').removeprefix('www.')


def problem(claim: dict[str, Any], record: dict[str, Any] | None, *, script: str, beat_mode: str | None,
            catalog: VisualCatalogEntry, image_fetch: Callable[[str], dict[str, Any]],
            page_fetch: Callable[[str], dict[str, Any]], reviews: dict[str, dict[str, Any]],
            trust: ReviewTrust) -> str | None:
    """None when the claim is certified as canon by its visual record, else why it holds."""
    if claim.get('basis') != 'canon' or beat_mode != 'canon':
        return 'visual evidence certifies canon only; analysis and hypotheticals stay outside canon'
    if not record:
        return 'no visual evidence record'
    if record.get('claim_id') != claim.get('id') or record.get('claim_hash') != claim_hash(claim):
        return 'visual record is stale: the claim changed'
    if record.get('script_hash') != script_hash(script) or record.get('beat_mode') != beat_mode:
        return 'visual record is stale: the narration or beat mode changed'
    if (claim.get('source'), claim.get('continuity')) != (catalog.work, catalog.continuity) or (
        record.get('work'), record.get('issue'), record.get('continuity'), record.get('repository'),
        record.get('catalog_id')
    ) != (catalog.work, catalog.issue, catalog.continuity, catalog.repository, catalog.catalog_id):
        return 'unknown original work, issue, continuity or catalog item'
    image = record.get('image') or {}
    url = image.get('url')
    if not isinstance(url, str) or catalog.images.get(url) != image.get('sha256'):
        return 'scan is not the catalogued image'
    got = image_fetch(url)
    if not got.get('ok'):
        return f"source image unreadable: {got.get('error') or 'fetch failed'}"
    if got.get('final_url') != url or image.get('final_url') != url:
        return 'source image moved; hold for review'
    kind = IMAGE_TYPES.get(str(got.get('content_type') or '').split(';')[0].strip().lower())
    data = got.get('bytes')
    if not kind or not isinstance(data, bytes):
        return 'source is not a JPEG or PNG image'
    if hashlib.sha256(data).hexdigest() != image.get('sha256'):
        return 'source image changed since review'
    size = image_size(data, kind)
    if not size or size[0] * size[1] > MAX_PIXELS:
        return 'source image could not be decoded within limits'
    if [size[0], size[1]] != [image.get('width'), image.get('height')]:
        return 'source image dimensions differ from the record'
    if not decodes(data, size):
        return 'source image could not be fully decoded'
    panels = record.get('panels')
    if not isinstance(panels, list) or not panels or any(
            not (isinstance(p, list) and len(p) == 4 and all(isinstance(v, int) for v in p)
                 and 0 <= p[0] < p[2] <= size[0] and 0 <= p[1] < p[3] <= size[1]) for p in panels):
        return 'panel regions must lie inside the original image'
    crop = record.get('crop')
    if crop is not None:
        box = crop.get('box') if isinstance(crop, dict) else None
        if (not isinstance(crop, dict) or crop.get('of') != image.get('sha256') or not isinstance(box, list)
                or len(box) != 4 or not (0 <= box[0] < box[2] <= size[0] and 0 <= box[1] < box[3] <= size[1])
                or not isinstance(crop.get('sha256'), str)):
            return 'a crop must refer back to the full frame'
    if not str(record.get('observation') or '').strip():
        return 'no reviewer observation'
    verdict = record.get('verdict')
    if verdict not in VERDICTS:
        return 'unknown visual verdict'
    if verdict != 'supported':
        return f'original panels do not support the claim ({verdict})'
    corr = record.get('corroboration') or {}
    if not all(str(corr.get(k) or '').strip() for k in ('author', 'locator', 'passage', 'independence', 'url')):
        return 'claim-specific independent corroboration is incomplete'
    if corr.get('kind') in DEPENDENT_KINDS or _host(corr.get('url')) in {_host(url), _host(catalog.repository)} or (
            corr.get('url') in catalog.images):
        return 'corroboration is not independent of the original scan'
    page = page_fetch(str(corr['url']))
    if not page.get('ok') or page.get('final_url') != corr['url']:
        return 'corroborating source unreadable or moved; hold for review'
    found, why = sources_v2.excerpt_on_page(str(corr['passage']), sources_v2.norm(str(page.get('text') or '')))
    if not found:
        return f'corroborating passage is not on its source page ({why})'
    review = reviews.get(str(claim.get('id'))) or {}
    if not _signed(review, binding(record), trust):
        return 'no valid trusted review of this exact record (unsigned, unknown reviewer or stale)'
    corr_review = review.get('corroboration')
    page_sha = page_fingerprint(str(page.get('text') or ''))
    if not isinstance(corr_review, dict) or corr_review.get('page_sha256') != page_sha or not _signed(
            corr_review, corroboration_binding(record, page_sha), trust):
        return 'corroboration lacks a valid trusted review of this source page (unsigned or stale)'
    return None
