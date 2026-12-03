"""comic_story_v1 inside the factory: profile -> pipelines, job orders, and the records each comic stage writes pass
the factory's own gates (facts, edit, review, publish) and the release licence check. AI / ChatGPT are faked; the
media are tiny real files made with ffmpeg."""
import subprocess
from pathlib import Path

import pytest

from sections.base import CheckContext, evaluate
from sections.pictures import provenance as pv
from sections.setup import profile as profiles
from studio import pipeline as pl
from studio import stages_comic as C
from studio.state import create, read_json, write_json

PIPES = pl.load(Path(__file__).resolve().parents[1] / 'studio' / 'pipeline.json')


class Cfg(dict):
    __getattr__ = dict.get


class V:
    def __init__(self, d):
        self.dir = Path(d)

    def load(self):
        return read_json(self.dir / 'state.json')


def ctx_for(folder, job, stage_id, cfg):
    jobs = folder.parent / 'jobs'
    jobs.mkdir(parents=True, exist_ok=True)
    write_json(jobs / f'{folder.name}.json', job)
    pipe = PIPES[profiles.pipeline_for(job, 'youtube')]
    create(folder, 'youtube', pipe, job=str(jobs / f'{folder.name}.json'), format=job['format'])
    stage = next(s for s in pipe if s['id'] == stage_id)
    return C.Ctx(cfg, V(folder), stage)


def media(path: Path, w: int, h: int, seconds: int):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc2=s={w}x{h}:r=30:d={seconds}',
                    '-f', 'lavfi', '-i', f'sine=f=220:d={seconds}', '-af', 'loudnorm=I=-14:TP=-2', '-c:v', 'libx264',
                    '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(path)], check=True)


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / '_studio').mkdir()
    write_json(tmp_path / 'platforms.json', {'youtube': {'comic_images': 12, 'comic_clips': 2}})
    return Cfg(studio_dir=str(tmp_path / '_studio'), daily=tmp_path / 'Daily', root=tmp_path)


def test_profile_lines_and_no_copies():
    long_job = {'profile': 'comic_story_v1', 'format': 'long'}
    assert profiles.pipeline_for(long_job, 'youtube') == 'youtube_comic'
    assert profiles.pipeline_for({**long_job, 'format': 'short'}, 'youtube') == 'youtube_comic_short'
    assert profiles.pipeline_for(long_job, 'tiktok') is None
    assert [s['id'] for s in PIPES['youtube_comic']][-2:] == ['package', 'upload']
    assert next(s for s in PIPES['youtube_comic'] if s['id'] == 'upload')['switch'] == 'publish'


def test_comic_order_writes_a_daily_long_job(cfg, monkeypatch):
    from sections.writing import run
    import datetime as dt
    monkeypatch.setattr(run.legacy, 'daily_writer', lambda: __import__('daily_writer'))
    ids = run.order(cfg, 'The entire story of Doctor Doom', profile='comic_story_v1')
    job = read_json(cfg.daily / str(dt.date.today()) / 'jobs' / f'{ids[0]}.json')
    assert ids[0].startswith('L') and job['profile'] == 'comic_story_v1' and job['format'] == 'long'


FACTS = [{'text': f'Fact {i}: Doom first appeared in Fantastic Four #5 (1962).',
          'sources': [f'https://a.example/{i}', f'https://b.example/{i}']} for i in range(12)]


def chapters(n=8):
    text = ('Doom made one choice. ' + 'He studied the forbidden machine night after night in the cold lab. ' * 12).strip()
    return [{'id': f'c{i}', 'title': f'Part {i}', 'hook': f'The choice that made Doom {i}', 'ref': 'FF #5 (1962)',
             'creators': 'Stan Lee and Jack Kirby', 'owner': 'Marvel', 'text': text, 'art': ['A1', 'A2'],
             'callouts': [{'word': 'choice', 'text': 'CHOICE'}], 'action': {'A2': 'sparks fly'}} for i in range(1, n + 1)]


