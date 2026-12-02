"""Phases 8.3 / 8.4 (T01-T05, E01, E03, E04): frame-accurate timeline, motivated crops that keep the protected
subject, first meaningful change, long holds, captions by speech groups with measured width, documentary grade."""
import pytest

from sections.edit import captions_v2, timeline_v2
from sections.setup import profile

PROF = profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'en')['payload']
BEATS = [{'id': 'b01', 'text': 'On Apollo 13 the air became the danger.'},
         {'id': 'b02', 'text': 'The spare filters were square, and the sockets were round.'},
         {'id': 'b03', 'text': 'They came home on 17 April 1970.'}]


def words_for(beats, gap=0.25, per=0.32):
    out, t = [], 0.0
    for b in beats:
        for w in b['text'].split():                       # aligned words keep their punctuation
            out.append({'text': w, 'start': round(t, 3), 'end': round(t + per, 3)})
            t += per
        t += gap
    return out


def shot(sid, beat, **kw):
    return {'shot_id': sid, 'beat_id': beat, 'seconds': [2, 3], 'motion': 'evidence_hold', **kw}


def plan_and_decisions(first_beat_shots=2, roi=(0.4, 0.2, 0.6, 0.8), crop='cover'):
    shots = [shot(f'b01-s0{k + 1}', 'b01') for k in range(first_beat_shots)] + [
        shot('b02-s01', 'b02', motion='comparison'), shot('b03-s01', 'b03', motion='payoff')]
    sel = {'path': 'a.jpg', 'sha256': 'x', 'role': 'authentic', 'crop': {'mode': crop, 'roi': roi}, 'attribution': 'Credit: NASA'}
    rows = [{'shot_id': s['shot_id'], 'selected': None if s['beat_id'] == 'b02' else sel,
             'fallback': {'kind': 'graphic', 'graphic': {'type': 'comparison', 'left': {'label': 'a'}, 'right': {'label': 'b'}, 'source': 'c1'}}
             if s['beat_id'] == 'b02' else None} for s in shots]
    return {'shots': shots}, {'shots': rows}


def build(**kw):
    plan, dec = plan_and_decisions(**kw)
    words = words_for(BEATS)
    return timeline_v2.build(plan, dec, BEATS, words, words[-1]['end'] + 0.2, PROF, {'a.jpg': (3000, 1500)})


# ---------------------------------------------------------------- T04 frames
def test_timeline_is_contiguous_integer_frames_to_the_end():
    tl = build()
    assert timeline_v2.problems(tl) == []
    assert tl['shots'][0]['start_frame'] == 0 and tl['shots'][-1]['end_frame'] == tl['duration_frames']
    assert all(b['start_frame'] == a['end_frame'] for a, b in zip(tl['shots'], tl['shots'][1:]))
    assert tl['duration_frames'] == round((tl['narration_seconds'] + timeline_v2.TAIL_SECONDS) * 30)
    bad = dict(tl, shots=[dict(tl['shots'][0], end_frame=5)] + tl['shots'][1:])
    assert timeline_v2.problems(bad)


def test_cuts_snap_to_pauses_between_words():
    words = [{'text': 'a', 'start': 0.0, 'end': 0.4}, {'text': 'b', 'start': 1.0, 'end': 1.4}, {'text': 'c', 'start': 1.5, 'end': 3.0}]
    assert timeline_v2.snap(0.9, words, 0.0, 4.0) == pytest.approx(0.7)
    assert timeline_v2.snap(2.4, words, 0.0, 4.0) == 2.4, 'no pause nearby: cut stays'


# ---------------------------------------------------------------- T01 first change
def test_first_change_by_cut_or_an_evidence_label_on_a_single_source_opening():
    two = build(first_beat_shots=2)
    assert two['metrics']['first_cut_seconds'] <= 2.5 and not [e for e in two['exceptions'] if e['kind'] == 'first_change_by_label']
    one = build(first_beat_shots=1)
    assert one['metrics']['first_cut_seconds'] > 2.5
    assert one['events'] and one['events'][0]['kind'] == 'evidence_label' and one['events'][0]['frame'] <= 2.5 * 30
    assert one['metrics']['first_change_seconds'] <= 2.5
    assert any(e['kind'] == 'first_change_by_label' for e in one['exceptions'])


