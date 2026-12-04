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
    text = ('Doom made one choice. ' + 'He studied the forbidden machine night after night in the cold lab. ' * 12).strip().replace('the cold lab.', 'the cold lab and waited.', 1)
    return [{'id': f'c{i}', 'title': f'Part {i}', 'hook': f'The choice that made Doom {i}', 'ref': 'FF #5 (1962)',
             'creators': 'Stan Lee and Jack Kirby', 'owner': 'Marvel', 'text': text, 'art': ['A1', 'A2'],
             'cues': {'A1': 'Doom made one choice', 'A2': 'the cold lab and waited'},
             'callouts': [{'word': 'choice', 'text': 'CHOICE'}], 'action': {'A2': 'sparks fly'}} for i in range(1, n + 1)]


def test_research_and_script_records_pass_the_facts_gate(tmp_path, cfg, monkeypatch):
    write_json(cfg.root / 'platforms.json', {'youtube': {'comic_images': 12, 'comic_clips': 0}})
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


@pytest.mark.parametrize('vertical_decision', [None, 'HOLD', 'PASS'])
def test_shorts_and_cut_pass_edit_review_and_publish_gates(tmp_path, cfg, monkeypatch, vertical_decision):
    day = cfg.daily / '2026-12-03'
    parent = day / 'L20261203_1'
    job = {'id': parent.name, 'format': 'long', 'profile': 'comic_story_v1', 'topic': 'Doom'}
    ctx = ctx_for(parent, job, 'shorts', cfg)
    sc = {'title': 'The ENTIRE Story of Doom', 'description': 'd', 'tags': ['Doom'], 'chapters': chapters(2)}
    if vertical_decision:
        sc['format_review_version'] = C.FORMAT_REVIEW_VERSION
        monkeypatch.setattr(C, '_vertical_review', lambda *_: ({}, {'decision': vertical_decision, 'total': 88}))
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
    if vertical_decision == 'HOLD':
        with pytest.raises(C.Hold, match='vertical creative review HOLD'):
            C.cut(cctx)
        assert not read_json(child / 'upload.json')['ready']
        assert read_json(child / 'creative_qc.json')['score']['decision'] == 'HOLD'
        return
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
    assert qc['score']['decision'] == 'PASS'
    if vertical_decision:
        assert qc['layout'] == 'short' and qc['benchmark'] == ['Hulk', 'Yinsen']
    else:
        assert qc['inherited_from']['video'] == parent.name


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
    kept = list((tmp_path / 'art').glob('old-*/**/A1.*'))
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


def test_optional_codex_clips_respect_budget_and_use_local_fallback(tmp_path, monkeypatch):
    import sys, types
    folder = tmp_path / 'episode'
    inbox = folder / 'art' / 'inbox'
    inbox.mkdir(parents=True)
    for key in ('A1', 'A2', 'A3'):
        (inbox / f'{key}.png').touch()
    write_json(folder / 'script.json', {'chapters': [{
        'art': ['A1', 'A2', 'A3'],
        'action': {'A1': 'Victor takes two steps', 'A2': 'Victor turns his head', 'A3': 'Victor lets go',
                   '../unsafe': 'must not be called'}}]})
    monkeypatch.setitem(sys.modules, 'motion25d', types.SimpleNamespace(layers=lambda *x: (None, object(), None, None)))
    monkeypatch.setattr(C, '_budget', lambda c: {'clips': 2})
    monkeypatch.setattr(C, '_clip_usable', lambda p: p.is_file())
    calls = []
    def fake(ep, key, action, mode, **kw):
        calls.append((key, mode, kw['landscape']))
        if key == 'A1':
            clip = ep / 'animation-test' / 'mp4' / f'{key}.mp4'
            clip.parent.mkdir(parents=True)
            clip.touch()
            return {'files': ['A1.gif']}
        return {'files': [], 'limit': True}
    monkeypatch.setitem(sys.modules, 'codex_animate', types.SimpleNamespace(animate=fake))
    ctx = C.Ctx(types.SimpleNamespace(studio_dir=str(tmp_path)), V(folder), {'id': 'animate'})
    assert C.animate(ctx).startswith('1 accepted Codex')
    assert calls == [('A1', 'hold', True), ('A2', 'hold', True)]
    rec = read_json(folder / 'animation.json')
    assert rec['clips'] == ['A1'] and rec['local_motion'] == ['A2', 'A3']
    assert 'usage limit' in rec['rejected']['A2']
    assert C.animate(ctx).startswith('1 accepted Codex') and len(calls) == 2


