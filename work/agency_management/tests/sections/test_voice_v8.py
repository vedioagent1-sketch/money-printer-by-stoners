"""Phase 8.5 (V01-V06): pronunciation lexicons separate from the display text, numbers and dates read correctly in
English and German, bounded cached segments with exact offsets, edit-distance alignment with explicit equivalences,
flags that drive targeted repair, and honest 'needs listening' for critical names whatever ASR says."""
import pytest

from sections.voice import align, lexicon, segments

BEATS = [{'id': 'b01', 'text': 'On 17 April 1970, Haise and Swigert came home.'},
         {'id': 'b02', 'text': 'The CO2 level fell, and Apollo 13 was safe. They lived.'}]


def test_lexicon_changes_only_the_spoken_text_and_only_whole_words():
    ps = lexicon.pieces('Haise met Haiselton; Swigert\'s CO2 check.', 'en')
    assert lexicon.spoken(ps) == "Haze met Haiselton; Swy-gert's carbon dioxide check."
    assert [p['display'] for p in ps] == 'Haise met Haiselton; Swigert\'s CO2 check.'.split(), 'display spelling untouched'
    assert {r['rule'] for r in lexicon.applied(ps)} == {'lex:Haise', 'lex:Swigert', 'lex:CO2'}
    assert lexicon.needs_listening(ps) == ['Haise', 'Swigert', 'CO2']


@pytest.mark.parametrize('text,want', [
    ('On 17 April 1970 they landed.', 'On the seventeenth of April nineteen seventy they landed.'),
    ('Apollo 13 had 3 men.', 'Apollo thirteen had three men.'),
    ('It was 12.5 percent.', 'It was twelve point five percent.')])
def test_english_numbers_and_dates(text, want):
    assert lexicon.spoken(lexicon.pieces(text, 'en')) == want


@pytest.mark.parametrize('text,want', [
    ('Am 17. April 1970 landeten sie.', 'Am siebzehnten April neunzehnhundertsiebzig landeten sie.'),
    ('Der 3. Versuch klappte beim 2. Mal.', 'Der dritte Versuch klappte beim zweiten Mal.'),
    ('Die Mondfähre hielt 4 Tage.', 'Die Mondfähre hielt vier Tage.')])
def test_german_numbers_dates_and_ordinals(text, want):
    assert lexicon.spoken(lexicon.pieces(text, 'de')) == want


def test_german_sentence_split_keeps_dates_ordinals_and_abbreviations():
    t = 'Am 17. April 1970 landeten sie. Der 3. Versuch klappte, z.B. mit Klebeband. Dann kam Haise.'
    assert lexicon.sentences(t, 'de') == ['Am 17. April 1970 landeten sie.', 'Der 3. Versuch klappte, z.B. mit Klebeband.',
                                         'Dann kam Haise.']


def test_segments_cover_the_script_exactly_and_merge_fragments():
    segs = segments.plan(BEATS, 'en')
    assert ' '.join(s['display'] for s in segs) == ' '.join(b['text'] for b in BEATS)
    assert [s['id'] for s in segs] == ['b01-01', 'b02-01'], '"They lived." is too short to synthesize alone: joined'
    assert segs[0]['gap_after'] == pytest.approx(0.30 + segments.BEAT_EXTRA) and segs[-1]['gap_after'] == 0


def test_fingerprint_changes_with_what_shapes_the_audio_and_nothing_else():
    seg = segments.plan(BEATS, 'en')[0]
    v = {'model': 'm', 'revision': '1', 'params': {'exaggeration': .5}}
    fp = segments.fingerprint(seg, 'en', v, 1)
    assert fp == segments.fingerprint(dict(seg, prev='other neighbour'), 'en', v, 1), 'neighbours are context, not audio'
    assert fp != segments.fingerprint(seg, 'en', v, 2)
    assert fp != segments.fingerprint(seg, 'en', dict(v, params={'exaggeration': .6}), 1)
    assert fp != segments.fingerprint(dict(seg, spoken=seg['spoken'] + ' x'), 'en', v, 1)
    assert fp != segments.fingerprint(dict(seg, rule_keys=['lex:Haise@2']), 'en', v, 1), 'a revised respelling re-synthesizes'