# ---------------------------------------------------------------- T03 framing
def test_protected_subject_stays_in_every_crop_and_wide_subjects_use_contain():
    cam = timeline_v2.camera(3000, 1500, 1080, 1920, 'cover', (0.45, 0.35, 0.55, 0.65), 'reveal_detail')
    roi = cam['roi']
    assert cam['mode'] == 'cover' and timeline_v2.contains(cam['start'], roi) and timeline_v2.contains(cam['end'], roi)
    assert (cam['end'][2] - cam['end'][0]) < (cam['start'][2] - cam['start'][0]), 'a reveal moves in'
    wide = timeline_v2.camera(3000, 1500, 1080, 1920, 'cover', (0.1, 0.2, 0.9, 0.8), 'evidence_hold')
    assert wide['mode'] == 'contain', 'a subject wider than a 9:16 crop is shown whole'
    edge = timeline_v2.camera(3000, 1500, 1080, 1920, 'cover', (0.0, 0.3, 0.12, 0.7), 'establish')
    assert timeline_v2.contains(edge['start'], edge['roi']) and timeline_v2.contains(edge['end'], edge['roi'])
    assert timeline_v2.camera(1000, 1000, 1080, 1920, 'contain', None, 'evidence_hold')['zoom'][1] <= 1 / 0.96 + 1e-9


def test_reveal_never_upscales_more_than_twice():
    cam = timeline_v2.camera(4000, 2000, 1080, 1920, 'cover', (0.49, 0.47, 0.51, 0.53), 'reveal_detail')
    w = cam['end'][2] - cam['end'][0]
    assert 1080 / w <= timeline_v2.MAX_UPSCALE + 1e-6, 'the reveal stops before upscaling past 2x'
    tall = timeline_v2.camera(3000, 1500, 1080, 1920, 'cover', (0.42, 0.1, 0.58, 0.9), 'reveal_detail')
    assert tall['start'] == tall['end'], 'a subject as tall as the frame cannot be revealed further: no fake zoom'


# ---------------------------------------------------------------- T05 long holds
def test_long_holds_become_a_motivated_reveal_or_are_flagged():
    beats = [{'id': 'b01', 'text': ' '.join(['word'] * 30) + '.'}]
    plan = {'shots': [shot('b01-s01', 'b01')]}
    dec = {'shots': [{'shot_id': 'b01-s01', 'selected': {'path': 'a.jpg', 'role': 'authentic', 'crop': {'mode': 'cover', 'roi': (0.45, 0.3, 0.55, 0.7)}}}]}
    words = words_for(beats)
    tl = timeline_v2.build(plan, dec, beats, words, words[-1]['end'], PROF, {'a.jpg': (3000, 1500)})
    assert tl['shots'][0]['move'] == 'reveal_detail' and any(e['kind'] == 'long_hold_to_reveal' for e in tl['exceptions'])
    dec['shots'][0]['selected']['crop']['roi'] = None
    tl2 = timeline_v2.build(plan, dec, beats, words, words[-1]['end'], PROF, {'a.jpg': (3000, 1500)})
    assert any(e['kind'] == 'static_hold' and e['needs_review'] for e in tl2['exceptions'])


def test_beat_without_realised_shot_is_an_error():
    plan, dec = plan_and_decisions()
    dec['shots'][2]['fallback'] = {'kind': 'unfilled'}
    with pytest.raises(ValueError, match='no realised shot'):
        timeline_v2.build(plan, dec, BEATS, words_for(BEATS), 20, PROF, {'a.jpg': (3000, 1500)})


# ---------------------------------------------------------------- E03 / E04 captions
def measure(text):
    return len(text) * 40.0                      # 40 px per character: deterministic stand-in for the real font


