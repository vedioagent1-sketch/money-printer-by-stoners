"""The factory fixes its own code: a fix is tested on a copy and goes live only when no test breaks."""
import json

import pytest

from studio import selffix
from studio.state import create


@pytest.fixture
def world(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    (work / 'agency_management' / 'studio').mkdir(parents=True)
    (work / 'agency_management' / 'tests').mkdir()
    (work / 'comic' / 'lib').mkdir(parents=True)
    (work / 'music').mkdir()
    (work / 'agency_management' / 'studio' / 'stage_x.py').write_text('LIMIT = 6\n')
    (work / 'agency_management' / 'studio' / 'runner.py').write_text('CORE = 1\n')
    (work / 'comic' / 'lib' / 'ffrender.py').write_text('FPS = 30\n')
    monkeypatch.setattr(selffix, 'WORK', work)
    studio_dir = tmp_path / 'studio'
    video = create(tmp_path / 'v', 'youtube', [{'id': 'render', 'step': 'studio.stage_x:render'}])
    video.set_stage('render', status='waiting', error='HELD: a single picture holds 11.1 s (want <= 6)')
    return work, studio_dir, video


def _agent(edit):
    def ask(prompt, copy):
        assert 'test copy' in prompt and str(copy) in prompt
        return edit(copy)
    return ('fake', [], ask)


def _tests(*results):
    it = iter(results)
    return lambda agency: next(it)


def test_a_tested_fix_goes_live_and_the_stage_tries_again(world):
    work, studio_dir, video = world

    def edit(copy):
        (copy / 'agency_management' / 'studio' / 'stage_x.py').write_text('LIMIT = 5\n')
        (copy / 'agency_management' / 'tests' / 'test_x.py').write_text('def test_x(): pass\n')
        return 'done.\nFIXED: long pictures are cut into views.'
    rec = selffix.fix(video.dir, 'render', studio_dir, agent=_agent(edit),
                      tests=_tests({'passed': 5, 'failed': ['tests/a.py::env'], 'tail': ''},
                                   {'passed': 6, 'failed': ['tests/a.py::env'], 'tail': ''}))
    assert rec['result'] == 'fixed' and rec['why'] == 'long pictures are cut into views.'
    assert (work / 'agency_management' / 'studio' / 'stage_x.py').read_text() == 'LIMIT = 5\n'
    assert (work / 'agency_management' / 'tests' / 'test_x.py').is_file()
    assert (rec and list((studio_dir / 'backups').rglob('stage_x.py'))[0].read_text() == 'LIMIT = 6\n')
    assert list((studio_dir / 'selffix').glob('*.diff'))
    st = video.load()
    assert st['stages']['render']['status'] == 'pending' and st['status'] == 'pending'
    log = json.loads((video.dir / 'interventions.jsonl').read_text().splitlines()[-1])
    assert log['kind'] == 'self_fix' and log['by'] == 'factory (self-fix)'


def test_engine_core_is_never_changed(world):
    work, studio_dir, video = world

    def edit(copy):
        (copy / 'agency_management' / 'studio' / 'runner.py').write_text('CORE = 2\n')
        return 'FIXED: changed the runner'
    rec = selffix.fix(video.dir, 'render', studio_dir, agent=_agent(edit), tests=_tests({'passed': 5, 'failed': []}))
    assert rec['result'] == 'rejected' and 'runner.py may not be changed' in rec['why']
    assert (work / 'agency_management' / 'studio' / 'runner.py').read_text() == 'CORE = 1\n'
    assert video.load()['stages']['render']['status'] == 'failed'


def test_a_fix_that_breaks_tests_gets_one_more_round_then_stops(world):
    work, studio_dir, video = world
    prompts = []

    def edit(copy):
        (copy / 'comic' / 'lib' / 'ffrender.py').write_text(f'FPS = {24 + len(prompts)}\n')
        prompts.append(1)
        return 'FIXED: x'
    rec = selffix.fix(video.dir, 'render', studio_dir, agent=_agent(edit),
                      tests=_tests({'passed': 5, 'failed': []}, {'passed': 4, 'failed': ['tests/b.py::t'], 'tail': ''},
                                   {'passed': 4, 'failed': ['tests/b.py::t'], 'tail': ''}))
    assert len(prompts) == 2 and rec['result'] == 'tests_failed'
    assert (work / 'comic' / 'lib' / 'ffrender.py').read_text() == 'FPS = 30\n'
    assert 'Self-fix' in video.load()['stages']['render']['error']


def test_not_a_code_problem_changes_nothing(world):
    _, studio_dir, video = world
    rec = selffix.fix(video.dir, 'render', studio_dir, agent=_agent(lambda copy: 'NO_FIX: ChatGPT is signed out.'),
                      tests=_tests({'passed': 5, 'failed': []}))
    assert rec['result'] == 'no_fix' and rec['why'] == 'ChatGPT is signed out.'


def test_a_writer_out_of_its_limit_hands_over_to_the_next(world):
    work, studio_dir, video = world
    out = ('claude', [], lambda prompt, copy: "You've hit your weekly limit · resets Dec 7")

    def edit(copy):
        (copy / 'agency_management' / 'studio' / 'stage_x.py').write_text('LIMIT = 5\n')
        return 'FIXED: shorter pictures.'
    rec = selffix.fix(video.dir, 'render', studio_dir, agent=[out, ('codex', [], _agent(edit)[2])],
                      tests=_tests({'passed': 5, 'failed': []}, {'passed': 5, 'failed': []}))
    assert rec['result'] == 'fixed' and rec['agent'] == 'codex'
    rec = selffix.fix(video.dir, 'render', studio_dir, agent=[out], tests=_tests({'passed': 5, 'failed': []}))
    assert rec['result'] == 'unavailable' and 'weekly limit' in rec['why']


def test_start_once_per_error_never_for_posting(world, monkeypatch):
    _, studio_dir, video = world
    started = []
    monkeypatch.setattr(selffix, '_agent_cmd', lambda: ('claude', ['claude']))
    monkeypatch.delenv('FACTORY_SELFFIX', raising=False)

    class P:
        pid = 999999
    monkeypatch.setattr(selffix.subprocess, 'Popen', lambda *a, **k: started.append(a) or P())

    class Cfg:
        pass
    Cfg.studio_dir = studio_dir
    stage = {'id': 'render'}
    assert selffix.start(Cfg, video, stage, 'HELD: picture holds 11.1 s at /x/y.png')
    assert not selffix.start(Cfg, video, stage, 'HELD: picture holds 12.4 s at /z/w.png')     # same error
    (studio_dir / 'selffix' / 'running.json').unlink()
    assert not selffix.start(Cfg, video, {'id': 'upload'}, 'upload failed')
    assert len(started) == 1


def test_runner_waits_for_the_fixer(studio, tmp_path, monkeypatch):
    cfg, runner = studio(switches={'self_fix': True})
    from studio import selffix as sf
    monkeypatch.setattr(sf, 'start', lambda *a: True)
    video = create(tmp_path / 'w', 'youtube', [{'id': 'render', 'step': 'x:y'}])
    runner._handle(video, {'id': 'render'}, {'error': 'TypeError: boom', 'final': True})
    cur = video.stage('render')
    assert cur['status'] == 'waiting' and 'fixing its own code' in cur['wait_reason'] and cur['retry_at']
