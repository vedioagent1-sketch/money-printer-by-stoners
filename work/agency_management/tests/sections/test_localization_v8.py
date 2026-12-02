"""Phase 8.6 (L01-L06): the German copy is an independent adaptation of the LOCKED, corrected English script - beat
and claim map instead of sentence positions, numbers / dates / names preserved, own hook, no generic ending, new facts
held, English pictures only re-judged candidates copied into the German folder."""
import json

import pytest

from sections.tiktok import adapt_v2
from sections.writing import editorial_v2

EN_BEATS = [{'id': f'b{k:02d}', 'text': t, 'purpose': 'context', 'claims': c} for k, (t, c) in enumerate([
    ('On Apollo 13, surviving the explosion was only the start.', ['c09']),
    ('Two days into the flight, an oxygen tank exploded.', ['c01']),
    ('The crew moved into the lunar module.', ['c02']),
    ('It was built for two men for two days.', ['c02']),
    ('Carbon dioxide built up.', ['c03']),
    ('The spare filters were square; the sockets were round.', ['c04']),
    ('Engineers in Houston designed an adapter.', ['c05']),
    ('The crew built it from plastic bags, cardboard and tape.', ['c06']),
    ('On 17 April 1970, all three men splashed down safely.', ['c08'])], 1)]
SCRIPT = ' '.join(b['text'] for b in EN_BEATS)
EN_PRO = {'title': 'Apollo 13: The Air Became the Danger', 'hook_text': 'The air became the danger', 'script': SCRIPT,
          'claims': [{'id': f'c0{k}', 'claim': 'x', 'status': 'verified'} for k in (1, 2, 3, 4, 5, 6, 8, 9)]}
EN_ED = {'decision': 'PASS', 'inputs': {'script_hash': editorial_v2.script_digest(SCRIPT)}}


def src():
    return adapt_v2.english_source(EN_PRO, EN_BEATS, EN_ED)


def de_answer(**over):
    """12 German beats for 9 English ones: splits, a merge and a reorder - mapped by id, never by position."""
    beats = [
        ('Bei Apollo 13 war die Explosion erst der Anfang.', ['b01'], ['c09']),
        ('Zwei Tage nach dem Start explodierte ein Sauerstofftank.', ['b02'], ['c01']),
        ('Die Crew wechselte in die Mondfähre.', ['b03'], ['c02']),
        ('Gebaut war sie für zwei Männer.', ['b04'], ['c02']),
        ('Und nur für zwei Tage.', ['b04'], []),
        ('In der engen Kabine stieg das Kohlendioxid.', ['b05'], ['c03']),
        ('Die Ersatzfilter waren eckig.', ['b06'], ['c04']),
        ('Die Anschlüsse aber rund.', ['b06'], []),
        ('Aus Plastiktüten, Pappe und Klebeband entstand ein Adapter,', ['b08', 'b07'], ['c06', 'c05']),
        ('entworfen von Ingenieuren in Houston.', ['b07'], ['c05']),
        ('Die Crew baute ihn nach Anleitung.', ['b08'], ['c06']),
        ('Am 17. April 1970 landeten alle drei sicher im Pazifik.', ['b09'], ['c08'])]
    d = {'title': 'Apollo 13: Als die Luft knapp wurde', 'hook_text': 'Die Luft wurde zur Gefahr',
         'description': 'Wie ein Adapter aus Pappe drei Leben rettete.',
         'beats': [{'id': f'd{k:02d}', 'text': t, 'purpose': 'context', 'source_beats': s, 'claims': c}
                   for k, (t, s, c) in enumerate(beats, 1)], 'new_facts': [], 'pronunciation': []}
    d.update(over)
    return d


RANGE = (40, 140)


