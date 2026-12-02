"""Owner, 22 Nov: pictures must show their sentence, shots stay calm, and a video full of mismatches is held."""
import json

import pytest

from studio import runner as runner_mod, stages, workers
from studio.pro import board, matchcheck


def make_vis(tmp_path, n=3):
    files = []
    for i in range(n * 2):
        f = tmp_path / f'p{i}.jpg'
        f.write_bytes(b'x')
        files.append(str(f))
    beats = [{'i': i + 1, 'text': f'Sentence {i + 1} about thing {i + 1}.', 'still': files[2 * i], 'still2': None,
              'clip': None, 'stills': [{'file': files[2 * i], 'ok': True}, {'file': files[2 * i + 1], 'ok': True}]}
             for i in range(n)]
    (tmp_path / 'visuals.json').write_text(json.dumps({'beats': beats}))
    return files


def test_rejected_picture_is_replaced_by_a_checked_reserve(tmp_path):
    files = make_vis(tmp_path)
    calls = []

    def fake(entries, sentences, folder, tag):
        calls.append([e[0] for e in entries])
        return ({'2A'}, {'2A': 'a rhinoceros'}) if tag == 'r1' else (set(), {})
    r = matchcheck.verify(tmp_path, 'ffmpeg', fake)
    vis = json.loads((tmp_path / 'visuals.json').read_text())
    assert calls == [['1A', '2A', '3A'], ['2D']]                           # every picture checked, then the reserve
    assert vis['beats'][1]['still'] == files[3] and r == {**r, 'rejected': 1, 'cards': 0}


def test_sentence_without_any_real_match_becomes_a_text_card(tmp_path):
    make_vis(tmp_path)
    r = matchcheck.verify(tmp_path, 'ffmpeg', lambda e, s, f, t: ({x[0] for x in e if x[0].startswith('2')}, {}))
    vis = json.loads((tmp_path / 'visuals.json').read_text())
    assert vis['beats'][1]['nomatch'] is True and r['text_card_sentences'] == [2]
    assert not vis['beats'][1]['still']                                    # the rejected picture is never used


class CV:
    @staticmethod
    def duration(_):
        return 9.0

    @staticmethod
    def with_script_spelling(words, script):
        return words

    @staticmethod
    def spoken_words(*_):
        return [{'text': w, 'start': i * .5} for i, w in enumerate(' '.join(f'Sentence {k} about thing {k}.' for k in (1, 2, 3)).split())]


def test_board_uses_cards_for_unmatched_sentences_and_keeps_shots_calm(tmp_path, monkeypatch):
    files = make_vis(tmp_path)
    monkeypatch.setattr(board.faces, 'face_quality', lambda *a, **k: {'soft': False})
    monkeypatch.setattr(board.variety, 'assign', lambda jid: {'pacing': 'steady', 'opening': 'face'})
    monkeypatch.setattr(board.variety, 'PACES', {'steady': 9.0})
    vis = json.loads((tmp_path / 'visuals.json').read_text())
    vis['beats'][1]['still'] = None
    vis['beats'][1]['still2'] = None
    vis['beats'][1]['nomatch'] = False
    plan = {'hook_text': 'Hook', 'beats': [{'text': b['text'], 'title_words': f'Thing {k + 1}'} for k, b in enumerate(vis['beats'])]}
    plan['beats'][1]['title_words'] = ['Thing', '2']
    # a *slam* word in the script: the card branch once overwrote the word timings the slams are found in (22 Nov crash)
    job = {'id': 'S20991231_1', 'format': 'short', 'script': 'Sentence one here. Sentence two here. Sentence *three* here.'}
    sb = board.build(job, plan, vis, 'n.wav', CV, type('MV', (), {'pick_look': staticmethod(lambda j: 'noir')}), None, 'dark')
    modes = [b['mode'] for b in sb['beats']]
    assert 'card' in modes and next(b for b in sb['beats'] if b['mode'] == 'card')['text'] == 'Thing 2'
    stills = [b for b in sb['beats'] if b['mode'] == 'still']
    assert stills[0]['parallax'] and not stills[0].get('calm')            # only the opening moves (and in 3D)
    assert all(b['calm'] and not b['parallax'] for b in stills[1:])


