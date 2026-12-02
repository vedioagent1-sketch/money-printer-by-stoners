"""Phase 8.10c visual feasibility research: the director plans around a verified inventory of real, licensed archive
assets; a story the archives cannot illustrate is rejected before any AI plans it. No network, no AI."""
import json

import pytest

from onboarding import archive
from sections.planning import director
from sections.setup import profile
from studio.pro import visual_inventory as vi

PRO = {'title': 'Apollo 13’s Square Peg in a Round Hole',
       'script': ("On Apollo 13, carbon dioxide reached dangerous levels inside the lunar module. The command module's "
                  "square filters wouldn't fit the round openings. Ground engineers found a way to attach one filter with "
                  "bags, cardboard and tape. Minutes after installation, carbon dioxide levels dropped."),
       'broll': ['NASA photo of the improvised "mailbox" rig; original diagram of filter, bag and hose.',
                 'Original labelled square-vs-round diagram'],
       'brief': {'visual_feasibility': 'NASA archive photos'}}
BEATS = [{'id': 'b01', 'text': 'On Apollo 13, carbon dioxide reached dangerous levels inside the lunar module.'},
         {'id': 'b02', 'text': "The command module's square filters wouldn't fit the round openings."},
         {'id': 'b03', 'text': 'Ground engineers found a way to attach one filter with bags, cardboard and tape.'},
         {'id': 'b04', 'text': 'Minutes after installation, carbon dioxide levels dropped.'}]


def a(title, desc='', source='nasa'):
    return archive.Asset(source, title, f'https://img/{title}', f'https://page/{title}', 'public domain', 'NASA',
                         description=desc)


LIBRARY = [a('Apollo 8 crew'), a('LAUNCH - APOLLO XIII - LUNAR LANDING MISSION', 'Apollo 13 launch'),
           a('Interior view of "mail box" for purging carbon dioxide', 'Apollo 13 lunar module mail box filter bag tape'),
           a('Apollo 13 Splashdown and Recovery', 'April 1970', source='nasa_video'),
           a('Square peg, round hole', 'a toy', source='openverse')]


def fake_search(calls):
    def search(provider, term, n):
        calls.append((provider.__name__, term))
        return LIBRARY
    return search


def test_subjects_and_seeds_put_the_brief_first():
    assert vi.topic_names(PRO) == ['Apollo 13']
    assert vi.topic_names({'script': 'In 1954, Fredric Wertham testified. DC kept the seal until January 2011.'}) == \
        ['Fredric Wertham'], 'a month is not a story subject (28 Nov: "January" pulled in cats and Steve Jobs)'
    assert vi.mentions('LAUNCH - APOLLO XIII', ['Apollo 13']) and not vi.mentions('Apollo 8 crew', ['Apollo 13'])
    terms, anchor, hints, names = vi.seeds(PRO, BEATS)
    assert anchor == 'Apollo 13' and terms[0] == 'Apollo 13'
    assert 'Apollo 13 improvised mailbox rig' in terms, 'the brief picture hint, anchored'
    assert not any('square-vs-round' in t for t in terms), 'a graphic description is not an archive search'


def test_inventory_is_relevant_ranked_and_cached_searches_are_bounded():
    calls = []
    inv = vi.build(PRO, BEATS, fake_search(calls), space=True,
                   providers=[archive.search_nasa, archive.search_nasa_video])
    titles = [r['title'] for r in inv['assets']]
    assert 'Apollo 8 crew' not in titles and 'Square peg, round hole' not in titles, 'only the story\'s subject'
    assert titles[0].startswith('Interior view of "mail box"') and inv['assets'][0]['from_brief']
    assert {r['kind'] for r in inv['assets']} == {'photo', 'film'} and inv['assets'][0]['id'] == 'v01'
    assert len(calls) <= 2 * vi.MAX_SEEDS
    assert vi.coverage_problem(inv, BEATS) is None or 'b0' in vi.coverage_problem(inv, BEATS)


def test_a_story_the_archives_cannot_illustrate_is_rejected_early():
    inv = {'assets': [{'id': 'v01'}], 'coverage': {'b01': ['v01'], 'b02': [], 'b03': [], 'b04': []}}
    assert 'only 1 licensed archive asset' in vi.coverage_problem(inv, BEATS)
    inv = {'assets': [{'id': 'v01'}, {'id': 'v02'}], 'coverage': {'b01': ['v01'], 'b02': ['v02'], 'b03': [], 'b04': []}}
    assert 'beat(s) b03, b04' in vi.coverage_problem(inv, BEATS)
    inv['coverage']['b03'] = ['v01']
    assert vi.coverage_problem(inv, BEATS) is None, 'one uncovered beat can be an original graphic'


