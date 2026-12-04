"""No provider traffic: fixture art, clocks and clips qualify the comic pilot gate."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from sections.engine.context import Hold
from studio import comic_pilot as pilot, stages_comic as stage
from studio.state import read_json, write_json


def fixture(root):
    tokens = [f'word{i:03d}' + ('.' if i == 62 else '') for i in range(105)]
    words = [{'word': w, 'start': i*.4, 'end': i*.4 + .3} for i,w in enumerate(tokens)]
    keys = [f'A{i}' for i in range(1, 9)]
    chapter = {'id': 'c1', 'text': ' '.join(tokens), 'art': keys,
               'cues': {k: ' '.join(tokens[i*10:i*10+2]) for i,k in enumerate(keys)},
               'action': {'A1':'The inventor stands and reaches for her wrench.',
                          'A3':'The inventor kneels to test the circuit.',
                          'A6':'The inventor pulls back and stumbles visibly.'}}
    script = {'title':'The workshop', 'chapters':[chapter], 'comic_pilot_version': pilot.VERSION}
    scenes = {k:{'prompt':k, 'characters':['Ada']} for k in keys}
    write_json(root/'script.json', script)
    write_json(root/'art_plan.json', {'scenes':scenes, 'cast':[{'name':'Ada','look':'a test character'}]})
    return script, scenes, words


def mock_work(root, monkeypatch, *, frozen=None):
    script, scenes, words = fixture(root)
    events = []
    data = pilot._paths('c1')
    for f in data:
        path=root/f
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes(str(f), 'utf8'))
    monkeypatch.setattr(pilot, '_voice', lambda *a: (words, 42.1, data))
    monkeypatch.setattr(pilot, 'probe_motion', lambda p, duration: {'accepted': p.stem != frozen,
                                                                     'reason': 'frozen' if p.stem == frozen else ''})

    def draw(key):
        events.append(('draw', key))
        d = root/'art/inbox'
        d.mkdir(parents=True, exist_ok=True)
        (d/f'{key}.png').write_bytes(bytes(f'picture {key}', 'utf8'))
        return True

    def generate(key, brief):
        assert 'inventor' in brief
        events.append(('animate', key))
        d = root/'animation-test/mp4'
        d.mkdir(parents=True, exist_ok=True)
        p=d/f'{key}.mp4'
        p.write_bytes(bytes(f'clip {key}', 'utf8'))
        return p, ''

    def render(folder, shots, words_, voice_path, end):
        events.append(('screen', round(end,3)))
        assert len(shots) == 7 and shots[0]['safe_frame']
        assert shots[0]['hold_action'] == 3.0 and shots[0]['end'] > 3.0
        assert words_ == words and voice_path == data[0]
        (folder/pilot.VIDEO).write_bytes(b'rendered test screening')
        return end

    monkeypatch.setattr(pilot, '_render', render)
    return script, scenes, events, draw, generate


def test_pilot_pass_is_bound_to_cues_assets_and_preview_then_reused(tmp_path, monkeypatch):
    script, scenes, events, draw, generate = mock_work(tmp_path, monkeypatch)
    args = dict(clip_budget=3, draw=draw, generate=generate, progress=lambda _: None)
    stage._lib()
    pilot.screen(tmp_path, script, scenes, **args)
    rec = read_json(tmp_path/pilot.REPORT)
    assert rec['status']=='pass' and 20 <= rec['duration_s'] <= 30
    assert rec['approved_action_keys'] == ['A1', 'A3', 'A6']
    assert events[-1][0]=='screen' and ('draw', 'A8') not in events
    assert pilot.valid_pass(tmp_path, script)
    events.clear()
    pilot.screen(tmp_path, script, scenes, **args)
    assert not events
    (tmp_path/'art/inbox/A6.png').write_bytes(b'changed artwork')
    assert not pilot.valid_pass(tmp_path, script)


def test_pilot_stops_before_bulk_when_final_third_clip_is_frozen(tmp_path, monkeypatch):
    script, scenes, events, draw, generate = mock_work(tmp_path, monkeypatch, frozen='A6')
    stage._lib()
    with pytest.raises(Hold, match='bulk art was not started'):
        pilot.screen(tmp_path, script, scenes, clip_budget=3, draw=draw, generate=generate,
                     progress=lambda _: None)
    rec = read_json(tmp_path/pilot.REPORT)
    assert rec['status']=='hold' and rec['motion']['A6']['reason']=='frozen'
    assert not any(event[0]=='screen' or event[1]=='A8' for event in events)
    assert not (tmp_path/pilot.VIDEO).exists()


def test_unplanned_long_still_hold_and_insufficient_budget_fail_without_providers(tmp_path, monkeypatch):
    script, scenes, words = fixture(tmp_path)
    chapter = script['chapters'][0]
    del chapter['cues']['A2']
    chapter['art'].remove('A2')
    stage._lib()
    with pytest.raises(ValueError, match='same setup'):
        pilot._timeline(chapter, words,42.1,scenes)
    never = lambda *a: pytest.fail('provider must not be called')
    with pytest.raises(Hold, match='at least two'):
        pilot.screen(tmp_path, script, scenes,clip_budget=1,draw=never,generate=never,progress=lambda _:None)
    assert pilot.valid_pass(tmp_path, {'chapters': []})   # old saved jobs are not migrated


@pytest.mark.parametrize('motion,accepted', [('still',False),('camera',False),('localized',True)])
def test_real_motion_probe_rejects_frozen_and_camera_only(tmp_path, motion, accepted):
    np = pytest.importorskip('numpy')
    cv2 = pytest.importorskip('cv2')
    rng = np.random.default_rng(49285)
    backdrop = np.uint8(rng.uniform(30,230,(108,160)))
    backdrop = cv2.GaussianBlur(backdrop,(3,3),0)
    texture = np.uint8(rng.uniform(25,240,(22,22)))
    sequence=[]
    for i in range(24):
        frame=backdrop.copy()
        if motion=='localized':
            frame[44:66,48+i:70+i]=texture
        elif motion=='camera':
            frame=np.roll(frame,i,axis=1)
        sequence.append(frame.tobytes())
    path = tmp_path/'out.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-threads','1','-f','rawvideo','-pix_fmt','gray',
                    '-s','160x108','-framerate','8','-i','-', '-c:v','libx264','-threads','1',str(path)],
                   input=b''.join(sequence),check=True)
    data = pilot.probe_motion(path, 3.0)
    assert data['accepted'] is accepted, data


@pytest.mark.parametrize('with_refs',[False,True])
def test_factory_art_uses_text_style_when_no_style_attachment(tmp_path,monkeypatch,with_refs):
    from PIL import Image
    cfg=SimpleNamespace(studio_dir=str(tmp_path/'_studio'))
    monkeypatch.setattr(stage, '_budget', lambda _:{'images':12, 'clips':0})
    folder=tmp_path/'Daily'/'2026-12-03'/'L20261203_1'
    ctx=SimpleNamespace(cfg=cfg, dir=folder, stage={'id':'art'})
    write_json(folder/'script.json',{'chapters':[{'id':'c1','art':['A1']}]})
    write_json(folder/'art_plan.json',{'cast':[{'name':'V','look':'an inventor'}],
                                     'scenes':{'A1':{'prompt':'at the desk','characters':['V']}}})
    styles=tmp_path/'style-fixture'
    styles.mkdir()
    if with_refs:
        Image.new('RGB',(32,32),'blue').save(styles/'style-real.png')
    monkeypatch.setattr(stage,'STYLE_REFS',styles)
    monkeypatch.setattr(stage,'_tidy_chats',lambda _:None)
    calls=[]
    def draw(ep,key,text,refs,**kwargs):
        calls.append((key,text,refs))
        Image.new('RGB',(32,32),'blue').save(ep/'art/inbox'/f'{key}.png')
        return {'images':[{'file': f'{key}.png'}], 'error':'', 'chat':'', 'refused':False, 'limit':False}
    monkeypatch.setitem(sys.modules,'chatgpt_image',SimpleNamespace(draw=draw,recover_pending=lambda *_:None))
    stage.art(ctx)
    assert all(('attached STYLE' in text) is with_refs for _,text,_ in calls)
    assert ('attached CHARACTER REFERENCE' in calls[-1][1]) and calls[-1][2][-1].name=='ref-A1.png'
    assert len(calls[0][2])==int(with_refs)


def test_versioned_full_render_holds_before_any_full_render(tmp_path,monkeypatch):
    script, _, _ = fixture(tmp_path)
    assert not pilot.valid_pass(tmp_path,script)
    stage._lib()
    import longform
    monkeypatch.setattr(longform,'render',lambda *a,**kw: pytest.fail('bulk renderer must not run'))
    ctx=SimpleNamespace(dir=tmp_path, stage={'id':'render'})
    with pytest.raises(Hold,match='before any full production render'):
        stage.render(ctx)


def test_pilot_cue_plan_preserves_full_script_narration(tmp_path):
    script, scenes, words = fixture(tmp_path)
    stage._lib()
    end, timeline, actions = pilot._timeline(script['chapters'][0],words,42.1,scenes)
    assert end == 25.1 and timeline[0][0]=='A1' and timeline[-1][0]=='A7'
    assert [a[0] for a in actions]==['A1','A6','A3']


@pytest.mark.parametrize('frozen', [None, 'A6'])
def test_art_worker_defers_nonopening_draws_until_screen_pass(tmp_path, monkeypatch, frozen):
    from PIL import Image
    script, _, events, _, generate = mock_work(tmp_path,monkeypatch,frozen=frozen)
    monkeypatch.setattr(stage,'_budget',lambda _: {'images':15,'clips':3})
    monkeypatch.setattr(stage,'_pilot_generator',lambda *a:generate)
    monkeypatch.setattr(stage,'_tidy_chats',lambda _:None)
    monkeypatch.setattr(stage,'STYLE_REFS',tmp_path/'no-style-files')
    def provider(ep,key,text,refs,**kwargs):
        events.append(('provider',key))
        seed=sum(ord(c) for c in key) % 256
        Image.new('RGB',(32,32),(seed,2,3)).save(ep/'art/inbox'/f'{key}.png')
        return {'images':['success'], 'error':'', 'chat':'', 'refused':False, 'limit':False}
    monkeypatch.setitem(sys.modules,'chatgpt_image',SimpleNamespace(draw=provider,recover_pending=lambda *_:None))
    ctx=SimpleNamespace(cfg=SimpleNamespace(studio_dir=tmp_path/'_studio'),dir=tmp_path,stage={'id':'art'})
    if frozen:
        with pytest.raises(Hold,match='bulk art was not started'):
            stage.art(ctx)
        assert ('provider','A8') not in events
    else:
        stage.art(ctx)
        assert pilot.valid_pass(tmp_path,script)
        assert next(i for i,e in enumerate(events) if e[0]=='screen') < events.index(('provider','A8'))


def test_animate_keeps_tail_pilot_clip_even_when_persistent_budget_is_used(tmp_path, monkeypatch):
    script, scenes, events, draw, generate = mock_work(tmp_path, monkeypatch)
    stage._lib()
    pilot.screen(tmp_path,script,scenes,clip_budget=3,draw=draw,generate=generate,progress=lambda _:None)
    write_json(tmp_path/'animation-test/factory_attempts.json',['A1','A3','A6'])
    monkeypatch.setattr(stage,'_budget',lambda _: {'images':15,'clips':3})
    monkeypatch.setitem(sys.modules,'motion25d',SimpleNamespace(layers=lambda *a: (None,None,None,None)))
    monkeypatch.setitem(sys.modules,'codex_animate',SimpleNamespace(
        animate=lambda *a,**kw: pytest.fail('must not use quota again')))
    stage.animate(SimpleNamespace(cfg=SimpleNamespace(studio_dir=tmp_path/'_studio'),dir=tmp_path,stage={'id':'animate'}))
    assert set(read_json(tmp_path/'animation.json')['clips'])=={'A1','A3','A6'}


def test_production_reuses_exact_screened_opening_voice_and_detects_drift(tmp_path, monkeypatch):
    script, scenes, _, draw, generate = mock_work(tmp_path,monkeypatch)
    stage._lib()
    pilot.screen(tmp_path,script,scenes,clip_budget=3,draw=draw,generate=generate,progress=lambda _:None)
    assert not pilot.voice_matches(tmp_path,script)
    assert pilot.copy_voice(tmp_path,script)==('c1',)
    assert pilot.voice_matches(tmp_path,script)
    (tmp_path/'narration/c1/words.json').write_text('changed timing')
    assert not pilot.voice_matches(tmp_path,script)
    assert pilot.copy_voice(tmp_path,script)==('c1',)
    assert pilot.voice_matches(tmp_path,script)
    assert pilot.copy_voice(tmp_path,{'chapters':[]})==()


def test_incomplete_evidence_manifest_cannot_qualify(tmp_path, monkeypatch):
    script, scenes, _, draw, generate = mock_work(tmp_path,monkeypatch)
    stage._lib()
    pilot.screen(tmp_path,script,scenes,clip_budget=3,draw=draw,generate=generate,progress=lambda _:None)
    report = read_json(tmp_path/pilot.REPORT)
    del report['inputs']['animation-test/mp4/A6.mp4']
    write_json(tmp_path/pilot.REPORT,report)
    assert not pilot.valid_pass(tmp_path,script)


def test_opening_starts_at_zero_even_when_first_word_is_unmeasured(tmp_path):
    script, scenes, words = fixture(tmp_path)
    chapter = script['chapters'][0]
    chapter.update(measured_cues=True, min_opening_shots=7)
    for word in words[1:]:
        word['measured'] = True

    stage._lib()
    _, timeline, _ = pilot._timeline(chapter, words, 42.1, scenes)
    assert timeline[0][:2] == ('A1', 0.0)

    del words[10]['measured']
    with pytest.raises(ValueError, match='A2: cue is unmeasured'):
        pilot._timeline(chapter, words, 42.1, scenes)


def test_opening_cut_repair_rechecks_the_same_quality_limits(tmp_path):
    script, scenes, words = fixture(tmp_path)
    chapter = script['chapters'][0]
    chapter.update(measured_cues=True, min_opening_shots=7, max_shot_seconds=4.25)
    for word in words:
        word['measured'] = True
    words[49]['start'] = 19.8
    words[50]['start'] += .35

    stage._lib()
    with pytest.raises(ValueError, match='shot A5'):
        pilot._timeline(chapter, words, 42.1, scenes)

    revised, (end, shots, actions), key = pilot._repair_opening_cut(chapter, words, 42.1, scenes)
    assert key == 'A6'
    assert revised['text'] == chapter['text']
    assert revised['art'] == chapter['art']
    assert end == 25.1
    assert all(stop - start <= 4.25 for _, start, stop in shots)
    assert [a[0] for a in actions] == ['A1', 'A6', 'A3']

    words[49].pop('measured')
    assert pilot._repair_opening_cut(chapter, words, 42.1, scenes) is None


def test_parallel_opening_hold_names_every_missing_picture_and_its_reason(tmp_path, monkeypatch):
    script, scenes, events, draw, generate = mock_work(tmp_path, monkeypatch)
    write_json(tmp_path/'art_receipts.json', {'pictures': {
        'A2': {'ok': False, 'why': 'ChatGPT attachment menu is unavailable; no picture request was sent'},
        'A4': {'ok': False, 'why': 'ChatGPT was not ready: an old unsent prompt stayed in the composer'}}})

    def draw_many(keys):
        for key in keys:
            if key not in ('A2', 'A4'):
                draw(key)

    stage._lib()
    with pytest.raises(Hold) as held:
        pilot.screen(tmp_path, script, scenes, clip_budget=3, draw=draw, generate=generate,
                     progress=lambda _: None, draw_many=draw_many)
    message = str(held.value)
    assert 'opening artwork A2, A4 is missing' in message
    assert 'A2: ChatGPT attachment menu is unavailable' in message and 'A4: ChatGPT was not ready' in message
    assert read_json(tmp_path/pilot.REPORT)['missing'] == ['A2', 'A4']
    assert not any(event[0] in ('animate', 'screen') for event in events)


def test_local_stand_in_from_the_generator_passes_the_gate_and_is_marked(tmp_path, monkeypatch):
    """Owner rule: when Codex makes no clip, the generator returns a local 2.5D move with a note; the pilot keeps it."""
    script, scenes, events, draw, codex_ok = mock_work(tmp_path, monkeypatch, frozen='A6')

    def generate(key, brief):
        path, _ = codex_ok(key, brief)
        return path, ('local 2.5D move (Codex: GIF output is not enabled)' if key == 'A6' else '')

    stage._lib()
    pilot.screen(tmp_path, script, scenes, clip_budget=3, draw=draw, generate=generate, progress=lambda _: None)
    rec = read_json(tmp_path/pilot.REPORT)
    assert rec['status'] == 'pass' and 'A6' in rec['approved_action_keys']
    assert rec['motion']['A6']['local'] and 'Codex' in rec['motion']['A6']['reason']
    assert not rec['motion']['A1'].get('local')
