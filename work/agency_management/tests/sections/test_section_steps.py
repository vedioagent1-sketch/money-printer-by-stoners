"""Run section entry points against controlled artifacts and offline service doubles."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from sections.edit import run as edit
from sections.engine.context import Hold
from sections.pictures import run as pictures
from sections.review import run as review
from sections.tiktok import run as tiktok
from sections.voice import run as voice
from sections.writing import run as writing
from studio import legacy
from studio.resources import Wait


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


def context(tmp_path, **job):
    state = {}
    def log(name, text):
        p = tmp_path / 'reports' / name
        p.parent.mkdir(exist_ok=True)
        p.write_text(text, encoding='utf-8')
    return SimpleNamespace(dir=tmp_path, job=lambda: dict(job), st=state, log=log,
                           cfg={'python':'media-python'}, video=SimpleNamespace(update=lambda action: action(state)))


def test_pictures_arrange_named_opening_and_record_unverified_answer(tmp_path, monkeypatch):
    from studio.pro import opening
    ctx = context(tmp_path, pilot=True, script='The film opens on the gauntlet.', images=['shot01_1.jpg', 'shot02_1.jpg'])
    seen = {}
    def check(folder, first, *, extra):
        seen.update(first=first, extra=extra)
        return {'ok':False,'note':'no exact shot shows the gauntlet','thing':'gauntlet'}
    monkeypatch.setattr(opening, 'check', check)
    assert 'OPENING NOT PROVEN' in pictures.opening(ctx)
    assert 'gauntlet' in seen['first'] and seen['extra'] == ['shot01_1.jpg']


def test_review_replaces_bad_picture_and_checks_new_cut(tmp_path, monkeypatch):
    from studio.pro import opening, matchcheck, review as visual_review, visuals
    ctx = context(tmp_path, script='A specific scene opens the film.', format='short')
    fail = {'opening_ok':False, 'defects':[{'shot':1,'file':'mismatch.jpg','mode':'still',
                                           'severity':'high','note':'wrong scene'}]}
    good = {'opening_ok':True,'defects':[]}
    results=iter([fail,good])
    monkeypatch.setattr(visual_review,'review',lambda *_:next(results))
    monkeypatch.setattr(visuals,'build',lambda *args, **kwargs: {'beats':[], 'on_topic':'checked'})
    monkeypatch.setattr(matchcheck,'verify',lambda *_:{'cards':0})
    monkeypatch.setattr(opening,'check',lambda *_:{'ok':True})
    calls=[]
    (tmp_path/'video.mp4').write_bytes(b'first cut')
    def render(c):
        calls.append(c.dir)
        (c.dir/'video.mp4').write_bytes(b'new cut')
        save(c.dir/'qc.json',{'pass': True})
        save(c.dir/'upload.json',{'ready': True})
    monkeypatch.setattr(review,'render_pro',render)
    probed=[]
    monkeypatch.setattr(review,'refresh_media_probe',lambda folder: probed.append((folder/'video.mp4').read_bytes()))
    assert '2 review round(s)' in review.review(ctx)
    assert calls == [tmp_path] and probed == [b'new cut']      # the re-render is measured again for the edit gate
    assert json.loads((tmp_path/'banned.json').read_text()) == ['mismatch.jpg']
    rounds = json.loads((tmp_path/'review.json').read_text())
    assert rounds[-1] == good
    assert [r['video_sha256'] for r in rounds] == [hashlib.sha256(b'first cut').hexdigest(),
                                                  hashlib.sha256(b'new cut').hexdigest()]
    assert (tmp_path/'reports'/'review_details.md').exists()


def test_review_holds_unresolved_mismatches(tmp_path, monkeypatch):
    from studio.pro import review as visual_review
    ctx = context(tmp_path, script='The scene needs these shots.', format='short')
    result = {'opening_ok':True,'defects':[{'shot':i, 'severity':'high','mode':'graphic','note':'unreadable'} for i in (1,2)]}
    (tmp_path/'video.mp4').write_bytes(b'cut')
    monkeypatch.setattr(visual_review,'review',lambda *_:result)
    with pytest.raises(Hold,match='2 serious picture mismatches'):
        review.review(ctx)


def test_voice_keeps_supplied_audio_and_can_render_local(tmp_path, monkeypatch):
    wav=tmp_path/'existing.wav'
    wav.write_bytes(b'existing')
    assert voice.voice(context(tmp_path,narration=str(wav))) == 'uses the recorded narration'
    with pytest.raises(RuntimeError,match='recorded narration missing'):
        voice.voice(context(tmp_path,narration=str(tmp_path/'missing.wav')))
    with pytest.raises(Wait,match='explicitly requested'):
        voice.voice(context(tmp_path,format='long',voice='other'))
    def narrate(job, folder):
        (folder/'narration.wav').write_bytes(b'a'*12500)
    monkeypatch.setattr(legacy,'make_video',lambda:SimpleNamespace(narrate=narrate))
    assert voice.voice(context(tmp_path,format='short')).startswith('narration.wav')


def test_pro_voice_uses_local_audio_then_trims_leading_silence(tmp_path, monkeypatch):
    import comic_video
    ctx=context(tmp_path,script='Local narration only.',format='short')
    def narrate(job, folder):
        (folder/'narration.wav').write_bytes(b'b'*12500)
    monkeypatch.setattr(legacy,'make_video',lambda:SimpleNamespace(narrate=narrate))
    def trim(args, *, check):
        assert 'silenceremove=' in args[args.index('-af') + 1]
        Path(args[-1]).write_bytes(b'trimmed')
    monkeypatch.setattr(voice.subprocess,'run',trim)
    monkeypatch.setattr(comic_video,'duration',lambda path: 2.0 if path.endswith('narration.wav') else 1.8)
    assert '0.20 s silence cut' in voice.voice_pro(ctx)
    assert (tmp_path/'narration.wav').read_bytes() == b'trimmed'


def test_edit_invokes_renderer_and_clears_previous_qc(tmp_path, monkeypatch):
    ctx=context(tmp_path,script='Example.',format='short')
    ctx.cfg=SimpleNamespace(get=lambda k: 'media-python' if k=='python' else None,on=lambda _:False)
    for name in ('qc.json','upload.json'):
        save(tmp_path/name,{'stale':True})
    calls=[]
    def process(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0,stdout='rendered',stderr='')
    monkeypatch.setattr(edit.subprocess,'run',process)
    assert edit.render(ctx)=='rendered'
    assert not (tmp_path/'qc.json').exists()
    assert Path(calls[0][-1]).name.startswith('SHADOW_')
    assert edit.render_pro(ctx)=='rendered' and 'studio.pro.render' in calls[-1]


def test_tiktok_copy_keeps_checked_pictures_and_validates_caption(tmp_path, monkeypatch):
    folder=tmp_path/'DE'
    folder.mkdir()
    src=tmp_path/'day'/'jobs'/'S1.json'
    save(src,{'title':'Title'})
    en=src.parent.parent/src.stem
    save(en/'state.json',{'stages':{'review':{'status':'done'}}})
    save(en/'plan.json',{'mood':'dark','beats':[{'text':'A claim.'}]})
    save(en/'visuals.json',{'beats':[{'still':'verified.jpg'}]})
    ctx=context(folder,script='Eine glaubwürdige Aussage. Eine zweite Aussage.',title='Die alte Geschichte')
    ctx.st['src']=str(src)
    assert '2 German sentences' in tiktok.adopt_english(ctx)
    adapted=json.loads((folder/'visuals.json').read_text())
    assert [shot['still'] for shot in adapted['beats']] == ['verified.jpg','verified.jpg']
    media=folder/'video.mp4'
    media.write_bytes(b'v'*120000)
    save(folder/'upload.json',{'description':'Story #eines #zwei','file':str(media)})
    assert tiktok.package_tiktok(ctx)=='ok'
    save(folder/'upload.json',{'description':'Story #eins #zwei #drei #vier #fünf #sechs','file':str(media)})
    with pytest.raises(RuntimeError,match='max 5'):
        tiktok.package_tiktok(ctx)


def test_writer_validates_job_count_from_channel_plan(tmp_path, monkeypatch):
    import channel_rules
    ctx=context(tmp_path)
    ctx.st['day']='2099-05-04'
    daily=tmp_path/'Daily'
    ctx.cfg=SimpleNamespace(daily=daily, root=tmp_path, get=lambda name, default: default)
    monkeypatch.setattr(channel_rules,'day_plan',lambda *args,**kwargs:SimpleNamespace(count=1))
    def write(day, defer_long):
        save(daily/str(day)/'jobs'/'short.json',{'script':'One short story.'})
    monkeypatch.setattr(legacy,'daily_writer',lambda:SimpleNamespace(main=write))
    assert writing.write_day(ctx)=='1 jobs'


def test_review_refuses_a_video_that_changes_while_it_is_judged(tmp_path, monkeypatch):
    from studio.pro import review as visual_review
    ctx = context(tmp_path, script='The scene needs these shots.', format='short')
    (tmp_path/'video.mp4').write_bytes(b'cut')
    def judge(*_):
        (tmp_path/'video.mp4').write_bytes(b'replaced meanwhile')
        return {'opening_ok':True,'defects':[]}
    monkeypatch.setattr(visual_review,'review',judge)
    with pytest.raises(RuntimeError,match='changed during the visual review'):
        review.review(ctx)
    assert not (tmp_path/'review.json').exists()