def test_trailer_shots_go_to_their_best_matching_sentence(tmp_path, monkeypatch):
    from studio.pro import trailers
    from PIL import Image
    monkeypatch.setattr(trailers, 'fetch', lambda subject, ff, log=print: tmp_path / 't.mp4')
    monkeypatch.setattr(trailers, 'shots', lambda p, ff: [(6, 8), (9, 12)])
    monkeypatch.setattr(trailers, 'frame', lambda p, t, ff: Image.new('RGB', (8, 8), (200, 200, 200)))
    # shot 0 matches sentence 2 only, shot 1 matches sentence 1 only
    table = {('A',): [{'pos': .1, 'neg': .2, 'ok': False}, {'pos': .3, 'neg': .1, 'ok': True}],
             ('B',): [{'pos': .3, 'neg': .1, 'ok': True}, {'pos': .1, 'neg': .2, 'ok': False}]}
    monkeypatch.setattr(trailers.match, 'score', lambda ims, pos, neg: table[(pos[0],)])

    def fake_cut(path, a, b, out, ff):
        out.write_bytes(b'v' * 30_000)
        return out
    monkeypatch.setattr(trailers, 'cut', fake_cut)
    plan = {'beats': [{'text': 'A', 'must_show': 'A'}, {'text': 'B', 'must_show': 'B'}]}
    beats = [{'clip': None}, {'clip': None}]
    n = trailers.assign({'format': 'short', 'subject': 'Film 2018'}, plan, beats, tmp_path / 'tr', 'ffmpeg')
    assert n == 2 and beats[0]['trailer'] and '_09' not in beats[0]['clip']
    assert beats[0]['clip'].endswith('_90.mp4') and beats[1]['clip'].endswith('_60.mp4')   # each sentence its own shot


def test_no_trailer_work_for_long_videos_or_comparisons(tmp_path):
    from studio.pro import trailers
    assert trailers.assign({'format': 'long', 'subject': 'X'}, {'beats': []}, [], tmp_path, 'ff') == 0
    assert trailers.assign({'format': 'short', 'subject': 'X', 'compare': {}}, {'beats': []}, [], tmp_path, 'ff') == 0


def test_site_url_is_found_in_the_order_text():
    from studio.pro import sitecapture
    assert sitecapture.url_in('Special about https://silversafe.ai/pricing. Make it calm') == 'https://silversafe.ai/pricing'
    assert sitecapture.url_in('no link here') is None


def test_site_sections_go_to_the_sentences_that_talk_about_them():
    from studio.pro import sitecapture
    sections = [{'file': 'home.jpg', 'url': 'https://x.ai/', 'text': 'Protect parents from phone scams today'},
                {'file': 'price.jpg', 'url': 'https://x.ai/pricing', 'text': 'Family plan monthly price cancel anytime'},
                {'file': 'faq.jpg', 'url': 'https://x.ai/faq', 'text': 'Questions answered'}]
    plan = {'beats': [{'text': 'The family plan has a monthly price.'},
                      {'text': 'The FBI counted billions in losses.'},
                      {'text': 'It protects parents from phone scams.'}]}
    beats = [{'still': 'a.jpg'}, {'still': 'b.jpg'}, {'still': 'c.jpg'}]
    assert sitecapture.assign(plan, beats, sections) == 2
    assert beats[0]['still'] == 'price.jpg' and beats[0]['site']
    assert beats[1] == {'still': 'b.jpg'}                                 # nothing on the site about it: untouched
    assert beats[2]['still'] == 'home.jpg'


def test_a_quality_hold_fails_at_once_without_retries():
    res = workers.classify(stages.Hold('12 serious picture mismatches'))
    assert res['final'] is True and res['error'].startswith('HELD: 12 serious')


def test_stock_photo_faces_excluded_without_filtering_film_stills(tmp_path, monkeypatch):
    from studio.pro import visuals
    monkeypatch.setattr(visuals, 'stock_face', lambda path: path.name == 'face.jpg')
    records = [
        {'file': 'face.jpg', 'host': 'images.pexels.com'},
        {'file': 'prop.jpg', 'host': 'pixabay.com'},
        {'file': 'face.jpg', 'host': 'marvel.com'},
    ]
    assert visuals.clean_stills(records, tmp_path) == [str(tmp_path / 'prop.jpg'), str(tmp_path / 'face.jpg')]


def test_fallback_card_has_full_frame_texture():
    import cv2
    import numpy as np
    from studio import legacy

    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video
    import visual_qc

    samples = []
    for variant in range(3):
        frame = next(comic_video.card_frames(24, 540, 960, {'text': 'The first prop', 'card_variant': variant}))
        small = cv2.resize(np.asarray(frame), (270, 480))
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
        assert visual_qc.dead_share(gray) < .12
        samples.append(gray.astype(np.float32))
    assert all(np.abs(samples[i] - samples[(i+1) % 3]).mean() > 6 for i in range(3))