def test_staged_animation_rejects_static_or_missing_clips(tmp_path):
    flat = tmp_path / 'flat.mp4'
    stub = tmp_path / 'bad.mp4'
    stub.write_text('invalid video')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                    'color=c=black:s=320x180:r=24:d=3', '-c:v', 'libx264', str(flat)], check=True)
    moving = tmp_path / 'moving.mp4'
    media(moving, 320, 180, 3)
    assert C._clip_usable(moving)
    assert not C._clip_usable(flat) and not C._clip_usable(stub)


def test_renderer_uses_only_the_accepted_clip_for_factory_job(tmp_path, monkeypatch):
    C._lib()
    import longform
    inbox = tmp_path / 'art' / 'inbox'
    clips = tmp_path / 'animation-test' / 'mp4'
    inbox.mkdir(parents=True)
    clips.mkdir(parents=True)
    (inbox / 'A1.png').touch()
    (clips / 'A1.mp4').touch()
    chapter = {'id': 'c1', 'text': 'Doom moves.', 'art': ['A1']}
    words = [{'word': 'Doom', 'start': 0.0}, {'word': 'moves', 'start': .6}]
    write_json(tmp_path / 'animation.json', {'clips': []})
    assert longform.shots_for(tmp_path, chapter, words, 2.8)[0]['src'].endswith('A1.png')
    write_json(tmp_path / 'animation.json', {'clips': ['A1']})
    shots = longform.shots_for(tmp_path, chapter, words, 5.0)
    assert shots[0]['src'].endswith('A1.mp4') and shots[0]['end'] == 3.0
    assert shots[1]['src'].endswith('A1.png') and shots[1]['start'] == 3.0



def test_factory_spoken_year_changes_voice_only():
    C._lib()
    import longform
    original = 'In 1962, issue 1962 was reviewed on April tenth, 1962. His 1984 comic appeared later.'
    assert longform.spoken_text(original) == ('In nineteen sixty-two, issue 1962 was reviewed on April tenth, '
                                               'nineteen sixty-two. His nineteen eighty-four comic appeared later.')
    assert longform.spoken_text('Cynthia and Cynthiab', {'Cynthia': 'SIN-thee-uh'}) == '⟦Cynthia|SIN-thee-uh⟧ and Cynthiab'
    assert '1962' in original


def test_factory_exact_cues_advance_five_frames(tmp_path):
    C._lib()
    import longform
    inbox = tmp_path / 'art' / 'inbox'
    inbox.mkdir(parents=True)
    for name in ('A1','A2'):
        (inbox / f'{name}.png').touch()
    ch = {'id': 'c1', 'text': 'Doom stands still. Victor takes a step.', 'art': ['A1','A2'],
          'cues': {'A1':'Doom stands still','A2':'Victor takes a step'}}
    words = [{'word':w,'start':i*.5} for i,w in enumerate(ch['text'].split())]
    shots = longform.shots_for(tmp_path,ch,words,4.)
    target = next(s for s in shots if s['src'].endswith('A2.png'))
    assert target['start'] == pytest.approx(1.5-5/30, abs=.001)
    assert all(s['safe_frame'] for s in shots)
    ch['cues']['A2'] = 'not here'
    with pytest.raises(ValueError, match='absent'):
        longform.shots_for(tmp_path,ch,words,4.)


