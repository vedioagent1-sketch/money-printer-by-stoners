"""Phase 8.2 (P01-P10): directed shot plan by idea beats, licensed asset admission by role, fiction / wrong mission
rejection, crop feasibility, duplicate families (mirror, video slices), critic verdict semantics, fallbacks, changed
bytes. Mock AI, finder and ranker; real images in tmp."""
import json

import pytest

np = pytest.importorskip('numpy')
Image = pytest.importorskip('PIL.Image')
pytest.importorskip('cv2')
from PIL import ImageDraw, ImageOps  # noqa: E402

from sections.pictures import assets_v2  # noqa: E402
from sections.planning import director  # noqa: E402
from sections.setup import profile  # noqa: E402

BEATS = [{'id': 'b01', 'text': 'On Apollo 13 the air became the danger. Two days in, a tank exploded.', 'purpose': 'hook'},
         {'id': 'b02', 'text': 'The spare filters were square; the sockets were round.', 'purpose': 'complication'},
         {'id': 'b03', 'text': 'The level fell and they came home on 17 April 1970.', 'purpose': 'outcome'}]
CLAIMS = {'c01', 'c02', 'c03'}


def shot(sid, beat, **kw):
    base = {'shot_id': sid, 'beat_id': beat, 'claims': ['c01'], 'purpose': 'evidence', 'role': 'authentic_photo', 'source': 'archive',
            'subject': 'Apollo 13 service module', 'query': 'Apollo 13 service module damage', 'must_show': 'damaged module',
            'must_not_show': ['film'], 'composition': 'whole module', 'motion': 'evidence_hold', 'seconds': [2, 3.5],
            'protect': 'module', 'graphic': None, 'fallback': 'comparison graphic'}
    return {**base, **kw}


GRAPHIC = {'type': 'comparison', 'left': {'label': 'CM filter', 'shape': 'square'}, 'right': {'label': 'LM socket', 'shape': 'round'},
           'title': 'Did not fit', 'source': 'c02'}


def good_plan():
    return {'hook': {'first_shot': 'b01-s01'}, 'shots': [
        shot('b01-s01', 'b01'), shot('b01-s02', 'b01', purpose='detail', query='Apollo 13 tank'),       # 2 shots, one beat
        shot('b02-s01', 'b02', source='graphic', role='original_graphic', graphic=GRAPHIC, motion='comparison', claims=['c02']),
        shot('b03-s01', 'b03', claims=['c03'], purpose='payoff', motion='payoff', query='Apollo 13 splashdown')]}


# ---------------------------------------------------------------- P01 directed plan
def test_plan_by_beats_with_several_shots_and_validated_graphics():
    assert director.validate(good_plan(), BEATS, CLAIMS) == []
    bad = good_plan()
    bad['shots'] = bad['shots'][:2]                                                     # beats b02, b03 uncovered
    assert any('beats without a shot' in p for p in director.validate(bad, BEATS, CLAIMS))
    wrong = good_plan()
    wrong['shots'][2]['graphic'] = {'type': 'comparison', 'left': {'label': 'x'}}
    assert any('"right"' in p for p in director.validate(wrong, BEATS, CLAIMS))
    stock_fact = good_plan()
    stock_fact['shots'][0].update(role='illustrative_stock', source='archive')
    assert any('illustrative_stock must come from source "stock"' in p for p in director.validate(stock_fact, BEATS, CLAIMS))
    order = good_plan()
    order['shots'].reverse()
    assert any('beat order' in p for p in director.validate(order, BEATS, CLAIMS))
    snap = profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'en')
    p = director.prompt({'title': 't', 'claims': []}, BEATS, snap)
    assert 'not one literal picture per sentence' in p and 'Never film footage' in p and '"first_change_seconds": 2.5' in p
    seen = []
    plan = director.make({'id': 'S1', 'claims': [{'id': c} for c in CLAIMS]}, BEATS, snap, 'h',
                         ask=lambda *a, **k: seen.append(k.get('model')) or good_plan())
    assert seen == [director.MODEL] and director.MODEL == 'claude-sonnet-5-5', 'the director asks for the stronger model'
    assert plan['inputs']['script_hash'] == 'h' and plan['statement_share'] == 0.0