def test_research_and_script_records_pass_the_facts_gate(tmp_path, cfg, monkeypatch):
    folder = cfg.daily / '2026-12-03' / 'L20261203_1'
    job = {'id': folder.name, 'format': 'long', 'profile': 'comic_story_v1', 'topic': 'Doctor Doom'}
    answers = iter([{'subject': 'Doctor Doom', 'creators': 'Stan Lee and Jack Kirby', 'owner': 'Marvel', 'facts': FACTS},
                    {'title': 'The ENTIRE Story of Doctor Doom', 'description': 'Doom.', 'tags': ['Doom'],
                     'chapters': chapters(),
                     'art_plan': {'cast': [{'name': 'VICTOR', 'look': 'tall, dark hair'}],
                                  'scenes': {'A1': {'prompt': 'lab', 'characters': ['VICTOR']},
                                             'A2': {'prompt': 'machine', 'characters': []}}}}])

    def fake_ask(prompt, check, **kw):
        d = next(answers)
        assert check(d) == [], check(d)
        return d
    monkeypatch.setattr(C, '_ask', fake_ask)
    ctx = ctx_for(folder, job, 'research', cfg)
    C.research(ctx)
    C.script(ctx_for(folder, job, 'script', cfg))
    res = evaluate('facts', CheckContext(folder, 'research', ('evidence.json', 'factcheck.json', 'pro_job.json')))
    assert res.ok, res.problems
    fc, pj = read_json(folder / 'factcheck.json'), read_json(folder / 'pro_job.json')
    assert fc['script'] == pj['script'] and len(fc['claims']) == 12 and pj['title'].startswith('The ENTIRE')


def test_script_rules_refuse_bad_plans():
    bad = {'title': 'x', 'description': 'y', 'chapters': chapters(3), 'art_plan': {'cast': [], 'scenes': {}}}
    assert any('8-12' in p for p in C._script_problems(bad, 12, 30))
    plan = {'title': 'x', 'description': 'y', 'chapters': chapters(),
            'art_plan': {'cast': [{'name': 'V', 'look': 'l'}], 'scenes': {'A1': {'prompt': 'p', 'characters': ['NOBODY']}}}}
    probs = C._script_problems(plan, 12, 1)
    assert any('A2 has no scene' in p for p in probs) and any('characters must be names' in p for p in probs)
    assert any('budget allows 1' in p for p in probs)


def test_research_needs_two_websites_per_fact():
    one_site = [{'text': 'x', 'sources': ['https://a.example/1', 'https://a.example/2']}] * 8
    assert any('2+ sources' in p for p in C._research_problems({'facts': one_site, 'subject': 's', 'creators': 'c', 'owner': 'o'}))


def test_picture_licence_records_pass_the_release_check(tmp_path):
    (tmp_path / 'art' / 'inbox').mkdir(parents=True)
    (tmp_path / 'art' / 'raw').mkdir()
    from PIL import Image
    Image.new('RGB', (64, 40), (90, 20, 20)).save(tmp_path / 'art' / 'inbox' / 'A1.png')
    write_json(tmp_path / 'art' / 'raw' / '20261203-A1.json', {'images': [{'file': 'inbox/A1.png'}], 'chat': 'https://chatgpt.com/c/x'})
    media(tmp_path / 'video.mp4', 320, 180, 2)
    write_json(tmp_path / 'creative_profile.json', {'x': 1})
    write_json(tmp_path / 'provenance.json', C.provenance_record(tmp_path, tmp_path / 'art' / 'inbox', ['A1', 'A9'],
                                                                  tmp_path / 'video.mp4', tmp_path / 'art' / 'raw'))
    assert pv.problems(tmp_path) == []
    rec = read_json(tmp_path / 'provenance.json')
    assert [a['file'] for a in rec['assets']] == ['art/inbox/A1.png'] and rec['assets'][0]['source_url'].startswith('https://chatgpt')