def test_layout_gives_exact_sample_offsets_with_gaps_outside_speech():
    segs = segments.plan(BEATS, 'en')
    places = segments.layout(segs, {'b01-01': 2.0, 'b02-01': 1.5}, 24000)
    assert places[0]['offset_samples'] == 0 and places[0]['samples'] == 48000
    assert places[1]['offset_samples'] == 48000 + round(segs[0]['gap_after'] * 24000)


# ---------------------------------------------------------------- alignment
def asr(text, t0=0.0, per=0.3, prob=0.95):
    out, t = [], t0
    for w in text.split():
        out.append({'text': ' ' + w, 'start': round(t, 3), 'end': round(t + per - .05, 3), 'probability': prob})
        t += per
    return out


def run(heard, prob=0.95, beats=BEATS, lang='en'):
    segs = segments.plan(beats, lang)
    words = asr(heard, prob=prob)
    spans = {s['id']: (0.0, 30.0) for s in segs}
    return segs, align.align(segs, words, lang, lexicon.load(lang), spans, (lang, 0.99))


def test_homophones_digits_and_compounds_are_accepted_equivalences():
    segs, r = run('On 17th April 1970 Hayes and Swigert came home. The carbon dioxide level fell, and Apollo thirteen was safe. They lived.')
    assert r['accuracy'] == 1.0 and not align.blocking(r)
    listen = [f['term'] for f in r['flags'] if f['kind'] == 'needs_listening']
    assert {'Haise', 'Swigert', 'CO2'} <= set(listen), 'a perfect transcript never verifies pronunciation'
    w = r['words']
    assert [x['text'] for x in w] == ' '.join(b['text'] for b in BEATS).split(), 'captions keep the display spelling'
    assert all(x['aligned'] for x in w) and all(a['end'] <= b['start'] + 1e-6 for a, b in zip(w, w[1:]))
    assert w[0]['beat_id'] == 'b01' and w[-1]['beat_id'] == 'b02'


def test_wrong_number_on_a_critical_token_blocks_and_targets_its_segment():
    _, r = run('On the seventeenth of April nineteen seventy Hayes and Swigert came home. The carbon dioxide level fell, and '
               'Apollo fourteen was safe. They lived.')
    kinds = {(f['kind'], f['severity'], f['segment']) for f in align.blocking(r)}
    assert ('substituted', 'critical', 'b02-01') in kinds
    assert align.repair_targets(r) == ['b02-01'], 'repair re-takes only the affected segment'


def test_missing_ending_repeated_words_and_uncertain_names_are_flagged():
    _, r = run('On the seventeenth of April nineteen seventy Hayes and Swigert came. The the carbon dioxide level fell, and '
               'Apollo thirteen was safe. They lived.', prob=0.3)
    kinds = {f['kind'] for f in r['flags']}
    assert {'incomplete_ending', 'repeated', 'asr_uncertain'} <= kinds
    assert set(align.repair_targets(r)) == {'b01-01', 'b02-01'}
    missing = next(x for x in r['words'] if x['text'] == 'home.')
    assert not missing['aligned'] and missing['start'] >= next(x for x in r['words'] if x['text'] == 'came')['end']


def test_wrong_language_is_critical():
    segs = segments.plan(BEATS, 'en')
    r = align.align(segs, asr('irgendwas ganz anderes'), 'en', lexicon.load('en'), {s['id']: (0, 9) for s in segs}, ('de', .9))
    assert any(f['kind'] == 'language_mismatch' and f['severity'] == 'critical' for f in r['flags'])


def test_german_alignment_with_ordinal_endings_and_respelled_names():
    beats = [{'id': 'b01', 'text': 'Am 17. April 1970 landeten Lovell, Haise und Swigert sicher im Pazifik.'}]
    _, r = run('Am 17. April 1970 landeten Lowell, Hayes und Swigert sicher im Pazifik.', beats=beats, lang='de')
    assert r['accuracy'] == 1.0 and not align.blocking(r)
    assert {f['term'] for f in r['flags'] if f['kind'] == 'needs_listening'} == {'Lovell', 'Haise', 'Swigert'}


