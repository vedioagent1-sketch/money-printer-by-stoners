"""A full-video review hold repairs itself: the named pictures are redrawn and the video is made again."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from sections.pictures import provenance
from sections.review import creative_v2
from studio import stages_comic as C, workers
from studio.pro import ai as C_ai
from studio.state import create, read_json, write_json


def _stages():
    return [{'id': i} for i in ('art', 'animate', 'voice', 'render', 'review', 'shorts')]


def test_rewind_runs_again_from_art_but_keeps_the_narration(studio, tmp_path):
    _, runner = studio()
    video = create(tmp_path / 'v', 'youtube', _stages())
    video.update(lambda st: [st['stages'][i].update(status='done') for i in ('art', 'animate', 'voice', 'render')])
    video.set_stage('review', status='running')
    res = workers.classify(C.Rewind('art', 'review repair 1/2: redrawing A9', keep=('voice',)))
    assert res['rewind'] == 'art' and res['keep'] == ['voice']
    runner._handle(video, {'id': 'review'}, res)
    st = video.load()['stages']
    assert {i: st[i]['status'] for i in st} == {'art': 'pending', 'animate': 'pending', 'voice': 'done',
                                               'render': 'pending', 'review': 'pending', 'shorts': 'pending'}
    log = [json.loads(x) for x in (video.dir / 'interventions.jsonl').read_text().splitlines()]
    assert log[-1]['kind'] == 'self_repair' and log[-1]['by'] == 'factory (self-repair)'


def test_review_repair_sets_aside_named_pictures_twice_at_most(tmp_path, monkeypatch):
    class Ctx:
        dir = tmp_path
    inbox = tmp_path / 'art' / 'inbox'
    inbox.mkdir(parents=True)
    for k in ('A1', 'A2', 'A3'):
        (inbox / f'{k}.png').write_bytes(b'png')
    write_json(tmp_path / 'art_plan.json', {'scenes': {k: {'prompt': k} for k in ('A1', 'A2', 'A3')}})
    write_json(tmp_path / 'storyboard.json', {'shots': [{'src': str(inbox / f'{k}.png'), 'start': i * 5., 'end': i * 5. + 5}
                                                        for i, k in enumerate(('A1', 'A2', 'A3'))]})
    write_json(tmp_path / C.comic_pilot.REPORT, {'timeline': [['A1', 0, 5]]})       # the opening repairs itself
    rv = {'defects': [{'severity': 'high', 'root_cause': 'asset', 'start': 6, 'note': 'wrong comic number'},
                      {'severity': 'medium', 'root_cause': 'graphic', 'start': 2, 'note': 'opening is not ours'},
                      {'severity': 'high', 'root_cause': 'motion', 'start': 11, 'note': 'frozen'},
                      {'severity': 'low', 'root_cause': 'asset', 'start': 12, 'note': 'minor'}]}
    to, why = C._repair_review(Ctx, rv)
    assert to == 'art' and 'A2' in why
    assert not (inbox / 'A2.png').exists() and (inbox / 'A1.png').exists() and (inbox / 'A3.png').exists()
    assert read_json(tmp_path / 'art' / 'redraw.json')['notes'] == {'A2': 'wrong comic number'}
    (inbox / 'A2.png').write_bytes(b'png')
    assert C._repair_review(Ctx, rv)[0] == 'art'
    (inbox / 'A2.png').write_bytes(b'png')
    assert C._repair_review(Ctx, rv) is None                                       # the owner decides now


def test_full_review_routes_invented_book_credits_to_the_sampled_art(tmp_path, monkeypatch):
    C._lib()
    import judge

    video = tmp_path / 'video.mp4'
    video.write_bytes(b'export')
    inbox = tmp_path / 'art' / 'inbox'
    inbox.mkdir(parents=True)
    for key in ('A1', 'A2'):
        (inbox / f'{key}.png').write_bytes(b'picture')
    write_json(tmp_path / 'script.json', {'title': 'Doom', 'chapters': [
        {'title': 'Books of Doom', 'text': 'Earlier narration. ' * 20 + 'Written by Ed Brubaker.'}]})
    (tmp_path / 'subtitles.srt').write_text(
        '1\n00:01:17,000 --> 00:01:20,000\nWritten by Ed Brubaker.\n')
    write_json(tmp_path / 'qc.json', {'pass': True})
    write_json(tmp_path / 'art_plan.json', {'scenes': {'A1': {}, 'A2': {}}})
    write_json(tmp_path / 'storyboard.json', {'shots': [
        {'src': str(inbox / 'A1.png'), 'start': 0, 'end': 77},
        {'src': str(inbox / 'A2.png'), 'start': 77, 'end': 96}]})
    monkeypatch.setattr(C, 'measure', lambda _: {'duration': 96})
    monkeypatch.setattr(judge, 'measure', lambda _: {})
    monkeypatch.setattr(provenance, 'problems', lambda _: [])

    def extract(args, **kwargs):
        frame = Path(args[-1])
        if frame.name != 'f000.jpg':               # a frame that could not be taken is left out
            frame.write_text(args[args.index('-ss') + 1])

    monkeypatch.setattr(C.subprocess, 'run', extract)
    note = 'Invented byline on the book. Show the same book with a text-free cover.'

    def assess(prompt, validate, **kwargs):
        assert kwargs['model'] == C_ai.OPUS        # the final review is not the model that drew up and checked
        frame = tmp_path / 'reports' / 'review-frames' / 'f001.jpg'   # one frame per picture: A2 mid-shot
        timestamp = frame.read_text()
        assert f'{frame} at {timestamp}s' in prompt
        assert '00:01:17,000 --> 00:01:20,000\nWritten by Ed Brubaker.' in prompt
        assert timestamp == '86.50' and 'f000.jpg' not in prompt
        assert 'an asset defect' in prompt and 'text-free' in prompt
        assert 'timestamp verbatim as the numeric start' in prompt
        result = {'ratings': {k: {'rating': 4} for k in creative_v2.DIMENSIONS},
                  'defects': [{'id': 'd1', 'severity': 'high', 'root_cause': 'asset',
                               'start': float(timestamp), 'note': note}]}
        assert validate(result) == []
        return result

    monkeypatch.setattr(C, '_ask', assess)
    with pytest.raises(C.Rewind, match='redrawing A2'):
        C.review(SimpleNamespace(dir=tmp_path, stage={'id': 'review'}))
    assert (inbox / 'A1.png').is_file()
    assert not (inbox / 'A2.png').exists()
    assert read_json(tmp_path / 'art' / 'redraw.json')['notes'] == {'A2': note}


def test_review_repair_targets_picture_on_concatenated_video_timeline(tmp_path):
    inbox = tmp_path / 'art/inbox'
    inbox.mkdir(parents=True)
    for key in ('A1', 'A2', 'A3'):
        (inbox / f'{key}.png').write_bytes(b'picture')
    write_json(tmp_path / 'art_plan.json', {'scenes': {key: {} for key in ('A1', 'A2', 'A3')}})
    # A short beat was skipped, so concatenation brings A3 forward to 4.0s.
    write_json(tmp_path / 'storyboard.json', {'shots': [
        {'src': str(inbox / 'A1.png'), 'start': 0, 'end': 2},
        {'src': str(inbox / 'A2.png'), 'start': 2.4, 'end': 4.4},
        {'src': str(inbox / 'A3.png'), 'start': 4.4, 'end': 6.4},
    ]})
    defects = [{'severity': 'high', 'root_cause': 'asset', 'start': 4.2,
                'note': 'Invented title on the reprint cover.'}]

    assert C._repair_review(SimpleNamespace(dir=tmp_path), {'defects': defects})[0] == 'art'
    assert (inbox / 'A2.png').is_file()
    assert not (inbox / 'A3.png').exists()
