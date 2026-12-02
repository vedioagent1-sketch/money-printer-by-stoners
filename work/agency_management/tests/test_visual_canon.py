"""Visual canon verification (isolated DOE fixture): a canon claim is certified only by a reviewed, corroborated,
fingerprint-bound and SIGNED panel record on a fully decodable original scan; every stale, unreadable, unsigned,
forged, unsourced, dependent or hypothetical case holds. Deterministic: images are generated in memory, fetches are
injected, signing keys are generated per test."""
import copy
import hashlib
import io
import os

import pytest
from PIL import Image

from sections.facts import sources_v2
from sections.facts import visual_canon as vc

SCAN = 'https://tile.loc.gov/storage-services/service/pnp/ppmsca/18700/18754v.jpg'
CORR = 'https://www.comicbookreligion.com/?s=181'
SCRIPT = 'He had the power to stop him. He chose not to. Imagine he had.'
PASSAGE = 'Peter refuses to stop the fleeing thief because catching criminals is not his job'
PAGE = f'Issue notes. Page 8 panels 3 to 5: {PASSAGE}. Later the burglar returns.'
AT = '2026-12-01T10:00'


def _jpeg(size=(400, 600)):
    buf = io.BytesIO()
    Image.new('RGB', size, (200, 180, 150)).save(buf, 'JPEG')
    return buf.getvalue()


def _png(size=(40, 30)):
    buf = io.BytesIO()
    Image.new('RGBA', size).save(buf, 'PNG')
    return buf.getvalue()


@pytest.fixture
def case():
    data = _jpeg()
    sha = hashlib.sha256(data).hexdigest()
    key = os.urandom(32)
    trust = vc.ReviewTrust({'owner': key})
    claim = {'id': 'c03', 'beat': 'b1', 'text': 'At the studio he lets a fleeing thief escape.', 'basis': 'canon',
             'source': 'Amazing Fantasy #15 (1962)', 'continuity': 'Earth-616 original'}
    catalog = vc.VisualCatalogEntry(work='Amazing Fantasy #15 (1962)', issue='15', continuity='Earth-616 original',
                                    repository='https://www.loc.gov/item/2016687393/', catalog_id='2016687393',
                                    images={SCAN: sha})
    record = {'claim_id': 'c03', 'claim_hash': vc.claim_hash(claim), 'script_hash': vc.script_hash(SCRIPT),
              'beat_mode': 'canon', 'work': catalog.work, 'issue': '15', 'story': 'Spider-Man!',
              'continuity': catalog.continuity, 'repository': catalog.repository, 'catalog_id': '2016687393',
              'page_printed': '8', 'board_label': 'P.9',
              'image': {'url': SCAN, 'final_url': SCAN, 'sha256': sha, 'width': 400, 'height': 600},
              'panels': [[10, 20, 390, 200], [10, 210, 390, 400]], 'crop': None,
              'observation': 'The thief runs past; Peter declines to stop him and says it is not his job.',
              'verdict': 'supported',
              'corroboration': {'author': 'Issue commentary author', 'locator': 'page 8 entry',
                                'passage': PASSAGE, 'independence': 'separately authored reading of the issue',
                                'url': CORR, 'kind': 'commentary'}}
    fetched = {'ok': True, 'final_url': SCAN, 'content_type': 'image/jpeg', 'bytes': data}
    page = {'ok': True, 'final_url': CORR, 'text': PAGE}

    def reviews_for(rec, page_text=PAGE, signer_key=None, name='owner'):
        k = signer_key or key
        rv = vc.approve(rec, name, AT, k)
        rv['corroboration'] = vc.approve_corroboration(rec, page_text, name, AT, k)
        return {'c03': rv}
    kw = {'script': SCRIPT, 'beat_mode': 'canon', 'catalog': catalog, 'image_fetch': lambda url: dict(fetched),
          'page_fetch': lambda url: dict(page), 'reviews': reviews_for(record), 'trust': trust}
    return claim, record, kw, fetched, page, reviews_for


def test_signed_corroborated_decodable_record_certifies_canon(case):
    claim, record, kw, *_ = case
    assert vc.problem(claim, record, **kw) is None


def _set(d, path, value):
    *head, last = path
    for k in head:
        d = d[k]
    d[last] = value