def test_shorts_and_cut_pass_edit_review_and_publish_gates(tmp_path, cfg):
    day = cfg.daily / '2026-12-03'
    parent = day / 'L20261203_1'
    job = {'id': parent.name, 'format': 'long', 'profile': 'comic_story_v1', 'topic': 'Doom'}
    ctx = ctx_for(parent, job, 'shorts', cfg)
    sc = {'title': 'The ENTIRE Story of Doom', 'description': 'd', 'tags': ['Doom'], 'chapters': chapters(2)}
    write_json(parent / 'script.json', sc)
    C.shorts(ctx)
    made = read_json(parent / 'shorts.json')
    assert sorted(made) == ['c1', 'c2'] and all((day / 'jobs' / f'{v}.json').is_file() for v in made.values())
    assert C.shorts(ctx) and read_json(parent / 'shorts.json') == made          # idempotent
    # what the long video's render + review left for the Shorts
    (parent / 'renders').mkdir()
    (parent / 'narration' / 'c1').mkdir(parents=True)
    (parent / 'art' / 'inbox').mkdir(parents=True)
    (parent / 'art' / 'raw').mkdir()
    media(parent / 'renders' / 'short-c1.mp4', 1080, 1920, 16)
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=d=1', str(parent / 'narration' / 'c1' / 'narration.wav')], check=True)
    (parent / 'renders' / 'short-c1.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nDoom\n')
    write_json(parent / 'renders' / 'shots.json', {'chapters': {'c1': {'duration': 16, 'shots': [{'start': 0, 'end': 3}],
                                                                       'start_in_long': 0}}})
    write_json(parent / 'creative_qc.json', {'video_sha256': 'parentsha', 'score': {'decision': 'PASS', 'total': 88}})
    st = read_json(parent / 'state.json')
    st['stages']['review']['status'] = 'done'
    write_json(parent / 'state.json', st)
    child = day / made['c1']
    cjob = read_json(day / 'jobs' / f"{made['c1']}.json")
    cctx = ctx_for(child, cjob, 'cut', cfg)
    C.cut(cctx)
    up = read_json(child / 'upload.json')
    assert up['title'].endswith('#Shorts') and up['ai_disclosure'] and up['ready'] and 'not affiliated' in up['description']
    from studio.runner import Runner
    Runner._probe_media(child)                                     # what the runner does after an edit stage
    write_json(child / 'creative_profile.json', {'x': 1})
    for section, stage in (('edit', 'cut'), ('review', None), ('publish', 'package')):
        res = evaluate(section, CheckContext(child, stage, ('video.mp4', 'storyboard.json', 'subtitles.srt', 'qc.json',
                                                            'upload.json') if stage == 'cut' else ()))
        assert res.ok, (section, res.problems)
    qc = read_json(child / 'creative_qc.json')
    assert qc['inherited_from']['video'] == parent.name and qc['score']['decision'] == 'PASS'


def test_chatgpt_chats_are_tidied_once_and_marked(tmp_path, monkeypatch):
    from sections.platform.paths import add_comic_lib
    add_comic_lib()
    import chatgpt_image as cg
    raw = tmp_path / 'art' / 'raw'
    raw.mkdir(parents=True)
    a, b = 'https://chatgpt.com/c/' + 'a' * 8 + '-0000-0000-0000-' + '0' * 12, 'https://chatgpt.com/c/not-a-chat'
    write_json(raw / '1-A1.json', {'chat': a, 'images': [{'file': 'inbox/A1.png'}]})
    write_json(raw / '2-A2.json', {'chat': b, 'images': []})
    seen = []
    monkeypatch.setattr(cg, 'Neo', lambda: (_ for _ in ()).throw(AssertionError('browser opened')))
    monkeypatch.setattr(cg, 'delete_chats', lambda urls: seen.extend(urls) or {u: 'deleted' for u in urls})
    assert cg.tidy(tmp_path) == {a: 'deleted', b: 'deleted'}
    assert read_json(raw / '1-A1.json')['chat_deleted']
    seen.clear()
    cg.tidy(tmp_path)                       # already deleted chats are not opened again
    assert seen == []


def test_delete_chats_ignores_addresses_that_are_not_chats(monkeypatch):
    from sections.platform.paths import add_comic_lib
    add_comic_lib()
    import chatgpt_image as cg
    monkeypatch.setattr(cg, 'Neo', lambda: (_ for _ in ()).throw(AssertionError('browser opened')))
    assert cg.delete_chats(['https://chatgpt.com/', 'https://example.com/c/x', '']) == {}


def test_measured_bounce_caps_editing_and_is_reported():
    rv = {'ratings': {'editing': {'rating': 4, 'note': 'lively'}}, 'defects': [{'id': 'd1', 'severity': 'low'}]}
    edit = {'same_picture_run': 7, 'frozen_share': 0.02, 'new_picture_s': 10.4,
            'verdict': {'same_picture_run': 'too high', 'frozen_share': 'ok', 'new_picture_s': 'too high'}}
    C._edit_findings(rv, edit)
    assert rv['ratings']['editing']['rating'] == 3
    assert [d['severity'] for d in rv['defects']] == ['low', 'medium', 'low']
    assert all(d['root_cause'] == 'motion' for d in rv['defects'][1:])


def test_measured_edit_within_reference_changes_nothing():
    rv = {'ratings': {'editing': {'rating': 5}}, 'defects': []}
    C._edit_findings(rv, {'verdict': {k: 'ok' for k in ('same_picture_run', 'frozen_share', 'new_picture_s')}})
    assert rv == {'ratings': {'editing': {'rating': 5}}, 'defects': []}


