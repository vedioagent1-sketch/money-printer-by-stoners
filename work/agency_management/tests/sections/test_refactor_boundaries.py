import importlib
import json

from sections.base import SECTIONS
from sections.coverage_floor import below_floor
from sections.platform.paths import add_import_paths
from sections.platform.runtime import Paths, paths_for, using_paths


def test_scoped_paths_restore_previous_context(tmp_path):
    def path_set(prefix):
        p = tmp_path / prefix
        return Paths(p/'day',p/'extra',p/'reserve',p/'tiktok',p/'log')
    original, nested = path_set('original'), path_set('nested')
    assert paths_for(original) is original
    with using_paths(nested):
        assert paths_for(original) is nested
        assert nested.jobs == nested.tiktok/'jobs'
    assert paths_for(original) is original


def test_section_coverage_checks_each_threshold():
    report = {'files': {f'sections/{name}/run.py': {'summary':{'num_statements':10,'covered_lines':9}}
                        for name in SECTIONS}}
    assert below_floor(report) == []
    report['files']['sections/review/run.py']['summary']['covered_lines'] = 6
    assert below_floor(report) == ['review: 60.0% measured, 70% required']


def test_pro_renderer_passes_local_policy_without_overwriting_helpers(tmp_path, monkeypatch):
    from studio.pro import render, audio, publish_kit

    add_import_paths()
    cv = importlib.import_module('comic_video')
    mv = importlib.import_module('make_video')
    still, card, hook, story = cv.still_frames, cv.card_frames, cv.hook_card, mv.storyboard_v3
    (tmp_path/'pro_job.json').write_text('{"title":"fixture","script":"one line","format":"short"}')
    (tmp_path/'plan.json').write_text('{"mood":"dark","hook_text":"One line","beats":[]}')
    (tmp_path/'visuals.json').write_text('{"beats":[]}')
    monkeypatch.setattr(audio,'pick_music',lambda *_:(None,'made here'))
    monkeypatch.setattr(cv,'spoken_words',lambda *_:[])
    monkeypatch.setattr(cv,'duration',lambda *_:1.0)
    monkeypatch.setattr(publish_kit,'apply',lambda *a,**k:{})
    def capture(job, *, renderer):
        assert isinstance(renderer, cv.Renderer)
        assert renderer.hook is not hook and renderer.still is not still
        assert renderer.storyboard is not story
        assert json.loads(open(job,encoding='utf-8').read())['title']=='fixture'
        return {'ready':True}
    monkeypatch.setattr(mv,'run',capture)
    render.main(tmp_path)
    assert (cv.still_frames,cv.card_frames,cv.hook_card,mv.storyboard_v3)==(still,card,hook,story)