# faults that remain after a fresh, valid re-approval of the mutated record (so only the fault itself can fail)
@pytest.mark.parametrize('mutate, expected', [
    (lambda c, r, k, f, p: f.update(bytes=_jpeg((400, 601))), 'changed since review'),
    (lambda c, r, k, f, p: _set(r, ['issue'], '16'), 'unknown original'),
    (lambda c, r, k, f, p: _set(r, ['catalog_id'], '9999'), 'unknown original'),
    (lambda c, r, k, f, p: _set(r, ['panels'], [[10, 20, 390, 700]]), 'inside the original image'),
    (lambda c, r, k, f, p: _set(r, ['panels'], []), 'inside the original image'),
    (lambda c, r, k, f, p: _set(r, ['verdict'], 'unreadable'), 'unreadable'),
    (lambda c, r, k, f, p: _set(r, ['verdict'], 'partial'), 'partial'),
    (lambda c, r, k, f, p: _set(r, ['corroboration', 'url'], 'https://loc.gov/item/2016687393/notes'),
     'not independent'),
    (lambda c, r, k, f, p: _set(r, ['corroboration', 'kind'], 'repost'), 'not independent'),
    (lambda c, r, k, f, p: _set(r, ['corroboration', 'passage'], ''), 'incomplete'),
    (lambda c, r, k, f, p: k.update(beat_mode='hypothetical'), 'outside canon'),
    (lambda c, r, k, f, p: c.update(basis='hypothetical'), 'outside canon'),
    (lambda c, r, k, f, p: _set(r, ['observation'], ''), 'no reviewer observation'),
    (lambda c, r, k, f, p: f.update(ok=False, error='HTTP 404'), 'unreadable'),
    (lambda c, r, k, f, p: f.update(final_url=SCAN + '?moved'), 'moved'),
    (lambda c, r, k, f, p: f.update(content_type='text/html'), 'JPEG or PNG'),
    (lambda c, r, k, f, p: _set(r, ['image', 'width'], 401), 'dimensions'),
    (lambda c, r, k, f, p: _set(r, ['crop'], {'of': 'x', 'box': [0, 0, 10, 10], 'sha256': 'y'}), 'crop'),
    (lambda c, r, k, f, p: _set(r, ['corroboration', 'passage'],
                                'a sentence that the corroborating page never says'), 'not on its source page'),
    (lambda c, r, k, f, p: p.update(ok=False), 'corroborating source unreadable'),
    (lambda c, r, k, f, p: p.update(final_url=CORR + '&moved'), 'corroborating source unreadable or moved'),
])
def test_every_unsafe_record_holds(case, mutate, expected):
    claim, record, kw, fetched, page, reviews_for = case
    mutate(claim, record, kw, fetched, page)
    kw['reviews'] = reviews_for(record, page_text=page['text'])
    out = vc.problem(claim, record, **kw)
    assert out is not None and expected in out, out


def test_stale_claim_and_narration_hold(case):
    claim, record, kw, *_ = case
    assert 'claim changed' in vc.problem({**claim, 'text': 'He chases the thief.'}, record, **kw)
    assert 'narration' in vc.problem(claim, record, **{**kw, 'script': SCRIPT + ' More.'})


# ---------------------------------------------------------------- reviewer trust cannot be manufactured
def test_self_declared_reviewer_without_a_trusted_key_holds(case):
    claim, record, kw, _, _, reviews_for = case
    forged = reviews_for(record, signer_key=os.urandom(32), name='owner')        # claims to be the owner
    assert 'no valid trusted review' in vc.problem(claim, record, **{**kw, 'reviews': forged})
    stranger = reviews_for(record, signer_key=os.urandom(32), name='mallory')     # unknown reviewer
    assert 'no valid trusted review' in vc.problem(claim, record, **{**kw, 'reviews': stranger})


def test_a_recomputed_hash_is_not_a_signature(case):
    claim, record, kw, *_ = case
    fake = {'c03': {'reviewer': 'owner', 'at': AT, 'signature': vc.binding(record),
                    'corroboration': kw['reviews']['c03']['corroboration']}}
    assert 'no valid trusted review' in vc.problem(claim, record, **{**kw, 'reviews': fake})
    assert 'no valid trusted review' in vc.problem(claim, record, **{**kw, 'reviews': {}})


def test_record_edited_after_review_is_stale(case):
    claim, record, kw, *_ = case
    record['observation'] = 'A different reading added after the review.'
    assert 'no valid trusted review' in vc.problem(claim, record, **kw)


# ---------------------------------------------------------------- corroboration is source-bound and reviewed
def test_corroboration_needs_its_own_signed_review_bound_to_the_page(case):
    claim, record, kw, _, page, reviews_for = case
    unreviewed = copy.deepcopy(kw['reviews'])
    del unreviewed['c03']['corroboration']
    assert 'corroboration lacks a valid trusted review' in vc.problem(claim, record, **{**kw, 'reviews': unreviewed})
    page['text'] = PAGE + ' An edit made after the review.'                      # passage still present
    assert 'corroboration lacks a valid trusted review' in vc.problem(claim, record, **kw)
    kw['reviews'] = reviews_for(record, page_text=page['text'])                   # re-reviewed: passes again
    assert vc.problem(claim, record, **kw) is None