# ---------------------------------------------------------------- stages
def test_render_refuses_estimated_timings_and_stale_alignment(tmp_path):
    from sections.engine.context import Hold
    from sections.setup import profile
    from studio import stages_v2
    folder = tmp_path / 'S1'
    profile.write_snapshot(folder, {'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'en')
    with pytest.raises(Hold):
        stages_v2.render(type('C', (), {'dir': folder})())
    src = (stages_v2.__file__.replace('stages_v2.py', 'pro/render_v2.py'))
    text = open(src, encoding='utf-8').read()
    assert "align.get('key') or {}).get('audio_sha256') != narration_sha" in text
    assert 'spoken_words(' not in text, 'no fallback to estimated word timings in the v2 render'


def test_compounds_heard_apart_are_one_word():
    beats = [{'id': 'b01', 'text': 'They used plastic bags, cardboard and tape on board the craft.'}]
    _, r = run('They used plastic bags card board and tape onboard the craft.', beats=beats)
    assert r['accuracy'] == 1.0, r['flags']


def test_extra_words_are_judged_by_confidence_and_content():
    beats = [{'id': 'b01', 'text': 'They used plastic bags and tape on board the craft.'}]
    segs = segments.plan(beats, 'en')
    heard = asr('They used plastic bags and card tape on board the craft.')
    heard[5]['probability'] = 0.9
    r = align.align(segs, heard, 'en', lexicon.load('en'), {s['id']: (0, 9) for s in segs}, ('en', .99))
    assert any(f['kind'] == 'inserted' and f['severity'] == 'high' for f in r['flags']), 'a clear extra word: re-take'
    heard[5]['probability'] = 0.05
    r = align.align(segs, heard, 'en', lexicon.load('en'), {s['id']: (0, 9) for s in segs}, ('en', .99))
    assert any(f['kind'] == 'inserted' and f['severity'] == 'medium' for f in r['flags']) and not align.blocking(r)


# ---------------------------------------------------------------- names ASR spells by ear, owner listening record
def test_kolner_phonetics_reference_values():
    assert align.koelner('Müller-Lüdenscheidt') == '65752682'          # published reference example
    assert align.koelner('Wikipedia') == '3412'
    assert align.koelner('Sweigert') == align.koelner('zweigart') and align.koelner('Mondfähre') != align.koelner('mondferde')


def test_a_name_heard_as_a_sound_alike_spelling_needs_a_listener_not_a_retake():
    beats = [{'id': 'b01', 'text': 'Am 17. April 1970 landeten Lovell, Haise und Swigert sicher. Die Mondfähre hielt.'}]
    _, r = run('Am 17. April 1970 landeten Lowell, hieß und Zweigart sicher. Die Mondferde hielt.', beats=beats, lang='de')
    kinds = {(f['kind'], f.get('term') or f.get('expected')) for f in r['flags']}
    assert ('name_spelling', 'Haise') in kinds and ('name_spelling', 'Swigert') in kinds
    assert [f['expected'] for f in align.blocking(r) if f['kind'] == 'substituted'] == ['mondfähre'], 'different sound: critical'


def test_only_an_owner_listening_record_for_the_same_take_clears_a_pronunciation_flag():
    beats = [{'id': 'b01', 'text': 'Die Mondfähre hielt die Crew am Leben, viele Stunden lang.'}]
    segs, r = run('Die Mondferde hielt die Crew am Leben, viele Stunden lang.', beats=beats, lang='de')
    audio = {'b01-01': 'aaa'}
    assert align.unresolved(r, {}, audio)['blocking']
    ok = {'checks': [{'segment': 'b01-01', 'term': 'mondfähre', 'verdict': 'ok', 'audio_sha256': 'aaa', 'by': 'owner'}]}
    assert not align.unresolved(r, ok, audio)['blocking']
    assert align.unresolved(r, ok, {'b01-01': 'new take'})['blocking'], 'a new take needs a new listening check'
    bad = {'checks': [dict(ok['checks'][0], verdict='wrong')]}
    assert any(f['kind'] == 'listener_rejected' for f in align.unresolved(r, bad, audio)['blocking'])


def test_asr_number_habits_are_not_speech_errors():
    """Pilots 26 Nov: '2 .4 meters', '1 .3mm' and '2006' vs 'two thousand and six' held three videos."""
    beats = [{'id': 'b01', 'text': 'By 2006, its mirror, 2.4 meters wide, had a lens 1.3 millimeters out of place.'}]
    _, r = run('By 2006, its mirror, 2 .4 meters wide, had a lens 1 .3mm out of place.', beats=beats)
    assert r['accuracy'] == 1.0 and not align.blocking(r), r['flags']
    assert not any(f['kind'] == 'repeated' for f in r['flags'])


def test_a_take_that_runs_on_is_blamed_on_itself_not_the_next_segment():
    # Pilot Apollo DE: d06-02 babbled on after its sentence; the flag went to d07-01, so the wrong take was redone
    beats = [{'id': 'b01', 'text': 'So the air flowed through a square filter.'},
             {'id': 'b02', 'text': 'Mission control read the steps over the radio.'}]
    segs = segments.plan(beats, 'en')
    heard = asr('So the air flowed through a square filter bei skado kalt steiker Mission control read the steps over the radio.')
    spans = {segs[0]['id']: (0.0, 4.2), segs[1]['id']: (4.2, 7.0)}
    r = align.align(segs, heard, 'en', lexicon.load('en'), spans, ('en', .99))
    extra = [f for f in r['flags'] if f['kind'] == 'inserted']
    assert extra and {f['segment'] for f in extra} == {segs[0]['id']}
    assert align.repair_targets(r) == [segs[0]['id']]


def test_a_short_sentence_that_runs_on_falls_outside_the_duration_window():
    # Apollo DE d06-02 (27 Nov): 3.5 s of speech + 3 s of babble = 6.36 s passed the old window
    lo, hi = segments.expected_seconds('So strömte die Kabinenluft durch einen eckigen Filter.', 'de')
    assert lo <= 3.6 <= hi and not 6.36 <= hi
    lo, hi = segments.expected_seconds('Ingenieure in Houston entwarfen einen Adapter aus dem, was an Bord war: '
                                       'Plastiktüten, Pappe, den Schlauch eines Raumanzugs und Klebeband.', 'de')
    assert lo <= 6.54 <= hi, 'a normal long take still fits'


# ---------------------------------------------------------------- 27 Nov: long German sentences, run-on tails, verdict
def test_a_long_german_sentence_is_split_at_its_strongest_middle_pause():
    beats = [{'id': 'd03', 'text': 'Jim Lovell, Jack Swigert und Fred Haise zogen in die Mondfähre Aquarius um, '
                                   'gebaut für zwei Männer und zwei Tage.'},
             {'id': 'd06', 'text': 'Ingenieure in Houston entwarfen einen Adapter aus dem, was an Bord war: '
                                   'Plastiktüten, Pappe, den Schlauch eines Raumanzugs und Klebeband.'}]
    segs = segments.plan(beats, 'de')
    assert [s['display'].split()[-1] for s in segs] == ['um,', 'Tage.', 'war:', 'Klebeband.']
    en = segments.plan([{'id': 'b01', 'text': beats[0]['text']}], 'en')
    assert len(en) == 1, 'English sentences of this length stay whole'


def test_a_take_that_runs_on_is_cut_after_its_last_word_but_never_for_the_next_segments_words():
    import numpy as np
    from studio.pro import narration_v2 as n
    man = {'segments': [{'id': 'd06-02', 'start': 10.0, 'end': 13.4, 'audio_sha256': 'T1', 'next': 'Die Flugleitung gab'},
                        {'id': 'd01-01', 'start': 0.0, 'end': 4.6, 'audio_sha256': 'T2', 'next': 'Im April platzte'}]}
    words = [{'segment': 'd06-02', 'text': 'Filter.', 'start': 12.0, 'end': 12.2, 'aligned': True},
             {'segment': 'd01-01', 'text': 'Form.', 'start': 3.9, 'end': 4.1, 'aligned': True}]
    asr = [{'text': ' Na,', 'start': 12.6, 'end': 12.8}, {'text': ' denn', 'start': 12.9, 'end': 13.1},
           {'text': ' Im', 'start': 4.2, 'end': 4.3}, {'text': ' April', 'start': 4.3, 'end': 4.5}]
    cuts = n.run_on_cuts({'words': words, 'asr_words': asr}, man)
    assert list(cuts) == ['d06-02'] and cuts['d06-02'] == {'take_sha256': 'T1', 'end': 2.35, 'heard_after': 'Na, denn'}
    y = n.cut_tail(np.ones(24000 * 3, np.float32), 24000, 2.35)
    assert len(y) == int(2.35 * 24000) and y[-1] == 0.0 and y[0] == 1.0


def test_voice_verdict_pass_repair_or_human_review(tmp_path):
    from sections.voice import verdict
    man = {'lang': 'en', 'voice': {'model': 'M'}, 'narration_sha256': 'N1',
           'segments': [{'id': 'b01-01', 'spoken': 'one two three four five six', 'seconds': 2.0, 'start': 0.0, 'end': 2.0,
                         'attempts': 1, 'audio_sha256': 'A1', 'flags': []}]}
    clean = {'accuracy': 0.99, 'flags': [], 'segments': [{'id': 'b01-01', 'coverage': 1.0, 'repair': False}], 'asr_words': []}
    v = verdict.decide(clean, man, {}, 3, verified={})
    assert v['decision'] == 'PASS' and v['basis'] == 'automated' and 'NOT listened' in v['why']
    cut = {**clean, 'flags': [{'kind': 'incomplete_ending', 'segment': 'b01-01', 'expected': 'six', 'severity': 'high'}]}
    assert verdict.decide(cut, man, {}, 3, verified={})['decision'] == 'REPAIR'
    man['segments'][0]['attempts'] = 3
    assert verdict.decide(cut, man, {}, 3, verified={})['decision'] == 'HUMAN_REVIEW', 'no automatic takes left'
    man['segments'][0]['attempts'] = 1
    name = {**clean, 'flags': [{'kind': 'needs_listening', 'segment': 'b01-01', 'term': 'Haise', 'severity': 'unverified'}],
            'asr_words': [{'text': ' Hayes', 'start': 0.5, 'end': 0.8, 'probability': 0.9}]}
    lex = {'entries': [{'display': 'Haise', 'spoken': 'Haze', 'asr_equivalents': ['Hayes']}]}
    v = verdict.decide(name, man, {}, 3, verified={}, lexicon=lex)
    assert v['decision'] == 'HUMAN_REVIEW' and 'not confirmed' in v['human'][0]['why'], 'a new name always needs a listener'
    known = {verdict.term_key('en', 'Haise', 'Haze', 'M'): {'by': 'owner'}}
    assert verdict.decide(name, man, {}, 3, verified=known, lexicon=lex)['decision'] == 'PASS'
    name['asr_words'][0]['text'] = ' Hughes'
    assert verdict.decide(name, man, {}, 3, verified=known, lexicon=lex)['decision'] == 'HUMAN_REVIEW', 'sounded different'
    low = {**clean, 'accuracy': 0.9}
    assert 'below' in verdict.decide(low, man, {}, 3, verified={})['evidence']['below_threshold'][0]
    owner = {'checks': [{'segment': 'all', 'verdict': 'ok', 'audio_sha256': 'N1', 'at': 'x'}]}
    v = verdict.decide(name, man, {'checks': owner['checks'] + [{'segment': 'b01-01', 'term': 'Haise', 'verdict': 'ok',
                                                                  'audio_sha256': 'A1'}]}, 3, verified={}, lexicon=lex)
    assert v['decision'] == 'PASS' and v['basis'] == 'owner'


def test_an_owner_confirmation_is_recorded_per_voice_and_spoken_form(tmp_path):
    from sections.voice import verdict
    path = tmp_path / 'verified.json'
    verdict.record_verified('de', 'Haise', 'Hees', 'M', 'A1', 't', path=path)
    got = verdict.load_verified(path)
    assert verdict.term_key('de', 'Haise', 'Hees', 'M') in got and verdict.term_key('de', 'Haise', 'Hees', 'M2') not in got


def test_the_take_with_fewer_detected_defects_scores_better():
    from studio.pro import narration_v2 as n
    bad = {'flags': [{'segment': 'd09-01', 'severity': 'high', 'kind': 'incomplete_ending'}],
           'segments': [{'id': 'd09-01', 'coverage': 0.62}]}
    good = {'flags': [], 'segments': [{'id': 'd09-01', 'coverage': 1.0}]}
    assert n.take_score(good, 'd09-01') < n.take_score(bad, 'd09-01')