def test_twelve_german_beats_map_to_nine_english_beats_by_id():
    s = src()
    d = de_answer()
    assert adapt_v2.validate(d, s, RANGE) == []
    pro, beats, loc = adapt_v2.build('S1', s, d, EN_PRO['claims'])
    assert len(beats['beats']) == 12 and [b['id'] for b in beats['beats']][:2] == ['d01', 'd02']
    assert loc['map'][8] == {'de': 'd09', 'en': ['b08', 'b07'], 'claims': ['c06', 'c05']}, 'merge + reorder kept explicit'
    assert pro['source_script_hash'] == EN_ED['inputs']['script_hash'] and pro['lang'] == 'de'
    assert pro['script'] == ' '.join(b['text'] for b in beats['beats'])


def test_only_the_locked_corrected_english_script_is_adapted():
    with pytest.raises(ValueError, match='changed after its editorial lock'):
        adapt_v2.english_source(dict(EN_PRO, script=SCRIPT + ' Extra.'), EN_BEATS, EN_ED)
    with pytest.raises(ValueError, match='no editorial PASS'):
        adapt_v2.english_source(EN_PRO, EN_BEATS, {'decision': 'HOLD', 'inputs': {}})


@pytest.mark.parametrize('change,problem', [
    (lambda d: d['beats'][11].update(text='Am 18. April 1970 landeten alle drei sicher im Pazifik.'), 'numbers'),
    (lambda d: d['beats'].pop(11), 'not adapted'),
    (lambda d: d['beats'][0].update(claims=['c08']), 'not in its source beats'),
    (lambda d: d['beats'][1].update(source_beats=['b02', 'b99']), 'existing English beats'),
    (lambda d: d['beats'][0].update(text='Bei Apollo war die Explosion erst der Anfang.'), 'Apollo 13'),
    (lambda d: d.update(hook_text='Apollo 13'), 'title before the colon'),
    (lambda d: d['beats'][11].update(text=d['beats'][11]['text'] + ' Was denkt ihr?'), 'generic'),
    (lambda d: [b.update(claims=[c for c in b['claims'] if c != 'c03']) for b in d['beats']], "claims missing in German: ['c03']")])
def test_validation_refuses_changed_facts_lost_claims_and_weak_packaging(change, problem):
    d = de_answer()
    change(d)
    assert any(problem in p for p in adapt_v2.validate(d, src(), RANGE)), adapt_v2.validate(d, src(), RANGE)


def test_new_facts_hold_the_copy_and_the_german_editorial_readapts_with_the_critique():
    from sections.setup import profile
    snap = profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'de')
    s = src()
    pro, _, _ = adapt_v2.build('S1', s, de_answer(), EN_PRO['claims'])
    calls = []

    def ask(prompt, **kw):
        calls.append(prompt)
        if prompt.startswith('ROLE: You are a separate, critical documentary editor'):
            good = len([c for c in calls if 'critical documentary editor' in c]) > 1
            r = 5 if good else 2
            from sections.writing import editorial_v2
            dims = list(editorial_v2.RUBRIC_V2['weights'])
            return {'ratings': {k: {'rating': r, 'reason': 'x', 'quotes': []} for k in dims},
                    'defects': [] if good else [{'dimension': k, 'severity': 'high', 'kind': 'craft', 'quote': f'q {k}',
                                                 'what': 'w', 'impact': 'i', 'fix_hint': 'f'} for k in dims],
                    'revision_requests': ['shorter hook'], 'verdict': 'ACCEPT' if good else 'REVISE'}
        return de_answer(hook_text='Plötzlich fehlte Luft')
    final, rec, beats, loc = adapt_v2.editorial(pro, s, snap, ask=ask, job_id='S1')
    assert rec['decision'] == 'PASS' and final['hook_text'] == 'Plötzlich fehlte Luft'
    assert any('previous_critique' in c for c in calls), 'the re-adaptation sees the critique'
    assert rec['inputs']['source_script_hash'] == s['script_hash'] and loc['map']