@pytest.mark.parametrize('layout', ['long', 'short'])
def test_safe_frame_preserves_top_and_bottom_source_pixels(tmp_path, monkeypatch, layout):
    from PIL import Image, ImageDraw
    C._lib()
    import ffrender
    monkeypatch.setitem(ffrender.SIZES, layout, (320,180) if layout == 'long' else (180,320))
    im = Image.new('RGB',(270,180),'#333333')
    draw = ImageDraw.Draw(im)
    draw.rectangle((80,0,190,14),fill='#00f000')
    draw.rectangle((80,166,190,179),fill='#f00000')
    src = tmp_path/'picture.png'; im.save(src)
    out = ffrender.shot_clip(dict(src=str(src),start=0,end=.3,safe_frame=True),layout,tmp_path,0)
    # a still moves (crop-free push-in): its last frame shows the whole picture at full fit
    raw = subprocess.check_output(['ffmpeg','-v','error','-i',str(out),'-vf','reverse','-frames:v','1','-c:v','png','-threads','1','-f','image2pipe','-'])
    import io
    final = Image.open(io.BytesIO(raw)).convert('RGB')
    if layout == 'long':
        top,bottom = final.getpixel((160,4)),final.getpixel((160,175))
    else:
        top,bottom = final.getpixel((90,98)),final.getpixel((90,213))
    assert top[1] > 160 and top[0] < 65
    assert bottom[0] > 160 and bottom[1] < 65


def test_long_only_factory_render_never_encodes_a_short(tmp_path, monkeypatch):
    C._lib()
    import longform
    ep = tmp_path
    ch = {'id':'c1','title':'Title','hook':'A clear hook','art':['A1'],'text':'Victor makes a choice.'}
    write_json(ep/'script.json', {'title':'Doom chapter','description':'desc','chapters':[ch]})
    d = ep/'narration/c1'
    write_json(d/'words.json',[{'word':w,'start':i*.45,'end':i*.45+.3} for i,w in enumerate(ch['text'].split())])
    write_json(d/'chapter.json', {'duration':2.5})
    (d/'narration.wav').touch()
    inbox=ep/'art/inbox';inbox.mkdir(parents=True);(inbox/'A1.png').touch()
    calls=[]
    monkeypatch.setattr(longform.ffrender, 'render', lambda spec: calls.append(spec['layout']))
    monkeypatch.setattr(longform.subprocess, 'run', lambda *a,**k: None)
    longform.render(ep, include_shorts=False)
    manifest=read_json(ep/'renders/shots.json')
    assert calls==['long'] and manifest['shorts_deferred'] is True and manifest['chapters']['c1']['shots']
    assert not (ep/'renders/short-c1.mp4').exists()
    child=ep/'child';child.mkdir()
    longform.render_reviewed_short(ep, 'c1', manifest['chapters']['c1'], child)
    assert calls==['long','short'] and (child/'subtitles.srt').is_file()


def test_deferred_short_refuses_failed_or_stale_parent_before_render(tmp_path, monkeypatch):
    import types
    C._lib()
    import longform
    parent=tmp_path/'long'
    video=parent/'video.mp4';parent.mkdir();video.write_bytes(b'review me')
    write_json(parent/'renders/shots.json',{'shorts_deferred':True,'chapters':{'c1':{'shots':[{}]}}})
    cfg=types.SimpleNamespace()
    child=tmp_path/'short'
    job={'parent':'long','parent_dir':str(parent),'chapter':'c1'}
    class JobCtx:
        dir=child
        def job(self):
            return job
    calls=[]
    monkeypatch.setattr(longform,'render_reviewed_short',lambda *x: calls.append(x))
    write_json(parent/'state.json',{'stages':{'review':{'status':'failed'}}})
    with pytest.raises(C.Wait):
        C.cut(JobCtx())
    write_json(parent/'state.json',{'stages':{'review':{'status':'done'}}})
    write_json(parent/'creative_qc.json',{'score':{'decision':'HOLD'},'video_sha256':C._sha(video)})
    with pytest.raises(C.Hold,match='did not pass'):
        C.cut(JobCtx())
    write_json(parent/'creative_qc.json',{'score':{'decision':'PASS'},'video_sha256':'stale'})
    with pytest.raises(C.Hold,match='exact creative review'):
        C.cut(JobCtx())
    assert not calls


