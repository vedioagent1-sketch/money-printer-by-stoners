from pathlib import Path
import pytest
from PIL import Image

from sections.ui import context, production_floor as pf, router
from sections.ui.http import HttpError
from studio.state import write_json


def test_floor_artwork_and_current_render(tmp_path, monkeypatch):
    ws = context.Workspace(tmp_path/'config', 'test', tmp_path, tmp_path/'TikTok', True)
    monkeypatch.setattr(context, 'current', lambda: ws)
    folder = ws.daily/'2026-12-03'/'L20261203_1'
    inbox = folder/'art/inbox'
    inbox.mkdir(parents=True)
    Image.new('RGB',(64,40),'purple').save(inbox/'A1.png')
    Image.new('RGB',(64,40),'blue').save(inbox/'A2.png')
    write_json(folder/'art_receipts.json', {'pictures': {'A1':{'ok':True},'A2':{'ok':False}}})
    write_json(folder/'state.json', {'title':'Sample','status':'running','pipeline':[{'id':'render'}],
                                    'stages':{'render':{'status':'running','started':'T2'}}})
    report=folder/'reports/render_progress.json'
    write_json(report, {'phase':'shots','started':'T1','done':9,'total':10})
    job=pf.snapshot('L20261203_1')['job']
    assert job['render']['active'] and job['render']['done'] is None
    assert job['artwork_total']==1 and job['artwork'][0]['key']=='A1'
    assert 'job=daily%2F2026-12-03%2FL20261203_1' in job['artwork'][0]['url']
    assert str(tmp_path) not in str(job)
    write_json(report, {'phase':'shots','started':'T2','done':2,'total':10,'shot':3,'layout':'long'})
    assert pf.snapshot('daily/2026-12-03/L20261203_1')['job']['render']['done']==2
    assert pf.image('L20261203_1','A1').startswith(bytes((255, 216)))
    ext=tmp_path/'outside.png'
    Image.new('RGB',(64,40),'white').save(ext)
    (inbox/'link.png').symlink_to(ext)
    if (inbox/'link.png').is_symlink():
        with pytest.raises(HttpError) as error:
            pf.image('L20261203_1','link')
        assert error.value.status==404
    with pytest.raises(HttpError):
        pf.image('L20261203_1','../outside')
    assert router.find('GET','/api/v2/production-floor').access=='api'
    assert router.find('GET','/api/v2/production-floor/image').access=='media'
    assert router.find('POST','/api/v2/production-floor') is None


def test_render_events_advance_only_after_shot_worker_returns(tmp_path, monkeypatch):
    from sections.platform.paths import add_comic_lib
    add_comic_lib()
    import ffrender
    seq=[]
    def mocked(shot,layout,tmp,i):
        seq.append(('encode',i))
        return Path(tmp)/f'{i}.mp4'
    monkeypatch.setattr(ffrender,'shot_clip',mocked)
    monkeypatch.setattr(ffrender,'run',lambda _:None)
    monkeypatch.setattr(ffrender,'ass',lambda *a:None)
    monkeypatch.setattr(ffrender,'_fonts_dir',lambda:tmp_path)
    ffrender.render({'layout':'long','out':str(tmp_path/'out.mp4'),'narration':'n.wav',
                     'words':[],'shots':[{'start':0,'end':1},{'start':1,'end':2}]},
                    progress=lambda e:seq.append((e['phase'],e['done'])))
    assert seq==[('shots',0),('encode',0),('shots',1),('shots',1),('encode',1),('shots',2),
                ('joining',2),('soundtrack',2),('muxing',2),('complete',2)]


def test_floor_reports_current_script_and_hides_previous_remake_art(tmp_path, monkeypatch):
    ws = context.Workspace(tmp_path/'config', 'test', tmp_path, tmp_path/'TikTok', True)
    monkeypatch.setattr(context, 'current', lambda: ws)
    folder = ws.daily/'2026-12-02'/'L20261202_1'
    inbox = folder/'art/inbox'
    inbox.mkdir(parents=True)
    Image.new('RGB', (64, 40), 'purple').save(inbox/'A1.png')
    write_json(folder/'state.json', {'title':'Doom', 'status':'running', 'owner_remake': True,
                                     'pipeline':[{'id':'script'}, {'id':'review'}],
                                     'stages':{'script': {'status':'running', 'started':'2026-12-04T01:00:00'},
                                               'review': {'status':'pending'}}})
    write_json(folder/'creative_qc.json', {'score': {'decision':'HOLD', 'total':71}})
    report = folder/'reports/progress.json'
    write_json(report, {'stage':'script','note':'Old note','at':'2026-12-03T01:00:00'})
    job = pf.snapshot('L20261202_1')['job']
    assert job['stage'] == 'script' and job['stage_note'] == ''
    assert job['artwork'] == [] and job['review']['message'] == ''
    write_json(report, {'stage':'script','note':'Writing the new script','at':'2026-12-04T01:00:01'})
    assert pf.snapshot('L20261202_1')['job']['stage_note'] == 'Writing the new script'


def test_timeline_shows_holds_self_repairs_and_fixes_newest_first(tmp_path):
    import json
    (tmp_path / 'reports').mkdir()
    (tmp_path / 'art').mkdir()
    (tmp_path / 'interventions.jsonl').write_text('\n'.join(json.dumps(x) for x in [
        {'at': '2026-12-04T09:00:00', 'kind': 'stop', 'by': 'owner (My channel)', 'detail': 'art stopped from My channel'},
        {'at': '2026-12-04T11:39:35+05:00', 'by': 'claude', 'what': 'fixed long pictures; backup /home/me/x/y.py'},
        {'at': '2026-12-04T11:39:36', 'kind': 'retry', 'by': 'operator (command line)', 'detail': 'python -m studio retry'},
    ]) + '\nnot json\n')
    write_json(tmp_path / 'art' / 'reworded.json', {'A72': {'prompt': 'secret', 'why': 'refused', 'at': '2026-12-04T10:00:00'}})
    (tmp_path / 'reports' / 'render.md').write_text('## Error\n- 2026-12-04T11:37:34: HELD: a picture holds 11.1 s\n'
                                                     '- 2026-12-04T11:38:00: stopped by the owner\n')
    tl = pf._timeline(tmp_path)
    assert [x['who'] for x in tl] == ['operator', 'claude', 'factory_check', 'factory_fix', 'owner']
    assert tl[2]['text'] == 'Render stopped: a picture holds 11.1 s'
    assert 'A72' in tl[3]['text'] and 'secret' not in tl[3]['text']
    assert '/home/' not in tl[1]['text'] and tl[4]['text'] == 'Art stopped'
