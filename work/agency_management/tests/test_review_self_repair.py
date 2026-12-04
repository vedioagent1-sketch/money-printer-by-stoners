"""A full-video review hold repairs itself: the named pictures are redrawn and the video is made again."""
import json

from studio import stages_comic as C, workers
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