def test_captions_follow_speech_groups_and_fit_two_lines():
    words = words_for([{'text': 'Engineers in Houston designed an adapter, using plastic bags, cardboard and tape.'}])
    cues = captions_v2.cues(words, measure, 800)
    assert all(2 <= len(c['text'].split()) <= 5 or c is cues[-1] for c in cues)
    assert all(len(c['lines']) <= 2 and all(measure(line) <= 800 for line in c['lines']) for c in cues)
    assert not any(c['text'].split()[-1].lower() in captions_v2.WEAK for c in cues), 'no cue ends on "an" / "the"'
    assert any(c['text'].endswith('bags,') for c in cues), 'a comma closes a group'
    assert all(b['start'] == a['end'] for a, b in zip(cues, cues[1:]))
    assert ' '.join(c['text'] for c in cues) == 'Engineers in Houston designed an adapter, using plastic bags, cardboard and tape.'


def test_german_compound_wraps_or_stands_alone_and_dates_stay_whole():
    words = words_for([{'text': 'Die Kohlendioxidfilterpatronen passten nicht. Am 17. April 1970 landeten sie.'}])
    cues = captions_v2.cues(words, measure, 1300)
    assert any('Kohlendioxidfilterpatronen' in c['text'] for c in cues)
    assert any('17.' in c['text'] and 'April' in c['text'] for c in cues) or any(c['text'].startswith('April') for c in cues)
    srt = captions_v2.srt(cues)
    assert srt.count('-->') == len(cues) and 'Kohlendioxidfilterpatronen' in srt


def test_fast_cues_are_flagged_not_changed():
    words = [{'text': w, 'start': i * 0.05, 'end': i * 0.05 + 0.04} for i, w in enumerate('Extraordinarily complicated aerospace engineering'.split())]
    cues = captions_v2.cues(words, measure, 2000)
    assert any(c['flag'] == 'fast' for c in cues) and ' '.join(c['text'] for c in cues) == 'Extraordinarily complicated aerospace engineering'


def test_layout_refuses_what_two_lines_cannot_hold():
    assert captions_v2.layout('a ' * 30, measure, 200) is None
    assert captions_v2.layout('short', measure, 400) == ['short']


# ---------------------------------------------------------------- E01 grade
def test_black_and_white_stays_black_and_white_and_dark_photos_keep_their_shadows():
    np = pytest.importorskip('numpy')
    Image = pytest.importorskip('PIL.Image')
    from studio.pro import render_v2
    gray = Image.fromarray((np.linspace(40, 120, 300 * 200).reshape(200, 300)).astype(np.uint8)).convert('RGB')
    out = np.asarray(render_v2.grade_still(gray)).astype(int)
    assert (abs(out[..., 0] - out[..., 1]) < 2).all(), 'no tint added to a black-and-white photo'
    assert out.min() < 20 and out.max() > 235, 'narrow tonal range gets a conservative levels stretch'
    rich = Image.fromarray(np.random.default_rng(1).integers(0, 255, (200, 300, 3)).astype(np.uint8))
    assert np.array_equal(np.asarray(render_v2.grade_still(rich)), np.asarray(rich)), 'a full-range colour photo is untouched'


def test_length_breaks_go_to_phrase_starts_and_measured_pauses_in_both_languages():
    def ws(text, pause_after=()):
        out, t = [], 0.0
        for i, w in enumerate(text.split()):
            out.append({'text': w, 'start': t, 'end': t + .25})
            t += .3 + (.3 if i in pause_after else 0)
        return out
    en = [c['text'] for c in captions_v2.cues(ws('Two days into the flight, an oxygen tank exploded, and the crew moved '
                                                  'into the lunar module, built to support two men for about two days.'), measure, 800)]
    assert 'into the lunar module,' in en and not any(c.split()[-1] in captions_v2.WEAK for c in en)
    de = [c['text'] for c in captions_v2.cues(ws('Ingenieure in Houston entwarfen einen Adapter aus Plastiktüten, Pappe und '
                                                  'Klebeband, damit die eckigen Filter passten.'), measure, 800, lang='de')]
    assert de[-1] == 'damit die eckigen Filter passten.', de
    paused = [c['text'] for c in captions_v2.cues(ws('one two three four five six seven', pause_after=(2,)), measure, 2000)]
    assert paused[0] == 'one two three', 'a measured pause in the speech is the break'


def test_two_line_layout_does_not_end_a_line_on_an_article():
    assert captions_v2.layout('cardboard, a spacesuit hose', measure, 700) == ['cardboard,', 'a spacesuit hose']