# ---------------------------------------------------------------- fixtures for admission
def photo(seed, w=900, h=700):
    rng = np.random.default_rng(seed)
    img = Image.fromarray((rng.normal(0, 1, (h // 8, w // 8)).cumsum(0).cumsum(1) * 3 % 255).astype(np.uint8)).resize((w, h)).convert('RGB')
    d = ImageDraw.Draw(img)
    for _ in range(90):
        x, y, r = int(rng.integers(0, w)), int(rng.integers(0, h)), int(rng.integers(8, 50))
        d.rectangle([x - r, y - r, x + r, y + r], outline=tuple(int(c) for c in rng.integers(0, 255, 3)), width=3)
    return img


def archive_file(folder, name, licence='Public domain', title='Apollo 13 service module', source='nasa', img=None, url=None):
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    (img or photo(abs(hash(name)) % 997)).save(f, quality=92)
    f.with_suffix('.json').write_text(json.dumps({'source': source, 'title': title, 'url': url or f'https://images-assets.nasa.gov/{name}',
                                                  'page': f'https://images.nasa.gov/details/{name}', 'licence': licence, 'credit': 'NASA'}))
    return str(f)


def no_subject(_img):
    return {'x': .5, 'y': .5, 'box': (.4, .2, .6, .8)}


class Critic:
    def __init__(self, verdicts):
        self.verdicts, self.prompts = verdicts, []

    def __call__(self, prompt, **kw):
        self.prompts.append(prompt)
        return {'verdicts': self.verdicts}


def keep_order(shot, kept):
    return kept


# ---------------------------------------------------------------- P02 / P03 / P04 / P05 / P07 admission
def test_admission_refuses_film_unknown_share_alike_and_wrong_role(tmp_path):
    d = tmp_path / 'c'
    ok = archive_file(d, 'as13-59-8500.jpg', 'NASA media (not copyrighted in the US)')
    film = archive_file(d, 'film.jpg', 'CC BY 2.0', title='Apollo 13 (1995) movie still Tom Hanks', source='openverse')
    sa = archive_file(d, 'sa.jpg', 'CC BY-SA 4.0', source='commons')
    unknown = archive_file(d, 'third_party.jpg', '', source='commons')                     # archive domain, rights unknown
    fan = archive_file(d, 'fan.jpg', '© 2020 fan restoration', source='openverse')          # fan composite
    kept, refused = assets_v2.admit([ok, film, sa, unknown, fan], shot('b01-s01', 'b01'), BEATS[0]['text'])
    assert [k['file'] for k in kept] == ['as13-59-8500.jpg'] and kept[0]['attribution'].endswith('Credit: NASA')
    why = {r['file']: ' '.join(r['reasons']) for r in refused}
    assert 'movie' in why['film.jpg'] or 'Tom Hanks' in why['film.jpg']
    assert 'share-alike' in why['sa.jpg'] and 'unknown' in why['third_party.jpg'] and 'unknown' in why['fan.jpg']
    stock_dir = tmp_path / 'stock'
    stock_dir.mkdir()
    (stock_dir / 'f_1.mp4').write_bytes(b'x')
    (stock_dir / 'Footage_Record.json').write_text(json.dumps([{'file': 'f_1.mp4', 'id': 'pixabay_9', 'source': 'https://pixabay.com/videos/id-9/',
                                                                'licence': 'Pixabay licence', 'credit': 'u'}]))
    kept2, refused2 = assets_v2.admit([str(stock_dir / 'f_1.mp4')], shot('b01-s01', 'b01'), BEATS[0]['text'])
    assert not kept2 and 'authentic archive material' in ' '.join(refused2[0]['reasons'])


# ---------------------------------------------------------------- P08 duplicate families
def test_duplicate_families_cover_mirror_and_video_slices(tmp_path):
    base = photo(5)
    a = {'path': archive_file(tmp_path, 'a.jpg', img=base), 'provider': 'nasa', 'page_url': 'https://images.nasa.gov/details/a'}
    m = {'path': archive_file(tmp_path, 'm.jpg', img=ImageOps.mirror(base).resize((700, 544))), 'provider': 'commons', 'page_url': 'https://c/m'}
    other = {'path': archive_file(tmp_path, 'o.jpg', img=photo(6)), 'provider': 'nasa', 'page_url': 'https://images.nasa.gov/details/o'}
    cache = {}
    assert assets_v2.same_family(a, m, cache) and not assets_v2.same_family(a, other, cache)
    s1 = {'path': 'x/f_1.mp4', 'provider': 'pixabay', 'page_url': 'https://pixabay.com/videos/id-31344/'}
    s2 = {'path': 'x/f_2.mp4', 'provider': 'pixabay', 'page_url': 'https://pixabay.com/videos/id-31344/'}
    assert assets_v2.same_family(s1, s2, cache), 'two slices of one stock video are one family'


# ---------------------------------------------------------------- crop feasibility (T03 basis)
def test_crop_is_contain_when_the_subject_is_wider_than_a_vertical_crop(tmp_path):
    f = archive_file(tmp_path, 'wide.jpg', img=photo(7, 2400, 1000))
    wide = assets_v2.crop_decision(f, 1080, 1920, subject=lambda img: {'box': (.1, .2, .9, .8)})
    narrow = assets_v2.crop_decision(f, 1080, 1920, subject=lambda img: {'box': (.45, .2, .55, .8)})
    assert wide['mode'] == 'contain' and narrow['mode'] == 'cover'


# ---------------------------------------------------------------- decide: P02 wrong mission, P09 fallback, P10 unknown
def test_decide_selects_only_accepted_and_falls_back_truthfully(tmp_path):
    files = {'b01-s01': [archive_file(tmp_path / 'f1', 'apollo13.jpg'), archive_file(tmp_path / 'f1', 'apollo9.jpg', title='Apollo 13 service module')],
             'b01-s02': [archive_file(tmp_path / 'f2', 'tank.jpg')],
             'b03-s01': []}
    critic = Critic([{'label': 'A', 'verdict': 'reject', 'reason': 'this is Apollo 9, wrong mission'},
                     {'label': 'B', 'verdict': 'accept', 'role': 'authentic', 'depiction': 'same_type_example',
                      'on_screen_label': 'same type of module'}])
    calls = []

    def ask(prompt, **kw):
        calls.append(prompt)
        if 'apollo13.jpg' in prompt or len(calls) == 1:
            return critic(prompt)
        return {'verdicts': []}                                                       # P10: critic omitted the tile
    dec = assets_v2.decide(good_plan(), {b['id']: b['text'] for b in BEATS}, tmp_path,
                           lambda s, d: files.get(s['shot_id'], []), keep_order, ask=ask, subject=no_subject)
    rows = {r['shot_id']: r for r in dec['shots']}
    assert rows['b01-s01']['selected']['file'] == 'apollo9.jpg'
    assert rows['b01-s01']['selected']['depiction'] == 'same_type_example'
    assert rows['b01-s01']['selected']['context_label'] == 'SAME TYPE OF MODULE'
    assert rows['b01-s01']['candidates'][0]['critic']['verdict'] == 'reject'
    assert rows['b01-s02']['selected'] is None and rows['b01-s02']['candidates'][0]['critic']['verdict'] == 'unknown'
    assert rows['b02-s01']['fallback']['kind'] == 'graphic'
    assert rows['b03-s01']['fallback']['kind'] == 'unfilled' and dec['unfilled_beats'] == ['b03']
    assert rows['b01-s02']['fallback']['kind'] == 'unfilled' and 'b01' not in dec['unfilled_beats'], 'sibling shot carries beat b01'


# ---------------------------------------------------------------- P06 changed bytes
def test_changed_bytes_after_verification_invalidate_the_decision(tmp_path):
    f = archive_file(tmp_path, 'as13.jpg')
    dec = {'shots': [{'shot_id': 'b01-s01', 'selected': {'path': f, 'sha256': assets_v2.pv.sha256(tmp_path / 'as13.jpg')}}]}
    assert assets_v2.bytes_problem(dec) is None
    photo(99).save(f)
    assert 'changed after its licence was verified' in assets_v2.bytes_problem(dec)


def test_planning_gate_judges_v2_plans_by_beats_not_sentences(tmp_path):
    from sections.base import CheckContext
    from sections.planning.checks import gate
    (tmp_path / 'pro_job.json').write_text(json.dumps({'script': 'One. Two. Three. Four. Five. Six. Seven.'}))
    (tmp_path / 'beats.json').write_text(json.dumps({'beats': BEATS}))
    (tmp_path / 'editorial.json').write_text(json.dumps({'inputs': {'script_hash': 'h'}}))
    plan = {**good_plan(), 'inputs': {'script_hash': 'h'}}
    (tmp_path / 'directed_plan.json').write_text(json.dumps(plan))
    assert [p for p in gate(CheckContext(tmp_path, stage='plan')).problems if p.severity != 'warning'] == []
    (tmp_path / 'directed_plan.json').write_text(json.dumps({**plan, 'shots': plan['shots'][:1]}))
    assert any('no shot' in p.what for p in gate(CheckContext(tmp_path, stage='plan')).problems)
    (tmp_path / 'directed_plan.json').write_text(json.dumps({**plan, 'inputs': {'script_hash': 'other'}}))
    assert any('locked script' in p.what for p in gate(CheckContext(tmp_path, stage='plan')).problems)


# ---------------------------------------------------------------- honest labels for example photos
def test_accepted_pictures_must_say_what_they_depict():
    ok = {'verdicts': [{'label': 'A', 'verdict': 'accept', 'depiction': 'this_event', 'on_screen_label': ''}]}
    assert assets_v2.validate_verdicts(ok) == []
    unlabeled = {'verdicts': [{'label': 'A', 'verdict': 'accept', 'depiction': 'same_type_example', 'on_screen_label': ''}]}
    assert 'needs an on_screen_label' in assets_v2.validate_verdicts(unlabeled)[0]
    assert assets_v2.validate_verdicts({'verdicts': [{'label': 'A', 'verdict': 'reject'}]}) == [], 'rejects need no label'
    long = {'verdicts': [{'label': 'A', 'verdict': 'accept', 'depiction': 'illustrative', 'on_screen_label': 'x' * 40}]}
    assert 'longer than 32' in assets_v2.validate_verdicts(long)[0]


def test_label_pass_fills_older_decisions_from_the_critic_notes():
    dec = {'shots': [
        {'shot_id': 'b02-s01', 'beat_id': 'b02', 'selected': {'file': 'aq.jpg'},
         'candidates': [{'file': 'aq.jpg', 'title': 'Aquarius', 'critic': {'shows': 'LM before launch', 'reason': 'pre-flight'}}]},
        {'shot_id': 'b04-s01', 'beat_id': 'b04', 'selected': {'file': 'mb.jpg', 'depiction': 'this_event', 'context_label': ''}}]}
    seen = []

    def ask(prompt, **kw):
        seen.append(prompt)
        return {'labels': [{'shot_id': 'b02-s01', 'depiction': 'same_subject_other_time', 'on_screen_label': 'Aquarius before launch'}]}
    out = assets_v2.label_selected(dec, {'b02': 'the crew moved into the lunar module'}, 'en', ask)
    sel = out['shots'][0]['selected']
    assert sel['depiction'] == 'same_subject_other_time' and sel['context_label'] == 'AQUARIUS BEFORE LAUNCH'
    assert 'pre-flight' in seen[0] and 'b04-s01' not in seen[0], 'only unlabelled selections are asked about'


def test_documentary_v2_asks_for_larger_renditions_first_and_legacy_jobs_do_not(tmp_path, monkeypatch):
    from onboarding import archive
    from studio.pro import recipe_sources as rs
    asset = archive.Asset('nasa', 'AS13', 'https://images-assets.nasa.gov/image/x/x~medium.jpg', 'p', 'NASA media', 'NASA')
    assert [a.url.rsplit('~', 1)[1] for a in rs.larger(asset)] == ['large.jpg', 'orig.jpg']
    tried = []

    def fetch(cache, a, folder, name):
        tried.append(a.url)
        if '~large' in a.url:
            raise OSError('403')
        return folder / f'{name}.jpg'
    monkeypatch.setattr(rs, '_search', lambda cache, provider, term, n: [asset] if provider is archive.search_nasa else [])
    monkeypatch.setattr(rs, '_fetch', fetch)
    monkeypatch.setattr(archive, 'relevant', lambda a, q: True)
    rs.archives({'still_query': 'apollo 13'}, 1, tmp_path, job={'profile': 'documentary_v2'})
    assert tried == [asset.url.replace('~medium', '~large'), asset.url.replace('~medium', '~orig')]
    tried.clear()
    rs.archives({'still_query': 'apollo 13'}, 1, tmp_path, job={})
    assert tried == [asset.url], 'legacy jobs keep the medium rendition'


def test_download_cache_never_returns_bytes_that_changed_behind_its_back(tmp_path, monkeypatch):
    """Pilot 26 Nov: a cached path had been overwritten by another search; the wrong picture went out under the
    adapter photo's record."""
    from onboarding import archive
    from studio.pro import recipe_sources as rs
    store = {}
    cache = type('C', (), {'get': lambda self, k, u: store.get(u), 'put': lambda self, k, u, v: store.__setitem__(u, v)})()
    downloads = []

    def download(asset, folder, name):
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / f'{name}.jpg'
        p.write_bytes(b'adapter-' + asset.url.encode())
        downloads.append(asset.url)
        return p
    monkeypatch.setattr(archive, 'download', download)
    a = archive.Asset('nasa', 'mail box', 'https://x/as13-62-8929~large.jpg', 'p', 'NASA media', 'NASA')
    first = rs._fetch(cache, a, tmp_path / 'b05', 'search_nasa_0')
    first.write_bytes(b'a portrait of a flight controller')          # a later search reuses the same file name
    again = rs._fetch(cache, a, tmp_path / 'd06', 'search_nasa_0')
    assert again.read_bytes().startswith(b'adapter-') and len(downloads) == 2, 'changed bytes are downloaded again'


def test_group_photos_protect_every_person_not_only_the_largest_face(monkeypatch):
    from studio.pro import faces as f
    monkeypatch.setattr(f, 'faces', lambda img: ([(.70, .2, .95, .5, .9), (.05, .25, .20, .45, .8), (.25, .25, .40, .45, .8)], 'face'))
    aim = assets_v2.group_subject(None)
    assert aim['box'][0] == .05 and aim['box'][2] == .95 and 'group of 3' in aim['how']


def test_a_beat_whose_shots_were_all_merged_away_is_unfilled(tmp_path):
    plan = {'shots': [{'shot_id': 'b01-s01', 'beat_id': 'b01', 'source': 'stock', 'role': 'illustrative_stock', 'purpose': 'establish',
                       'query': 'harbour', 'seconds': [2, 3], 'motion': 'establish', 'graphic': None}]}
    dec = assets_v2.decide(plan, {'b01': 'Ships were loaded by hand.'}, tmp_path, lambda s, d: [], keep_order,
                           ask=lambda p, **k: {'verdicts': []}, subject=no_subject)
    assert dec['shots'][0]['fallback']['kind'] == 'merge' and dec['unfilled_beats'] == ['b01']


def test_a_detail_shot_prefers_a_new_accepted_picture_and_never_relabels_a_reused_one(tmp_path):
    # Hubble pilot (27 Nov) D1: b03-s02 (purpose detail) re-showed b03-s01's photo under a different label although
    # another accepted picture was on its sheet
    same = photo(11)
    first = archive_file(tmp_path / 'f1', 'grind.jpg', img=same)
    again = archive_file(tmp_path / 'f2', 'grind.jpg', img=same)
    other = archive_file(tmp_path / 'f2', 'polish.jpg', img=photo(12))
    plan = {'hook': {'first_shot': 'b01-s01'}, 'shots': [shot('b01-s01', 'b01'), shot('b01-s02', 'b01', purpose='detail')]}
    ok = {'verdict': 'accept', 'role': 'authentic', 'depiction': 'same_subject_other_time'}

    def ask(prompt, **kw):
        if 'b01-s01' in prompt.split('"shot_id": ')[1][:12]:
            return {'verdicts': [{**ok, 'label': 'A', 'on_screen_label': 'THE MIRROR BEING GROUND'}]}
        return {'verdicts': [{**ok, 'label': 'A', 'on_screen_label': 'BEING POLISHED'},
                             {**ok, 'label': 'B', 'on_screen_label': 'BEING POLISHED'}]}
    find = lambda s, d: {'b01-s01': [first], 'b01-s02': [again, other]}[s['shot_id']]
    dec = assets_v2.decide(plan, {'b01': BEATS[0]['text']}, tmp_path, find, keep_order, ask=ask, subject=no_subject)
    assert dec['shots'][1]['selected']['file'] == 'polish.jpg'
    find = lambda s, d: {'b01-s01': [first], 'b01-s02': [again]}[s['shot_id']]
    dec = assets_v2.decide(plan, {'b01': BEATS[0]['text']}, tmp_path, find, keep_order, ask=ask, subject=no_subject)
    sel = dec['shots'][1]['selected']
    assert sel['reuse_reason'] and sel['context_label'] == 'THE MIRROR BEING GROUND'


def test_flickr_pictures_are_fetched_at_the_larger_size_the_photo_page_lists():
    # Hubble pilot (27 Nov): Openverse gave the 1024 px "_b" file; the M100 payoff was 341 px tall in the video
    from onboarding.archive import Asset
    from studio.pro import recipe_sources
    page = 'https://www.flickr.com/photos/24662369@N07/46127868682'
    html = '{"displayUrl":"\\/\\/live.staticflickr.com\\/4820\\/46127868682_28eee15ffa_h.jpg"} live.staticflickr.com/4820/46127868682_185ae39ccd_k.jpg'
    assert recipe_sources.flickr_sizes(page, get=lambda p: html) == [
        'https://live.staticflickr.com/4820/46127868682_185ae39ccd_k.jpg', 'https://live.staticflickr.com/4820/46127868682_28eee15ffa_h.jpg']
    assert recipe_sources.flickr_sizes('https://example.org/x', get=lambda p: html) == []
    other = Asset('nasa', 't', 'https://images-assets.nasa.gov/image/a/a~medium.jpg', 'https://images.nasa.gov/details/a', 'PD', 'NASA')
    assert [a.url.rsplit('~', 1)[1] for a in recipe_sources.larger(other)] == ['large.jpg', 'orig.jpg']


# ---------------------------------------------------------------- archive connectivity (27 Nov: Commons blocked by name)
def _commons_page(title, licence='Public domain', repo='shared'):
    return {'title': title, 'imagerepository': repo, 'imageinfo': [{
        'url': f'https://upload.wikimedia.org/x/{title[5:]}', 'thumburl': f'https://upload.wikimedia.org/thumb/1280px-{title[5:]}',
        'descriptionurl': f'https://commons.wikimedia.org/wiki/{title}', 'width': 3000, 'height': 2000,
        'extmetadata': {'LicenseShortName': {'value': licence}, 'Artist': {'value': 'Port Authority'}}}]}


def test_commons_falls_back_to_the_official_portal_route_when_its_host_is_unreachable():
    import urllib.error
    from onboarding import archive
    calls = []

    def http(url):
        calls.append(url.split('?')[0])
        if url.startswith(archive.COMMONS_API):
            raise urllib.error.URLError('[Errno -3] Temporary failure in name resolution')
        if url.startswith(archive.PORTAL_SEARCH):
            return {'pages': [{'key': 'File:Ideal_X_1956.jpg'}, {'key': 'File:Local_upload.jpg'}, {'key': 'File:Nc.jpg'}]}
        return {'query': {'normalized': [{'from': 'File:Ideal_X_1956.jpg', 'to': 'File:Ideal X 1956.jpg'}],
                          'pages': {'1': _commons_page('File:Ideal X 1956.jpg'),
                                    '2': _commons_page('File:Local upload.jpg', repo='local'),       # not a Commons file
                                    '3': _commons_page('File:Nc.jpg', licence='CC BY-NC 2.0')}}}     # not reusable
    got = archive.search_commons('Ideal X', 6, http)
    assert [a.title for a in got] == ['Ideal X 1956.jpg'] and got[0].licence == 'Public domain'
    assert calls == [u.rstrip('?') for u in (archive.COMMONS_API, archive.PORTAL_SEARCH, archive.SHARED_REPO_API)]


def test_a_refusal_is_not_a_network_state_and_retries_are_bounded():
    import urllib.error
    from onboarding import archive
    forbidden = urllib.error.HTTPError('https://www.loc.gov', 403, 'Forbidden', {}, None)
    busy = urllib.error.HTTPError('https://x', 503, 'Busy', {}, None)
    assert not archive.is_network(forbidden) and archive.is_network(busy)
    assert archive.is_network(urllib.error.URLError('reset')) and not archive.is_network(ValueError('bad json'))
    slept = []
    real = urllib.request.urlopen
    try:
        def fail(*a, **k):
            raise busy
        urllib.request.urlopen = fail
        with pytest.raises(urllib.error.HTTPError):
            archive._get('https://x', sleep=slept.append)
    finally:
        urllib.request.urlopen = real
    assert slept == [1.0, 3.0], 'three tries, then the failure is reported'


def test_unreachable_archives_make_the_picture_stage_wait_for_a_bounded_time(tmp_path):
    import datetime as dt
    from types import SimpleNamespace
    from studio import stages_v2
    from studio.resources import Wait
    ctx = SimpleNamespace(dir=tmp_path)
    rs = SimpleNamespace(unreachable=lambda space: {'search_commons': 'URLError: reset'}, PROVIDER_ERRORS={})
    t0 = dt.datetime(2026, 11, 27, 9, 0)
    with pytest.raises(Wait, match='search_commons'):
        stages_v2._archives_reachable(ctx, rs, {}, now=t0)
    with pytest.raises(Wait, match='30/45'):
        stages_v2._archives_reachable(ctx, rs, {}, now=t0 + dt.timedelta(minutes=30))
    assert stages_v2._archives_reachable(ctx, rs, {}, now=t0 + dt.timedelta(minutes=46)) == {'search_commons': 'URLError: reset'}
    assert 'unreachable for 46 min' in rs.PROVIDER_ERRORS['search_commons'], 'the decisions record the missing archive'
    rs.unreachable = lambda space: {}
    assert stages_v2._archives_reachable(ctx, rs, {}, now=t0) == {} and not (tmp_path / 'archive_wait.json').exists()


def test_an_archive_drawing_is_a_diagram_without_a_graphic_spec():
    plan = good_plan()
    plan['shots'][0].update(role='diagram', source='archive', query='Ideal-X ship containers', graphic=None)
    assert director.validate(plan, BEATS, CLAIMS) == []
    plan['shots'][0].update(source='graphic')
    assert any('graphic' in p for p in director.validate(plan, BEATS, CLAIMS)), 'a drawn diagram still needs its spec'


def test_relevance_treats_hyphens_as_spaces_and_reads_the_description():
    from onboarding.archive import Asset, relevant
    drawing = Asset('commons', 'Ideal X.jpg', 'u', 'p', 'Public domain', 'K', description='Container steamship Ideal X')
    assert relevant(drawing, 'Ideal-X ship containers')
    assert not relevant(Asset('commons', 'Ships Becalmed on a Rocky Coast.tiff', 'u', 'p', 'PD', 'x'), 'Ideal-X containers')


def test_a_picture_too_small_for_the_vertical_frame_is_refused(tmp_path):
    small = archive_file(tmp_path, 'tiny.jpg', 'NASA media (not copyrighted in the US)', img=photo(3, 416, 316))
    big = archive_file(tmp_path, 'big.jpg', 'NASA media (not copyrighted in the US)', img=photo(4, 1200, 800))
    kept, refused = assets_v2.admit([small, big], shot('b01-s01', 'b01'), BEATS[0]['text'])
    assert [k['file'] for k in kept] == ['big.jpg'] and 'too small' in refused[0]['reasons'][0]


def test_director_rejects_unrenderable_comparisons_and_ungrounded_counters():
    comparison = {'type': 'comparison', 'source': 'c02',
                  'left': {'label': 'Placeholder', 'shape': 'cover outline'},
                  'right': {'label': 'Actual object', 'shape': 'round'}}
    assert director.graphic_problems(comparison)
    source = {'c02': 'The first issue sold nearly a million copies.'}
    counter = {'type': 'counter', 'source': 'c02', 'value': 1_000_000, 'label': 'Nearly one million copies'}
    assert director.graphic_problems(counter, source) == []
    assert director.graphic_problems({**counter, 'value': 700_000}, source)
    assert director.graphic_problems({**counter, 'label': 'One million copies'}, source)