def test_the_director_plans_only_around_inventory_assets():
    inventory = [{'id': 'v01', 'kind': 'photo', 'title': 'mail box'}, {'id': 'v02', 'kind': 'film', 'title': 'Splashdown'}]
    snap = profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'en')
    p = director.prompt({'title': 't', 'claims': []}, BEATS, snap, [], None, inventory)
    assert '"asset_inventory"' in p and 'never a document, page or picture that is not in the inventory' in p

    def shot(sid, **kw):
        return {'shot_id': sid, 'beat_id': sid[:3], 'claims': [], 'purpose': 'evidence', 'role': 'authentic_photo',
                'source': 'archive', 'query': 'q', 'motion': 'evidence_hold', 'seconds': [2, 3], **kw}
    plan = {'shots': [shot('b01-s01', asset_ref='v01'), shot('b02-s01', asset_ref='v09'),
                      shot('b03-s01', asset_ref='v01'), shot('b04-s01', asset_ref='v01', role='authentic_footage')]}
    out = ' | '.join(director.validate(plan, BEATS, set(), None, inventory))
    assert 'b02-s01: an archive shot needs "asset_ref"' in out and 'each inventory asset at most once: v01' in out
    assert 'b04-s01: authentic_footage needs a kind "film" asset' in out
    assert director.PROMPT_REVISION == 'p4-director-8'


def test_plans_per_inventory_are_bounded_and_coverage_is_checked_before_any_ai(tmp_path, monkeypatch):
    from sections.engine.context import Hold
    from studio import stages_v2
    from studio.pro import recipe_sources
    monkeypatch.setattr(recipe_sources, '_cache', lambda: None)
    monkeypatch.setattr(recipe_sources, '_search', lambda cache, p, q, n: LIBRARY)
    ctx = type('C', (), {'dir': tmp_path})()
    snap = {'payload': {'graphic_share_max': 0.3}}
    beats = BEATS[:2]
    pro = {**PRO, 'script': BEATS[0]['text'] + ' ' + BEATS[1]['text']}
    for n in range(1, stages_v2.MAX_PLANS + 1):
        try:
            stages_v2._inventory(ctx, pro, beats, snap)
        except Hold as h:
            assert 'visual feasibility' in str(h)
        assert json.loads((tmp_path / vi.FILE).read_text())['plan_attempts'] == n
    with pytest.raises(Hold, match='3 plans were made from this asset inventory'):
        stages_v2._inventory(ctx, pro, beats, snap)


def test_review_findings_27_nov_labels_and_graphics():
    """Second Apollo diagnostic review (45/100): an unlabelled museum example read as flown hardware, and a
    'before / after' comparison of two identical squares showed nothing."""
    from sections.pictures import assets_v2
    bad = {'depiction': 'same_type_example', 'on_screen_label': 'COMMAND MODULE SCRUBBER ASSEMBLY'}
    assert 'must say it is an example' in assets_v2.depiction_problems(bad)[0]
    assert assets_v2.depiction_problems({**bad, 'on_screen_label': 'SAME TYPE OF FILTER'}) == []
    assert assets_v2.depiction_problems({**bad, 'on_screen_label': 'MUSEUM EXAMPLE'}) == []
    same = {'type': 'comparison', 'left': {'label': 'Before', 'shape': 'square'}, 'right': {'label': 'After', 'shape': 'square'}}
    assert 'shape contrast' in ' '.join(director.graphic_problems(same))
    fit = {'type': 'comparison', 'left': {'label': 'CM filter', 'shape': 'square'}, 'right': {'label': 'LM opening', 'shape': 'round'}}
    assert not any('shape contrast' in p for p in director.graphic_problems(fit))