def test_a_long_wide_opening_starts_on_a_full_frame_detail_then_shows_the_whole_photo():
    plan, dec = plan_and_decisions(first_beat_shots=1, roi=(0.1, 0.2, 0.9, 0.8))       # wide subject: contain
    beats = [dict(BEATS[0], text='On Apollo 13 the air itself slowly became the danger for all three men aboard.')] + BEATS[1:]
    words = words_for(beats)
    tl = timeline_v2.build(plan, dec, beats, words, words[-1]['end'] + 0.2, PROF, {'a.jpg': (3000, 1500)})
    d, whole = tl['shots'][0], tl['shots'][1]
    assert d['shot_id'] == 'b01-s01~detail' and d['camera']['mode'] == 'cover' and whole['camera']['mode'] == 'contain'
    assert tl['metrics']['first_cut_seconds'] <= PROF['first_change_seconds'] and not tl['events']
    assert any(e['kind'] == 'detail_open' and e['reason'] for e in tl['exceptions']) and timeline_v2.problems(tl) == []
    assert 'graphic_share' in tl['metrics']


def test_a_hesitation_after_an_auxiliary_is_not_a_caption_break():
    words = [{'text': w, 'start': i * .3, 'end': i * .3 + .25} for i, w in enumerate('The spare filters were square, and did not fit the round sockets.'.split())]
    did = [i for i, w in enumerate(words) if w['text'] == 'did'][0]
    for w in words[did + 1:]:                                    # the voice paused 0.5 s after "did"
        w['start'] += .5
        w['end'] += .5
    cues = [c['text'] for c in captions_v2.cues(words, measure, 900)]
    assert not any(c.endswith(' did') or c == 'and did' for c in cues), cues
    long_ = [{'text': w, 'start': i * .3, 'end': i * .3 + .25} for i, w in enumerate(
        "carbon dioxide rose faster than Aquarius's round filters could absorb it.".split())]
    assert not any(c['text'].split()[-1] == 'could' for c in captions_v2.cues(long_, measure, 2000))


def test_small_sources_are_shown_whole_instead_of_stretched_soft():
    cam = timeline_v2.camera(1024, 673, 1080, 1920, 'cover', None, 'payoff')
    assert cam['mode'] == 'contain', '673 px tall -> 2.85x to fill the frame: shown whole'
    assert timeline_v2.camera(3000, 2000, 1080, 1920, 'cover', None, 'payoff')['mode'] == 'cover'


def test_a_push_in_never_ends_softer_than_the_limit():
    cam = timeline_v2.camera(1023, 796, 1080, 1920, 'cover', None, 'establish')
    w = min(cam['start'][2] - cam['start'][0], cam['end'][2] - cam['end'][0])
    assert 1080 / w <= timeline_v2.SOFT_LIMIT + 1e-6


def test_focus_graphic_shows_the_flaw_when_the_narration_names_the_edge():
    # Hubble pilot (27 Nov) D2: the flawed panel finished drawing ~7 s into a 10 s shot, after the sentence was over
    from studio.pro import graphics_v2, render_v2
    g = {'type': 'focus', 'top': 'Planned: one focus', 'bottom': 'Hubble 1990: edge light misses', 'title': 'Light did not meet'}
    shot = {'beat_id': 'b04', 'start_frame': 600, 'end_frame': 900}
    words = [{'beat_id': 'b04', 'text': w, 'start': 20.0 + .3 * i} for i, w in enumerate('Light from the edge focused'.split())]
    times = render_v2.reveal_times(g, shot, words, 30)
    assert times[0] == 0.0 and abs(times[1] - .1) < .02, times           # 'edge' at 20.9 s -> 0.9 s into a 10 s shot
    g.update(_reveal=times, _fps=30)
    frames = list(graphics_v2.frames(g, 300, 270, 480))
    assert len(frames) == 300
    early, done = frames[int(.1 * 300) - 3], frames[int(.1 * 300) + 2 * 30]  # before the reveal / 2 s after it
    bottom = lambda im: im.crop((0, int(480 * .37), 270, int(480 * .52)))
    assert sum(bottom(done).convert('L').getdata()) > sum(bottom(early).convert('L').getdata()) * 1.3


