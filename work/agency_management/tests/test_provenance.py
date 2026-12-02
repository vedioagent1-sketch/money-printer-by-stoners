"""Verified licensed visual sourcing (owner, 26 Nov, after the Apollo 13 pilot): topic-aware source selection, no
fictional footage in factual videos, duplicate photographs, licence records and the release block."""
import json
from pathlib import Path

import pytest

np = pytest.importorskip('numpy')
Image = pytest.importorskip('PIL.Image')
pytest.importorskip('cv2')
from PIL import ImageDraw, ImageEnhance, ImageFilter  # noqa: E402

from sections.pictures import provenance as pv  # noqa: E402
from studio import preflight  # noqa: E402

PILOT_SCRIPT = ('In April 1970, an oxygen tank exploded on Apollo 13, two days into the flight to the Moon. Engineers in '
                'Houston designed a fix. Jim Lovell, Jack Swigert and Fred Haise splashed down on 17 April 1970.')


def photo(seed, w=1200, h=800):
    """A feature-rich synthetic 'photograph' (smooth background + shapes), different for every seed."""
    rng = np.random.default_rng(seed)
    base = rng.normal(0, 1, (h // 8, w // 8)).cumsum(0).cumsum(1)
    base = ((base - base.min()) / (np.ptp(base) + 1e-6) * 160 + 40).astype(np.uint8)
    img = Image.fromarray(base).resize((w, h)).convert('RGB')
    d = ImageDraw.Draw(img)
    for _ in range(140):
        x, y, r = int(rng.integers(0, w)), int(rng.integers(0, h)), int(rng.integers(6, 60))
        col = tuple(int(c) for c in rng.integers(0, 255, 3))
        shape = d.ellipse if rng.integers(0, 2) else d.rectangle
        shape([x - r, y - r, x + r, y + r], outline=col, width=3, fill=col if rng.random() < .3 else None)
    return img


def save(folder, name, img=None, sidecar=None):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    (img or photo(abs(hash(name)) % 1000)).save(path, quality=92)
    if sidecar is not None:
        path.with_suffix('.json').write_text(json.dumps(sidecar))
    return str(path)


def commons(licence, **kw):
    return {'source': 'commons', 'title': kw.get('title', 'Apollo 13 service module'), 'url': kw.get('url', 'https://upload.wikimedia.org/a.jpg'),
            'page': kw.get('page', 'https://commons.wikimedia.org/wiki/File:A.jpg'), 'licence': licence, 'credit': 'NASA / J. Doe'}


# ---------------------------------------------------------------- licences
@pytest.mark.parametrize('text, lic_id, ok', [
    ('Public domain', 'pd', True), ('PD-USGov-NASA', 'pd', True), ('CC0', 'pd', True), ('No known restrictions on publication.', 'unknown', False), ('Not in the public domain', 'unknown', False),
    ('NASA (public domain)', 'pd', True), ('NASA media', 'nasa', True), ('CC BY 4.0', 'cc-by', True), ('CC BY 2.0', 'cc-by', True),
    ('CC BY-SA 4.0', 'cc-by-sa', False), ('CC BY-NC 2.0', 'nc', False), ('CC BY-NC-SA 4.0', 'nc', False), ('CC BY-ND 4.0', 'nd', False),
    ('NASA media (not copyrighted in the US; NASA media guidelines apply)', 'nasa', True), ('© 2020 Ars Technica', 'unknown', False),
    ('Copyright Fox News', 'unknown', False), ('Original artwork', 'own', True), ('Pixabay licence', 'pixabay', True), ('Pexels licence', 'pexels', True), ('', 'unknown', False),
    ('licence not stated by the source', 'unknown', False), ('film studio copyright', 'unknown', False), ('All rights reserved', 'unknown', False),
])
def test_licences_are_normalised_and_only_commercial_modifiable_ones_pass(text, lic_id, ok):
    lic = pv.licence(text)
    assert (lic.id, lic.compatible) == (lic_id, ok)
    assert bool(lic.problem()) is (not ok)


# ---------------------------------------------------------------- topics and source selection
def test_topics_are_classified_without_touching_the_film_channel():
    assert pv.classify({'subject': 'Apollo 13', 'title': 'Apollo 13: the duct-tape fix', 'script': PILOT_SCRIPT}) == pv.FACTUAL
    film_jobs = [{'subject': 'Apollo 13 1995 Ron Howard square filter', 'script': PILOT_SCRIPT},       # the film, by year
                 {'story': 'Marvel Civil War comic', 'script': 'Captain America lost Civil War in 2006.'},
                 {'hook_type': 'statistic', 'subject': 'Sully', 'script': 'In 2009 birds hit Flight 1549. Engineers tested.'},
                 {'recipe_id': 'film_commentary', 'script': PILOT_SCRIPT}, {'format': 'short'},
                 {'title': 'The Joker planned the whole movie', 'script': 'In the film the villain lies.'}]
    assert all(pv.classify(j) == pv.FICTION for j in film_jobs)
    assert pv.classify({'topic_kind': 'factual', 'recipe_id': 'film_commentary'}) == pv.FACTUAL
    assert pv.classify({'recipe_id': 'archive_short'}) == pv.FACTUAL and pv.classify({'recipe_id': 'owner_demo'}) == pv.DEMO


def test_factual_policy_prefers_archives_and_excludes_film_sources():
    pol = pv.policy({'subject': 'Apollo 13', 'script': PILOT_SCRIPT})
    assert pol.recipe_id == 'archive_short' and pol.primary[0] == 'archive' and pol.supplementary == ('stock',)
    assert {'film', 'trailer', 'site', 'web'} <= set(pol.excluded)
    assert pv.policy({'topic_kind': 'factual', 'format': 'long'}).recipe_id == 'documentary_long'
    assert pv.policy({'topic_kind': 'factual', 'recipe_id': 'pro_explainer_short'}).recipe_id == 'pro_explainer_short'
    fiction = pv.policy({'recipe_id': 'film_commentary'})
    assert fiction.kind == pv.FICTION and 'held at release' in fiction.note and 'film' in fiction.primary


def test_sentences_that_state_facts_are_recognised():
    assert pv.states_fact({'text': 'In April 1970, an oxygen tank exploded on Apollo 13.'})
    assert pv.states_fact({'text': 'They landed near Samoa.'}) and pv.states_fact({'text': 'The NASA team waited.'})
    assert not pv.states_fact({'text': 'The real danger was carbon dioxide.'})
    assert not pv.states_fact({'text': 'Would you have trusted duct tape with your life?'})
    assert pv.states_fact({'text': 'The real danger was carbon dioxide.', 'evidence': True})


def test_source_selection_follows_the_topic_policy(monkeypatch, tmp_path):
    from onboarding.recipes import RECIPES
    from studio.pro import recipe_sources as rs
    calls = []

    def provider(name):
        def provide(beat, count, **kw):
            calls.append((name, beat['text'][:12], count))
            return [], []
        return provide
    for name, attr in (('archive', 'archives'), ('graphics', 'motion'), ('stock', 'stock'), ('film', 'film')):
        monkeypatch.setattr(rs, attr, provider(name))
    plan = {'beats': [{'text': 'In April 1970 a tank exploded.'}, {'text': 'The real danger was carbon dioxide.'}]}
    pol = pv.policy({'topic_kind': 'factual'})
    rs.collect(RECIPES['archive_short'], {}, plan, tmp_path, 'ffmpeg', policy=pol)
    assert calls == [('archive', 'In April 197', 4), ('graphics', 'In April 197', 1),
                     ('archive', 'The real dan', 4), ('graphics', 'The real dan', 1), ('stock', 'The real dan', 2)]
    calls.clear()
    rs.collect(RECIPES['film_commentary'], {}, {'beats': plan['beats'][:1]}, tmp_path, 'ffmpeg', policy=pol)
    assert all(name not in ('film',) for name, *_ in calls), 'film sources are excluded for factual topics'


# ---------------------------------------------------------------- fictional footage
def test_fictional_material_is_recognised():
    assert pv.fiction_signals({'file': 'trailer_0003.jpg'})
    assert pv.fiction_signals({'source_url': 'https://m.media-amazon.com/x.jpg', 'page_url': 'https://www.imdb.com/title/tt0112384/'})
    assert pv.fiction_signals({'title': 'Tom Hanks as Jim Lovell in Apollo 13'})
    assert pv.fiction_signals({'description': 'still from the movie'})
    assert not pv.fiction_signals({'title': 'Apollo 13 service module after separation', 'page_url': 'https://images.nasa.gov/details/as13-59-8500'})


def test_letterboxed_film_frames_differ_from_photos_on_black_space():
    film = Image.new('RGB', (1920, 1080), (0, 0, 0))
    film.paste(photo(5, 1920, 804), (0, 138))                        # 2.39 : 1 picture between equal flat bars
    assert pv.letterboxed(film)
    space = Image.fromarray((np.random.default_rng(1).normal(9, 6, (1080, 1920))).clip(0, 255).astype(np.uint8)).convert('RGB')
    space.paste(photo(6, 500, 700), (700, 120))                       # a spacecraft on noisy black, not centred
    assert not pv.letterboxed(space) and not pv.letterboxed(photo(7))


def test_factual_selection_refuses_unlicensed_fictional_and_misused_assets(tmp_path):
    from studio.pro import visuals
    b = tmp_path / 'b01'
    ok = save(b / 'archive', 'commons_0.jpg', sidecar=commons('CC BY 4.0'))
    sa = save(b / 'archive', 'commons_1.jpg', sidecar=commons('CC BY-SA 4.0'))
    film = save(b / 'archive', 'openverse_2.jpg', sidecar={**commons('CC BY 2.0', title='Tom Hanks in Apollo 13 movie still'), 'source': 'openverse'})
    web = save(b / 'film', 's001_web.jpg')
    (b / 'film' / 'Source_Record.json').write_text(json.dumps([{'file': 's001_web.jpg', 'url': 'https://cdn.example-news.com/a.jpg', 'host': 'cdn.example-news.com'}]))
    stock_dir = b / 'stock'
    stock_dir.mkdir(parents=True)
    (stock_dir / 'f_1.mp4').write_bytes(b'x')
    (stock_dir / 'Footage_Record.json').write_text(json.dumps([{'file': 'f_1.mp4', 'id': 'pixabay_1', 'source': 'https://pixabay.com/videos/1/', 'licence': 'Pixabay licence', 'credit': 'someone'}]))
    rejected = []
    fact = {'i': 1, 'text': 'In April 1970 a tank exploded on Apollo 13.'}
    assert visuals.admit([ok, sa, film, web], fact, rejected) == [ok]
    reasons = {r['file']: ' '.join(r['reasons']) for r in rejected}
    assert 'share-alike' in reasons['commons_1.jpg'] and 'licence' in reasons['s001_web.jpg']
    assert 'Tom Hanks' in reasons['openverse_2.jpg'] or 'movie' in reasons['openverse_2.jpg']
    assert visuals.admit([str(stock_dir / 'f_1.mp4')], fact, rejected) == [], 'stock never shows a stated fact'
    assert visuals.admit([str(stock_dir / 'f_1.mp4')], {'i': 2, 'text': 'The danger was carbon dioxide.'}, []) == [str(stock_dir / 'f_1.mp4')]


def test_factual_build_never_uses_the_film_route(monkeypatch):
    from studio.pro import recipe_sources, visuals
    monkeypatch.setattr(visuals, 'collect', lambda *a, **k: pytest.fail('film collect used for a factual topic'))
    monkeypatch.setattr(recipe_sources, 'collect', lambda recipe, job, plan, base, ff, progress=None, policy=None:
                        ([{'i': 1, 'stills': [], 'clips': []}], []))
    monkeypatch.setattr(visuals, 'rank', lambda plan, cands, pool, ff, banned=(): [{'still': None, 'clip': None, 'text': 't'}])
    out = visuals.build({'subject': 'Apollo 13', 'script': PILOT_SCRIPT}, {'beats': [{'text': 'In 1970 it exploded.'}]}, 'x', 'ffmpeg', log=lambda *a: None)
    assert out['source_policy']['kind'] == 'factual' and 'original card' in out['on_topic']


# ---------------------------------------------------------------- duplicates
def test_same_photograph_is_found_across_resize_crop_and_enhancement():
    a = photo(1)
    variants = [a.resize((600, 400)), a.crop((120, 80, 1050, 700)), a.crop((300, 150, 1100, 690)),
                ImageEnhance.Color(ImageEnhance.Contrast(a).enhance(1.5)).enhance(1.4).filter(ImageFilter.SHARPEN),
                Image.blend(a.resize((2400, 1600)), Image.new('RGB', (2400, 1600), (30, 60, 120)), .25)]
    assert all(pv.same_photo(a, v) for v in variants)
    other = photo(2)
    assert not pv.same_photo(a, other) and not pv.same_photo(a, other.crop((100, 100, 900, 700)))


def test_duplicates_lists_only_pairs_of_the_same_photograph(tmp_path):
    a = save(tmp_path, 'a.jpg', photo(11))
    b = save(tmp_path, 'b.jpg', photo(11).crop((100, 50, 1000, 700)).resize((700, 505)))
    c = save(tmp_path, 'c.jpg', photo(12))
    (tmp_path / 'clip.mp4').write_bytes(b'not a picture')
    assert pv.duplicates([a, b, c, str(tmp_path / 'clip.mp4'), a]) == [(a, b)]


# ---------------------------------------------------------------- cache
def test_cache_saves_searches_and_downloads(tmp_path, monkeypatch):
    from onboarding import archive
    from studio.pro import recipe_sources as rs
    now = [1000.0]
    cache = pv.Cache(tmp_path / 'cache', days=1, clock=lambda: now[0])
    runs = []

    def search(term, count, http=None):
        runs.append(term)
        return [archive.Asset('commons', 'Apollo 13', 'https://x/a.jpg', 'https://c/A', 'CC BY 4.0', 'NASA')]
    search.__name__ = 'search_commons'
    assert rs._search(cache, search, 'apollo', 4)[0].licence == 'CC BY 4.0'
    rs._search(cache, search, 'apollo', 4)
    assert runs == ['apollo']
    now[0] += 2 * 86400                                               # expired: searched again
    rs._search(cache, search, 'apollo', 4)
    assert runs == ['apollo', 'apollo']
    fetched = []

    def download(asset, folder, name, fetch=None):
        fetched.append(asset.url)
        return Path(save(folder, f'{name}.jpg', photo(3), sidecar=asset.to_dict()))
    monkeypatch.setattr(archive, 'download', download)
    asset = archive.Asset('commons', 'Apollo 13', 'https://x/a.jpg', 'https://c/A', 'CC BY 4.0', 'NASA')
    first = rs._fetch(cache, asset, tmp_path / 'b01', 'commons_0')
    second = rs._fetch(cache, asset, tmp_path / 'b02', 'commons_0')
    assert fetched == ['https://x/a.jpg'] and first.read_bytes() == second.read_bytes()
    assert json.loads(second.with_suffix('.json').read_text())['licence'] == 'CC BY 4.0'
    stored = ' '.join(f.read_text().lower() for f in (tmp_path / 'cache').rglob('*.json'))
    assert 'key=' not in stored and 'pixabay_key' not in stored and 'authorization' not in stored, 'no credential is cached'


# ---------------------------------------------------------------- records and release enforcement
def export(tmp_path, files, job=None, tagged=False, plan_text=('In 1970 the tank exploded on Apollo 13.',)):
    folder = tmp_path / 'S20991231_1'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'video.mp4').write_bytes(b'export-bytes')
    (folder / 'visuals.json').write_text('{"beats": []}')
    beats = [{'mode': 'still', 'image': f, 'sent': 0, **({'tag': pv.TAGS['en']} if tagged else {})} for f in files]
    (folder / 'storyboard.json').write_text(json.dumps({'beats': beats}))
    job = job or {'subject': 'Apollo 13', 'script': PILOT_SCRIPT}
    prov = pv.build(folder, job, {'beats': [{'text': t} for t in plan_text]}, pv.sha256(folder / 'video.mp4'))
    (folder / pv.FILE).write_text(json.dumps(prov))
    return folder, prov


def test_records_carry_source_creator_licence_attribution_and_evidence(tmp_path):
    f = save(tmp_path / 'b01' / 'archive', 'commons_0.jpg', sidecar={**commons('CC BY 4.0'), 'retrieved_at': '2026-11-26T10:00:00'})
    rec = pv.record_for(f)
    assert rec['source_url'] == 'https://upload.wikimedia.org/a.jpg' and rec['page_url'].startswith('https://commons')
    assert rec['creator'] == 'NASA / J. Doe' and rec['licence']['id'] == 'cc-by' and rec['licence']['compatible']
    assert rec['role'] == pv.AUTHENTIC and rec['verification'] == {'method': 'provider_api', 'provider': 'commons', 'field': 'licence',
                                                                   'value': 'CC BY 4.0', 'page': 'https://commons.wikimedia.org/wiki/File:A.jpg'}
    assert 'by NASA / J. Doe, CC BY' in rec['attribution']
    nasa = pv.record_for(save(tmp_path / 'n', 'search_nasa_0.jpg', sidecar={'source': 'nasa', 'title': 'AS13', 'url': 'u', 'page': 'p', 'licence': 'NASA media', 'credit': 'NASA'}))
    assert nasa['attribution'] == 'AS13 - Credit: NASA' and nasa['licence']['compatible']
    claimed = pv.record_for(save(tmp_path / 'x', 'w.jpg', sidecar={'source': 'web', 'url': 'https://blog/x.jpg', 'licence': 'CC0'}))
    assert claimed['licence']['id'] == 'unknown', 'a licence a web page claims is not verified'
    drawn = pv.record_for(save(tmp_path / 'b03' / 'motion', 'chart.jpg', sidecar={'title': 'Factory motion graphic', 'credit': 'This channel',
                                                                               'licence': 'Original artwork'}))
    assert drawn['role'] == pv.GRAPHIC and drawn['licence']['compatible'], 'graphics.py sidecar = our own work'
    own = pv.record_for(save(tmp_path / 'b02' / 'graphics', 'graphic.jpg'))
    assert own['role'] == pv.GRAPHIC and own['licence']['compatible']


def test_unknown_or_incompatible_licences_block_release(tmp_path):
    web_dir = tmp_path / 'web'
    web = save(web_dir, 's001.jpg')
    (web_dir / 'Source_Record.json').write_text(json.dumps([{'file': 's001.jpg', 'url': 'https://cdn.arstechnica.net/x.jpg', 'host': 'cdn.arstechnica.net'}]))
    sa = save(tmp_path / 'a', 'commons_1.jpg', sidecar=commons('CC BY-SA 4.0'))
    folder, prov = export(tmp_path, [web, sa])
    found = [p for p in pv.problems(folder) if p.severity == 'hold']
    assert any('s001.jpg: licence unknown' in p.what and 'arstechnica' in p.what for p in found)
    assert any('commons_1.jpg' in p.what and 'share-alike' in p.what for p in found)
    evidence = preflight._evidence(folder, 'youtube', set())
    assert any(line.startswith('pictures: Picture s001.jpg') for line in evidence)


def test_licensed_export_passes_and_record_is_bound_to_the_file(tmp_path):
    ok = save(tmp_path / 'a', 'commons_0.jpg', sidecar=commons('Public domain'))
    folder, prov = export(tmp_path, [ok])
    assert pv.problems(folder) == [] and prov['problems'] == []
    assert not [x for x in preflight._evidence(folder, 'youtube', set()) if x.startswith('pictures:')]
    (folder / 'video.mp4').write_bytes(b'another render')
    assert 'another render' in pv.problems(folder)[0].what
    (folder / pv.FILE).unlink()
    assert 'No licence record' in pv.problems(folder)[0].what
    (folder / 'visuals.json').unlink()
    assert pv.problems(folder) == [], 'legacy exports without a pro shot list are not judged here'


def test_fictional_material_in_a_factual_video_blocks_release(tmp_path):
    film = save(tmp_path / 'a', 'openverse_0.jpg', sidecar={**commons('CC BY 2.0', title='Apollo 13 (1995) movie still'), 'source': 'openverse'})
    folder, _ = export(tmp_path, [film])
    assert any('fictional or re-enacted' in p.what for p in pv.problems(folder))
    folder2, _ = export(tmp_path / 'f', [film], job={'recipe_id': 'film_commentary'})
    assert not any('fictional' in p.what for p in pv.problems(folder2)), 'fiction topics may show film material'


def test_generic_footage_on_a_fact_needs_the_illustrative_label(tmp_path):
    d = tmp_path / 'stock'
    d.mkdir()
    still = save(d, 'f_still.jpg')
    (d / 'Footage_Record.json').write_text(json.dumps([{'file': 'f_still.jpg', 'id': 'pexels_9', 'source': 'https://www.pexels.com/video/9/',
                                                        'licence': 'Pexels licence', 'credit': 'A. Person'}]))
    folder, _ = export(tmp_path, [still])
    assert any('illustrative label' in p.what for p in pv.problems(folder))
    folder2, _ = export(tmp_path / 't', [still], tagged=True)
    assert pv.problems(folder2) == []
    folder3, _ = export(tmp_path / 'g', [still], plan_text=('The danger was carbon dioxide.',))
    assert pv.problems(folder3) == []


def test_duplicates_in_the_final_cut_are_reported(tmp_path):
    a = save(tmp_path / 'a', 'commons_0.jpg', photo(21), sidecar=commons('Public domain'))
    b = save(tmp_path / 'b', 'commons_1.jpg', photo(21).crop((80, 60, 1000, 720)), sidecar=commons('Public domain', url='https://u/b.jpg'))
    folder, prov = export(tmp_path, [a, b])
    assert prov['duplicates'] == [['commons_0.jpg', 'commons_1.jpg']]
    assert [p.severity for p in pv.problems(folder)] == ['warning']


def test_pictures_gate_shows_the_licence_problems(tmp_path):
    from sections.base import CheckContext
    from sections.pictures.checks import gate
    web_dir = tmp_path / 'web'
    web = save(web_dir, 's001.jpg')
    (web_dir / 'Source_Record.json').write_text(json.dumps([{'file': 's001.jpg', 'url': 'https://x.example/x.jpg'}]))
    folder, _ = export(tmp_path, [web])
    (folder / 'plan.json').write_text(json.dumps({'beats': [{'text': 'x'}]}))
    (folder / 'visuals.json').write_text(json.dumps({'beats': [{'still': web}]}))
    prov = pv.build(folder, {'topic_kind': 'factual'}, {'beats': [{'text': 'In 1970 x.'}]}, pv.sha256(folder / 'video.mp4'))
    (folder / pv.FILE).write_text(json.dumps(prov))
    assert any('licence unknown' in p.what for p in gate(CheckContext(folder)).problems)


# ---------------------------------------------------------------- render side
def test_render_tags_illustrative_shots_and_adds_required_credits(tmp_path):
    from studio.pro import render
    d = tmp_path / 'stock'
    d.mkdir()
    still = save(d, 'f_still.jpg')
    (d / 'Footage_Record.json').write_text(json.dumps([{'file': 'f_still.jpg', 'id': 'pixabay_3', 'source': 'https://pixabay.com/v/3/',
                                                        'licence': 'Pixabay licence', 'credit': 'u'}]))
    arch = save(tmp_path / 'a', 'commons_0.jpg', sidecar=commons('CC BY 4.0'))
    sb = {'beats': [{'mode': 'still', 'image': still, 'sent': 0}, {'mode': 'still', 'image': arch, 'sent': 1}]}
    job = {'subject': 'Apollo 13', 'script': PILOT_SCRIPT, 'lang': 'de'}
    render.tag_illustrative(sb, job)
    assert sb['beats'][0]['tag'] == 'SYMBOLBILD' and 'tag' not in sb['beats'][1]
    assert 'tag' not in render.tag_illustrative({'beats': [{'image': still}]}, {'recipe_id': 'film_commentary'})['beats'][0]
    folder = tmp_path / 'S20991231_1_DE'
    folder.mkdir()
    (folder / 'video.mp4').write_bytes(b'v')
    (folder / 'storyboard.json').write_text(json.dumps(sb))
    (folder / 'upload.json').write_text(json.dumps({'title': 't', 'description': 'Text'}))
    prov = render.record_provenance(folder, job, {'beats': [{'text': 'Die Gefahr war Kohlendioxid.'}, {'text': 'Am 17. April 1970.'}]})
    desc = json.loads((folder / 'upload.json').read_text())['description']
    assert desc.startswith('Text\n\nBildnachweise:') and 'CC BY' in desc and prov['video_sha256'] == pv.sha256(folder / 'video.mp4')
    render.record_provenance(folder, job, {'beats': [{'text': 'x'}, {'text': 'y'}]})
    assert json.loads((folder / 'upload.json').read_text())['description'].count('Bildnachweise:') == 1


def test_the_label_is_drawn_on_the_frame():
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    W, H = 540, 960
    plain = Image.new('RGB', (W, H), (200, 200, 200))
    out = cv.overlay(plain.copy(), {'tag': 'ILLUSTRATIVE FOOTAGE'}, 0.0, W, H)
    y = int(H * .22) + 4
    assert np.asarray(out)[y, int(W * .05) - 6].tolist() == [0, 0, 0], 'black label box'
    assert np.asarray(cv.overlay(plain.copy(), {}, 0.0, W, H))[y, int(W * .05) - 6].tolist() == [200, 200, 200]

def test_documentary_provenance_is_required_without_legacy_visuals(tmp_path):
    (tmp_path / 'video.mp4').write_bytes(b'test render')
    (tmp_path / 'creative_profile.json').write_text('{"profile_id":"documentary_v2"}')
    assert any(p.severity == 'hold' and 'No licence record' in p.what for p in pv.problems(tmp_path))


def test_stale_compatible_flag_cannot_override_uncertain_rights(tmp_path):
    video = tmp_path / 'video.mp4'
    video.write_bytes(b'test render')
    (tmp_path / 'asset_decisions.json').write_text('{}')
    (tmp_path / pv.FILE).write_text(json.dumps({
        'video_sha256': pv.sha256(video),
        'assets': [{'file': 'image.jpg', 'licence_text': 'No known restrictions on publication.',
                    'verification': {'method': 'provider_api'}, 'licence': {'compatible': True}}],
    }))
    assert any(p.severity == 'hold' and 'licence unknown' in p.what for p in pv.problems(tmp_path))