def test_long_labels_are_not_narration_captions_or_short_overlays(tmp_path, monkeypatch):
    C._lib()
    import longform
    chapter = {'id': 'c1', 'title': 'Title', 'hook': 'A clear hook',
               'art': ['A1', 'A2'], 'text': 'Victor enters a room. A letter arrives in April.',
               'cues': {'A1': 'Victor enters', 'A2': 'A letter arrives'}, 'long_labels': {'A2': 'APRIL 1962'}}
    write_json(tmp_path/'script.json', {'title': 'Doom chapter', 'description': 'desc', 'chapters': [chapter]})
    narration = tmp_path/'narration/c1'
    words = [{'word': word, 'start': i, 'end': i + .5} for i, word in enumerate(chapter['text'].split())]
    write_json(narration/'words.json', words)
    write_json(narration/'chapter.json', {'duration': 10})
    (narration/'narration.wav').touch()
    inbox = tmp_path/'art/inbox'
    inbox.mkdir(parents=True)
    for key in chapter['art']:
        (inbox/f'{key}.png').touch()
    outputs = {}
    monkeypatch.setattr(longform.ffrender, 'render', lambda spec: outputs.update({spec['layout']: spec}))
    monkeypatch.setattr(longform.subprocess, 'run', lambda *a, **k: None)
    longform.render(tmp_path)
    assert outputs['long']['captions'] is False
    assert [card['text'] for card in outputs['long']['titles']] == ['Doom chapter', 'APRIL 1962']
    assert outputs['short'].get('captions', True) and [card['text'] for card in outputs['short']['titles']] == ['A clear hook']


def test_opening_creative_hold_is_bound_to_the_screened_export(tmp_path, monkeypatch):
    from types import SimpleNamespace

    ctx = SimpleNamespace(dir=tmp_path, stage={'id': 'art'})
    video = tmp_path/C.comic_pilot.VIDEO
    video.parent.mkdir()
    video.write_bytes(b'opening with weak ending')
    monkeypatch.setattr(C, '_frames', lambda *args, **kwargs: [Path(f'{i}.jpg') for i in range(8)])
    calls = []
    def review(prompt, check, **kwargs):
        answer = {'decision': 'HOLD', 'findings': ['The map starts already open at 23 seconds.']}
        assert check(answer) == []
        calls.append(prompt)
        return answer
    monkeypatch.setattr(C, '_ask', review)
    for _ in range(2):
        with pytest.raises(C.Hold, match='map starts already open'):
            C._review_opening(ctx)
    assert len(calls) == 1
    video.write_bytes(b'revised opening')
    with pytest.raises(C.Hold, match='map starts already open'):
        C._review_opening(ctx)
    assert len(calls) == 2