def test_steps_appear_in_order_even_when_a_later_step_was_said_first():
    from studio.pro import render_v2
    g = {'type': 'steps', 'steps': ['Test device: lens off', 'Mirror polished to match', 'Edge ground too flat']}
    shot = {'beat_id': 'b04', 'start_frame': 300, 'end_frame': 600}
    said = [('edge', 9.0), ('test', 12.0), ('mirror', 12.5)]
    words = [{'beat_id': 'b04', 'text': w, 'start': t} for w, t in said]
    t = render_v2.reveal_times(g, shot, words, 30)
    assert t[0] < t[1] < t[2], t


def test_master_reaches_the_loudness_target_with_true_peak_headroom(tmp_path):
    # Hubble DE (27 Nov): -0.4 dBTP after AAC with the old chain; a speech-like signal with a high crest factor
    import re
    import shutil
    import subprocess
    from studio.pro import render_v2
    ff = shutil.which('ffmpeg')
    if not ff:
        pytest.skip('ffmpeg missing')
    src, out, enc = tmp_path / 'src.wav', tmp_path / 'out.wav', tmp_path / 'out.m4a'
    subprocess.run([ff, '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=220:d=8,volume=0.05', '-f', 'lavfi', '-i',
                    'anoisesrc=d=8:a=0.02,lowpass=3000', '-filter_complex', '[0][1]amix=2,apulsator=hz=3',
                    '-ar', '48000', '-y', str(src)], check=True)
    render_v2.master(ff, src, out)
    subprocess.run([ff, '-v', 'error', '-i', str(out), '-c:a', 'aac', '-b:a', '192k', '-y', str(enc)], check=True)
    m = subprocess.run([ff, '-nostats', '-i', str(enc), '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                       capture_output=True, text=True).stderr
    lufs = float(re.findall(r'^\s+I:\s+([\-\d.]+) LUFS', m, re.M)[-1])
    peak = float(re.findall(r'Peak:\s+([\-\d.]+) dBFS', m)[-1])
    assert abs(lufs + 14) <= 1.0 and peak <= -1.0, (lufs, peak)


def test_a_german_date_is_never_split_at_the_ordinal_dot():
    # Hubble DE (27 Nov) D1: "GESTARTET WAR ES AM 24." | "APRIL."
    words = words_for([{'text': 'Gestartet war es am 24. April. Sein Hauptspiegel war breit.'}])
    cues = captions_v2.cues(words, measure, 1300)
    assert any('24. April.' in c['text'] for c in cues), [c['text'] for c in cues]
    assert captions_v2.ends_sentence('April.') and not captions_v2.ends_sentence('24.')


def test_a_very_wide_picture_is_panned_at_full_height_when_sharp_and_slow_enough():
    # Containers pilot (27 Nov): a 5184x1128 ship profile would be a thin strip in a matte
    cam = timeline_v2.camera(5184, 1128, 1080, 1920, 'contain', None, 'evidence_hold', seconds=7.0)
    assert cam['pan'] and cam['start'][0] == 0 and abs(cam['end'][2] - 5184) < 1e-6 and cam['start'][3] == 1128
    assert not timeline_v2.camera(5184, 1128, 1080, 1920, 'contain', None, 'evidence_hold', seconds=3.0).get('pan'), 'too fast'
    assert not timeline_v2.camera(1881, 627, 1080, 1920, 'contain', None, 'evidence_hold', seconds=9).get('pan'), 'too soft'
    assert not timeline_v2.camera(3000, 2000, 1080, 1920, 'contain', None, 'evidence_hold', seconds=9).get('pan'), 'normal photo'


def test_a_generic_landscape_picture_may_pan_but_evidence_stays_whole():
    generic = timeline_v2.camera(2560, 1707, 1080, 1920, 'contain', None, 'establish', seconds=3.0, depiction='illustrative')
    evidence = timeline_v2.camera(2560, 1707, 1080, 1920, 'contain', None, 'establish', seconds=3.0, depiction='this_event')
    assert generic.get('pan') and not evidence.get('pan')
    assert not timeline_v2.camera(900, 600, 1080, 1920, 'contain', None, 'establish', seconds=3.0,
                                  depiction='illustrative').get('pan'), 'a small picture would be soft at full height'