# ---------------------------------------------------------------- full bounded decode
def test_truncated_images_are_not_accepted(case):
    claim, record, kw, fetched, _, reviews_for = case
    truncated = fetched['bytes'][:len(fetched['bytes']) // 2]
    fetched['bytes'] = truncated
    record['image']['sha256'] = hashlib.sha256(truncated).hexdigest()
    kw['catalog'].images[SCAN] = record['image']['sha256']
    kw['reviews'] = reviews_for(record)
    assert 'could not be fully decoded' in vc.problem(claim, record, **kw)


def test_decoder_bounds_and_header_parsing():
    png = _png((40, 30))
    assert vc.image_size(png, 'png') == (40, 30) and vc.decodes(png, (40, 30))
    corrupt = png[:33] + b'\x00' * (len(png) - 33)                               # header intact, data broken
    assert vc.image_size(corrupt, 'png') == (40, 30) and not vc.decodes(corrupt, (40, 30))
    assert not vc.decodes(png, (41, 30))                                          # decoded size must equal header
    assert not vc.decodes(png, (20_000, 20_000))                                  # over the pixel bound: no decode
    assert vc.image_size(_jpeg((77, 66)), 'jpeg') == (77, 66)
    assert vc.image_size(b'not an image', 'png') is None and vc.image_size(b'nope', 'jpeg') is None


def test_secure_image_fetch_refuses_non_public_and_bad_urls():
    for url in ('http://127.0.0.1/x.jpg', 'ftp://example.com/x.jpg', 'https://user:pw@example.com/x.jpg',
                'https://example.com:8443/x.jpg'):
        out = sources_v2.fetch_image(url)
        assert out['ok'] is False and out['error']


# ---------------------------------------------------------------- fixture integration
def _review(claim, kw, records, visual_on=True):
    from sections.facts.factcheck_v2 import CanonReference
    from sections.writing import editorial_v2
    from studio import doe_fixture
    imagined = 'Imagine he had.'
    pro = {'script': SCRIPT,
           'beats': [{'id': 'b1', 'text': 'He had the power to stop him. He chose not to. ', 'mode': 'canon',
                      'claims': ['c03']},
                     {'id': 'b2', 'text': imagined, 'mode': 'hypothetical', 'claims': ['c06']}],
           'claims': [claim, {'id': 'c06', 'beat': 'b2', 'text': imagined, 'basis': 'hypothetical'}]}
    job = {'profile': 'comic_consequences_v1', 'writer': 'developer_own_edit_v1', 'recipe': 'original_illustration',
           'scope': 'private_fixture'}
    critique = {'ratings': {key: {'rating': 5, 'reason': 'fixture'} for key in editorial_v2.RUBRIC_V2['weights']},
                'defects': [], 'verdict': 'ACCEPT'}
    visual = {'catalog': kw['catalog'], 'records': records, 'reviews': kw['reviews'], 'trust': kw['trust'],
              'image_fetch': kw['image_fetch'], 'page_fetch': kw['page_fetch']}
    return doe_fixture.review(job, pro, critique, reference=CanonReference('x', 'y', 'https://x.example'),
                              fetch=lambda url: {}, supports=lambda a, b: False, assets=[],
                              accepted_script_hash=hashlib.sha256(SCRIPT.encode()).hexdigest(),
                              visual=visual if visual_on else None)


def test_fixture_certifies_canon_through_the_visual_path_only(case, monkeypatch):
    claim, record, kw, *_ = case
    import sections.facts.factcheck_v2 as fc
    calls = []
    monkeypatch.setattr(fc, 'canon_problem', lambda *a, **k: calls.append(a) or 'text path used')
    out = _review(claim, kw, {'c03': record})
    assert not any(p.startswith('c03') for p in out['problems']), out['problems']
    assert not calls
    stale = copy.deepcopy(record)
    stale['observation'] = 'changed after review'
    assert any('c03: no valid trusted review' in p for p in _review(claim, kw, {'c03': stale})['problems'])


def test_fixture_refuses_visual_evidence_for_a_hypothetical(case):
    claim, record, kw, *_ = case
    hypo = {**copy.deepcopy(record), 'claim_id': 'c06'}
    out = _review(claim, kw, {'c03': record, 'c06': hypo})
    assert any('c06: visual evidence cannot certify a hypothetical claim' in p for p in out['problems'])


def test_without_visual_evidence_the_text_path_and_fingerprint_are_unchanged(case):
    claim, _record, kw, *_ = case
    off = _review(claim, kw, {}, visual_on=False)
    empty = _review(claim, kw, {})
    assert off['inputs'] == empty['inputs'] and 'visual' not in str(off['inputs'])
    assert any(p.startswith('c03') for p in off['problems'])