def test_the_opening_label_and_exhibit_stamp_keep_clear_of_the_hook():
    from PIL import Image, ImageDraw
    from sections.setup import presets
    from studio.pro import style_v2
    W, H = 1080, 1920
    look = style_v2.Look(presets.resolve({'voice': 'kokoro_michael', 'styles': {'investigative': 1}}), [], W, H)
    d = ImageDraw.Draw(Image.new('RGB', (W, H)))
    shot = {'shot_id': 'b01-s01', 'beat_id': 'b01', 'kind': 'still'}
    bottom = look.title_bottom(d, "WONDER WOMAN'S CREATOR INVENTED A LIE TEST", shot)
    assert bottom > H * .21, 'a three-line typed hook reaches past the old label line (the 27 Nov collision)'
    look.hook_until = {'b01-s01': 3}
    if look.render_cfg(shot)['still'] == 'evidence':
        frames = list(look.still_frames(shot, Image.new('RGB', (400, 300), (200, 200, 200)), 5, 2, False))
        def red(im):
            small = im.resize((W // 8, H // 8))
            return sum(1 for p in small.getdata() if p[0] > 150 and p[1] < 80 and p[2] < 80)
        assert red(frames[0]) < red(frames[4]), 'the red EXHIBIT stamp appears only after the hook title'


def test_creative_score_counts_only_what_was_judged_and_never_passes_unheard():
    """28 Nov calibration: Apollo render 3 showed "42/100" - 42 of a reachable 80, because the unheard voice and audio
    counted as 0. The total is now over the judged dimensions; an unverified video still never passes."""
    from sections.review import creative_v2 as cq
    rubric = profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'en')['payload']['creative_rubric']
    r3 = {'ratings': {'story': {'rating': 4}, 'visual_storytelling': {'rating': 2}, 'factual_integrity': {'rating': 2},
                      'voice': {'rating': None}, 'editing': {'rating': 2}, 'captions': {'rating': 4}, 'audio': {'rating': None}},
          'defects': []}
    s = cq.score(r3, rubric, {'technical': True, 'listened': (None, 'HUMAN_REVIEW')})
    assert s['total_raw'] == 42.0 and s['judged_weight'] == 80 and s['total'] == 52.5
    great = {'ratings': {k: {'rating': 5} for k in cq.DIMENSIONS}, 'defects': []}
    for k in ('voice', 'audio'):
        great['ratings'][k] = {'rating': None}
    s = cq.score(great, rubric, {'technical': True, 'listened': (None, 'HUMAN_REVIEW')})
    assert s['total'] == 100.0 and s['decision'] == 'UNVERIFIABLE', 'a perfect picture review still needs the voice heard'
    assert cq.REVIEWER_REVISION == 'p8-creative-4'
    p = cq.prompt({'language': 'en', 'approved_reference': {'owner_approved': True, 'treatments': ['x']}})
    assert 'OWNER watched a finished video in this exact look' in p and 'SEVERITY: critical/high only when' in p
    assert 'OWNER watched' not in cq.prompt({'language': 'en'})


def test_subjects_named_in_the_research_brief_count_even_when_the_script_drops_them():
    pro = {'title': 'How a 1954 Senate Hearing Changed Comic Books',
           'script': 'In 1954, a hearing on comic books was broadcast. DC Comics followed the Comics Code until 2011.',
           'broll': ['Public-domain portrait of Fredric Wertham'],
           'brief': {'visual_feasibility': 'Public-domain photos of Fredric Wertham and Estes Kefauver'}}
    terms, anchor, hints, names = vi.seeds(pro, [{'id': 'b01', 'text': pro['script']}])
    assert {'Fredric Wertham', 'Estes Kefauver'} <= set(names) and anchor in ('DC Comics', 'Comics Code')


def test_credits_labels_and_timeline_text_stay_inside_the_frame():
    """28 Nov Comics Code review: credits, the evidence-print strip and timeline events ran off the right edge."""
    from PIL import Image, ImageDraw, ImageFont
    from studio.pro import graphics, render_v2
    d = ImageDraw.Draw(Image.new('RGB', (1080, 1920)))
    f = ImageFont.load_default(size=40) if hasattr(ImageFont, 'load_default') else ImageFont.load_default()
    long = 'PHOTO: GOVERNMENT PRINTING OFFICE (1861 - 12/1 / PUBLIC DOMAIN AND A VERY LONG TAIL OF WORDS'
    out = graphics.fit_text(d, long, f, 600)
    assert out.endswith('…') and d.textbbox((0, 0), out, font=f)[2] <= 600
    assert graphics.fit_text(d, 'SHORT', f, 600) == 'SHORT'
    lines = graphics.fit_lines(d, 'INDUSTRY SETS UP THE AUTHORITY AND ITS SEAL OF APPROVAL FOR COMICS', f, 500, 2)
    assert len(lines) <= 2 and all(d.textbbox((0, 0), ln, font=f)[2] <= 500 for ln in lines)
    frames = list(graphics.timeline_frames({'events': [[1954, 'Industry sets up the Comics Code Authority'],
                                                       ['January 2011', 'DC Comics announces it is leaving the code']]},
                                           3, 540, 960, (255, 214, 90)))
    assert frames and frames[-1].size == (540, 960)
    rec_dir = __import__('tempfile').mkdtemp()
    import json, pathlib
    p = pathlib.Path(rec_dir) / 'a.json'
    p.write_text(json.dumps({'credit': 'Unknown authorUnknown author or not provided', 'licence': 'Public domain'}))
    assert 'UNKNOWN AUTHORUNKNOWN' not in render_v2.credit_text({'asset': str(p.with_suffix('.jpg'))}).upper()


def test_a_small_subject_is_printed_as_a_detail_and_documents_do_not_repeat():
    """Comics Code sample review: the Code seal was a tiny mark in a whole-display photo, and three pages of one hearing
    record ran in a row."""
    from PIL import Image
    from studio.pro import style_v2
    art = Image.new('RGB', (766, 1362))
    seal = {'subject_box': [0.14, 0.22, 0.22, 0.40], 'camera': {'roi': [114.0, 921.0, 293.0, 1182.0]}}
    out = style_v2.detail_of(art, seal)
    assert out.width < art.width * .8 and out.height < art.height, 'printed as a detail'
    assert out.width >= 0.08 * 766 and out.height >= 0.18 * 1362, 'the whole subject stays in the detail'
    assert style_v2.detail_of(art, {'subject_box': [0.1, 0.1, 0.8, 0.7]}) is art, 'a big subject: whole photo'
    assert style_v2.detail_of(art, {'camera': {'roi': [114.0, 921.0, 293.0, 1182.0]}}) is art, \
        'the face-protection roi is never used to pick a detail (it boxed Superman\'s face, not the seal)'
    from sections.pictures import assets_v2
    assert assets_v2.subject_box({'subject_box': [0.5, 0.2, 0.4, 0.3]}) is None and assets_v2.subject_box({}) is None
    inventory = [{'id': f'v0{i}', 'kind': 'photo', 'title': f"Hearings Before the Senate Judiciary Committee's page {i}"}
                 for i in range(1, 4)] + [{'id': 'v04', 'kind': 'photo', 'title': 'Approved by the Comics Code Authority'}]

    def shot(sid, ref):
        return {'shot_id': sid, 'beat_id': sid[:3], 'claims': [], 'purpose': 'evidence', 'role': 'authentic_photo',
                'source': 'archive', 'asset_ref': ref, 'query': 'q', 'motion': 'evidence_hold', 'seconds': [2, 3]}
    beats = [{'id': 'b01', 'text': 'a'}, {'id': 'b02', 'text': 'b'}]
    three = {'shots': [shot('b01-s01', 'v01'), shot('b01-s02', 'v02'), shot('b02-s01', 'v03'), shot('b02-s02', 'v04')]}
    assert 'third consecutive shot' in ' '.join(director.validate(three, beats, set(), None, inventory))
    two = {'shots': [shot('b01-s01', 'v01'), shot('b01-s02', 'v02'), shot('b02-s01', 'v04'), shot('b02-s02', 'v03')]}
    assert not any('consecutive' in p for p in director.validate(two, beats, set(), None, inventory))


def test_brief_list_items_are_separate_subjects():
    pro = {'title': 'T', 'script': 'Captain America punched Hitler in December 1940.',
           'brief': {'visual_feasibility': 'Public-domain photos of Mayor Fiorello La Guardia, Adolf Hitler, Jack Kirby'}}
    names = vi.seeds(pro, [{'id': 'b01', 'text': pro['script']}])[3]
    assert 'Jack Kirby' in names and 'Fiorello La Guardia' in ' '.join(names), names
    assert not any(len(n.split()) > 4 for n in names), names


def test_reported_claims_are_page_checked_too():
    """28 Nov full-length review: REPORTED claims were never page-checked, so the editor saw no evidence for them; a
    REPORTED 'verified' claim whose quote is not on its page now drops to 'partial' (unverified at the facts gate)."""
    from sections.facts import factcheck_v2
    page = {'ok': True, 'status': 200, 'final_url': 'https://x.org/p', 'text': 'Menacing groups of people loitered '
            'outside of the offices and police protection was posted.', 'ms': 1}
    ok = {'id': 'c05', 'label': 'REPORTED', 'status': 'verified', 'claim': 'Menacing groups loitered outside.',
          'sources': [{'url': 'https://x.org/p', 'excerpt': 'Menacing groups of people loitered outside of the offices'}]}
    bad = {**ok, 'id': 'c06', 'sources': [{'url': 'https://x.org/p', 'excerpt': 'Bund members stood outside every day'}]}
    res = {'claims': [ok, bad]}
    factcheck_v2.confirm_sources(res, lambda u: dict(page), {})
    assert res['claims'][0]['status'] == 'verified' and res['claims'][0]['source_check']['confirmed']
    assert res['claims'][0]['sources'][0]['check'].get('page_context')
    assert res['claims'][1]['status'] == 'partial' and not res['claims'][1]['source_check']['confirmed']
    assert factcheck_v2.problems(res) == ['c05: no factual basis remains for the documentary; verify or correct this claim',
                                          'c06: no factual basis remains for the documentary; verify or correct this claim'], \
        'the FACT gate itself is unchanged (no FACT claim here)'