def test_a_new_script_sets_the_old_pictures_aside(tmp_path):
    (tmp_path / 'art' / 'inbox').mkdir(parents=True)
    (tmp_path / 'art' / 'inbox' / 'A1.png').write_bytes(b'old')
    (tmp_path / 'animation-test' / 'mp4').mkdir(parents=True)
    (tmp_path / 'animation-test' / 'mp4' / 'A1.mp4').write_bytes(b'old')
    C._set_aside_old_art(tmp_path)
    assert not (tmp_path / 'art' / 'inbox').exists() and not (tmp_path / 'animation-test' / 'mp4').exists()
    kept = list((tmp_path / 'art').glob('old-*/*/A1.*'))
    assert len(kept) == 2


def test_motion_is_made_locally_without_codex(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw
    import sys
    (tmp_path / 'art' / 'inbox').mkdir(parents=True)
    im = Image.new('RGB', (300, 200), (40, 40, 60))
    ImageDraw.Draw(im).ellipse((120, 40, 180, 180), fill=(220, 180, 120))       # a "figure" on a plain room
    im.save(tmp_path / 'art' / 'inbox' / 'A1.png')
    write_json(tmp_path / 'script.json', {'chapters': [{'id': 'c1', 'art': ['A1', 'A2']}]})   # A2 was never drawn
    monkeypatch.setitem(sys.modules, 'codex_animate', None)                   # importing Codex would fail the test
    out = C.animate(C.Ctx(None, V(tmp_path), {'id': 'animate'}))
    rec = read_json(tmp_path / 'animation.json')
    assert rec['clips'] == [] and rec['local_motion'] == ['A1'] and 'no Codex' in rec['method']
    assert (tmp_path / 'art' / 'layers' / 'A1-bg.png').is_file() and '1 pictures ready' in out


@pytest.mark.parametrize('has_styles', [False, True])
def test_art_prompts_only_reference_style_images_when_attached(cfg, tmp_path, monkeypatch, has_styles):
    from PIL import Image
    from sections.platform.paths import add_comic_lib
    add_comic_lib()
    import chatgpt_image as cg
    styles = tmp_path / 'channel-style'
    styles.mkdir()
    expected = []
    if has_styles:
        for name in ('style-closeup.png', 'style-street.png'):
            path = styles / name
            Image.new('RGB', (32, 24), 'grey').save(path)
            expected.append(path)
    monkeypatch.setattr(C, 'STYLE_REFS', styles)
    monkeypatch.setattr(C, '_tidy_chats', lambda ctx: None)
    folder = cfg.daily / '2099-12-31' / 'L20991231_1'
    ctx = ctx_for(folder, {'id': folder.name, 'format': 'long', 'profile': 'comic_story_v1'}, 'art', cfg)
    write_json(folder / 'script.json', {'chapters': [{'id': 'c1', 'art': ['A1', 'A2']}]})
    write_json(folder / 'art_plan.json', {
        'cast': [{'name': 'REED', 'look': 'curly hair and a raincoat'}],
        'scenes': {'A1': {'prompt': 'Reed at a desk.', 'characters': ['REED']},
                   'A2': {'prompt': 'An empty street.', 'characters': []}}})
    calls = []

    def draw(ep, key, text, refs, **kw):
        calls.append((key, text, list(refs)))
        assert all(p.is_file() for p in refs)
        Image.new('RGB', (80, 60), 'grey').save(ep / 'art' / 'inbox' / f'{key}.png')
        return {'images': [{'file': f'inbox/{key}.png'}], 'error': '', 'chat': '', 'refused': False, 'limit': False}
    monkeypatch.setattr(cg, 'draw', draw)
    assert C.art(ctx).startswith('2/2 pictures')
    assert [key for key, _, _ in calls] == ['sheet', 'A1', 'A2']
    assert calls[0][2] == expected
    for _, text, refs in calls:
        assert ('attached STYLE images' in text) is has_styles
        assert 'clean dark ink outlines' in text and 'No gore' in text
        assert refs[:len(expected)] == expected
        if not has_styles:
            assert 'written description' in text
    assert 'attached CHARACTER REFERENCE' in calls[1][1] and len(calls[1][2]) == len(expected) + 1
    assert 'No recurring characters' in calls[2][1] and calls[2][2] == expected