def test_english_pictures_are_copied_with_their_licence_and_never_written_in_place(tmp_path):
    from studio import stages_v2
    en = tmp_path / 'EN'
    (en / 'sources' / 'b09-s01').mkdir(parents=True)
    pic = en / 'sources' / 'b09-s01' / 'splash.jpg'
    pic.write_bytes(b'jpg')
    pic.with_suffix('.json').write_text(json.dumps({'licence': 'NASA media', 'source': 'nasa'}))
    (en / 'asset_decisions.json').write_text(json.dumps({'shots': [
        {'shot_id': 'b09-s01', 'beat_id': 'b09', 'selected': {'path': str(pic)}},
        {'shot_id': 'b02-s01', 'beat_id': 'b02', 'selected': {'path': str(pic)}}]}))
    de = tmp_path / 'DE'
    de.mkdir()
    (de / 'localization.json').write_text(json.dumps({'english_video': str(en), 'map': [{'de': 'd12', 'en': ['b09']}]}))
    ctx = type('C', (), {'dir': de})()
    got = stages_v2.reuse_candidates(ctx, {'beat_id': 'd12'}, de / 'sources' / 'd12-s01')
    assert got == [str(de / 'sources' / 'd12-s01' / 'reuse' / 'splash.jpg')]
    assert (de / 'sources' / 'd12-s01' / 'reuse' / 'splash.json').exists(), 'the licence record travels with the file'
    assert stages_v2.reuse_candidates(ctx, {'beat_id': 'd01'}, de / 'x') == [], 'no mapped English beat, no reuse'
    assert sorted(p.name for p in (en / 'sources' / 'b09-s01').iterdir()) == ['splash.jpg', 'splash.json']


def test_german_beats_get_german_shot_ids_through_director_and_gate(tmp_path):
    from sections.planning import director
    beats = [{'id': 'd01', 'text': 'Bei Apollo 13 wurde die Luft knapp.'}]
    shot = {'shot_id': 'd01-s01', 'beat_id': 'd01', 'claims': [], 'purpose': 'evidence', 'role': 'authentic_photo',
            'source': 'archive', 'query': 'Apollo 13', 'motion': 'evidence_hold', 'seconds': [2, 3], 'graphic': None}
    assert director.validate({'shots': [shot]}, beats, set()) == [], 'pilot 26 Nov: d01-s01 was refused'
    assert director.validate({'shots': [dict(shot, shot_id='b01-s01')]}, beats, set()), 'the id must belong to its beat'


def test_the_german_copy_keeps_the_english_job_metadata():
    pro, _, _ = adapt_v2.build('S1_DE', src(), de_answer(), EN_PRO['claims'],
                               inherit={'subject': 'Apollo 13', 'profile': 'documentary_v2', 'script': 'never copied'})
    assert pro['subject'] == 'Apollo 13' and pro['profile'] == 'documentary_v2' and pro['script'] != 'never copied'
    from onboarding import archive
    assert archive.is_space_topic('AS13-62-8929 mail box purging carbon dioxide lunar module')


def test_dates_are_not_names_that_must_survive_verbatim():
    assert adapt_v2.proper_names('Hubble was launched on April 24, 1990 and fixed in December 1993 on Apollo 13 day.') == ['Apollo 13']


def test_an_english_hold_after_locking_does_not_block_the_german_copy(tmp_path, monkeypatch):
    # Hubble pilot (27 Nov): the English video waited only for the owner's listening; its German copy sat idle
    from types import SimpleNamespace
    from studio import stages_v2
    from studio.resources import Wait
    from studio.stages_v2 import Hold
    en = tmp_path / 'S1'
    en.mkdir()
    monkeypatch.setattr('sections.tiktok.run.english_dir', lambda ctx: en)
    ctx = SimpleNamespace(dir=tmp_path / 'S1_DE')

    def state(status, visuals):
        (en / 'state.json').write_text(json.dumps({'status': status, 'stages': {'visuals': {'status': visuals}}}))
    state('failed', 'done')
    assert stages_v2._english(ctx) == en, 'held at review: the locked script can be adapted'
    state('failed', 'failed')
    with pytest.raises(Hold):
        stages_v2._english(ctx)
    state('running', 'pending')
    with pytest.raises(Wait):
        stages_v2._english(ctx)