def test_owner_remake_starts_new_script_and_archives_previous_art_budget(tmp_path, cfg, monkeypatch):
    from onboarding.setup_flow import first_video_remake
    from onboarding.store import Store

    folder = cfg.daily/'2026-12-03'/'L20261203_1'
    job = {'id': folder.name, 'format': 'long', 'profile': C.PROFILE, 'topic': 'Doom'}
    ctx_for(folder, job, 'script', cfg)
    stage_state = read_json(folder/'state.json')
    stage_state['stages']['research']['status'] = 'done'
    stage_state['stages']['script']['status'] = 'done'
    stage_state['stages']['review']['status'] = 'failed'
    write_json(folder/'state.json', stage_state)
    store = Store(cfg.root)
    store.write_json('active.json', {'key': 'doom'})
    store.write_json('channels/doom/first_video.json', {'id': folder.name, 'topic': 'Doom', 'folder': str(folder)})
    write_json(folder/'art/raw/old-picture.json', {'sent': True})
    write_json(folder/'art_receipts.json', {'pictures': {'A1': {'ok': True}}})
    write_json(folder/C.comic_pilot.REPORT, {'status': 'pass'})
    write_json(folder/'evidence.json', {'subject': 'Doom', 'creators': 'Creators', 'owner': 'Owner', 'facts': FACTS})
    for name in ('factcheck.json', 'pro_job.json'):
        write_json(folder/name, {})
    first_video_remake(store, cfg, 150)
    remake = read_json(folder/'state.json')
    assert remake['stages']['research']['status'] == 'done'
    assert all(remake['stages'][stage]['status'] == 'pending' for stage in ('script', 'art', 'animate', 'render', 'review'))
    planned = chapters()
    words = [f'word{index}' for index in range(130)]
    keys = [f'O{i}' for i in range(8)]
    planned[0].update(text=' '.join(words), art=keys, callouts=[],
                      cues={key: ' '.join(words[i*9:i*9+3]) for i, key in enumerate(keys)})
    scenes = {key: {'prompt': 'an original workbench', 'characters': []} for key in [*keys, 'A1', 'A2']}
    answer = {'title': 'Doom', 'description': 'A story', 'chapters': planned,
              'art_plan': {'cast': [{'name': 'Archivist', 'look': 'Round glasses'}], 'scenes': scenes}}

    def plan(prompt, check, **kwargs):
        assert 'Long-video graphics' in prompt and 'Hulk and Yinsen' in prompt
        assert check(answer) == []
        return answer

    monkeypatch.setattr(C, '_ask', plan)
    C.script(ctx_for(folder, job, 'script', cfg))
    script = read_json(folder/'script.json')
    assert script['format_review_version'] == C.FORMAT_REVIEW_VERSION
    assert script['chapters'][0]['min_opening_shots'] == 7
    assert script['chapters'][0]['max_shot_seconds'] == 3.7
    assert not (folder/'art/raw/old-picture.json').exists() and not (folder/C.comic_pilot.REPORT).exists()
    assert list((folder/'art').glob('old-*/art_raw/old-picture.json'))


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
    assert calls[0][0] == 'sheet'
    by_key = {key: (text, refs) for key, text, refs in calls}
    assert len(calls) == 3 and set(by_key) == {'sheet', 'A1', 'A2'}
    assert by_key['sheet'][1] == expected
    for _, text, refs in calls:
        assert ('attached STYLE images' in text) is has_styles
        assert 'clean dark ink outlines' in text and 'No gore' in text
        assert refs[:len(expected)] == expected
        if not has_styles:
            assert 'written description' in text
    assert 'attached CHARACTER REFERENCE' in by_key['A1'][0] and len(by_key['A1'][1]) == len(expected) + 1
    assert 'No recurring characters' in by_key['A2'][0] and by_key['A2'][1] == expected


def test_one_video_can_get_extra_pictures_without_changing_the_others(tmp_path, cfg):
    from types import SimpleNamespace
    one, other = tmp_path / 'one', tmp_path / 'other'
    (one / 'art').mkdir(parents=True)
    other.mkdir()
    base = C._budget(SimpleNamespace(dir=other, cfg=cfg))['images']
    write_json(one / 'art' / C.EXTRA_PICTURES, {'images': 30, 'by': 'owner'})
    assert C._budget(SimpleNamespace(dir=one, cfg=cfg))['images'] == base + 30
    assert C._budget(SimpleNamespace(dir=other, cfg=cfg))['images'] == base
