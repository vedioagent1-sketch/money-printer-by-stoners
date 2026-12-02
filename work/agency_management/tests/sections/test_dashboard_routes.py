"""Drive the split dashboard with local fixtures and no running engine."""
import datetime as dt
from io import BytesIO
import json
from types import SimpleNamespace

import pytest

import dashboard
from sections.engine import chores
from sections.ui import process_scan, reports, routes_media, routes_orders, routes_state, shared


class LocalRequest(dashboard.H):
    """A request through the real gateway. By default it is the logged-in owner on the dashboard page (session
    cookie, Origin and CSRF token); auth=False sends it without them."""
    def __init__(self, path, *, payload=None, headers=None, auth=True):
        from sections.ui import security
        self.path = path
        base = {'Host': f'127.0.0.1:{shared.PORT}'}
        if auth:
            owner = security.SESSIONS.create()
            base.update({'Cookie': f'{security.COOKIE}={owner.sid}', 'Origin': security.canonical_origin(shared.PORT),
                         'X-CSRF-Token': owner.csrf})
        self.headers = {**base, **(headers or {})}
        raw = json.dumps(payload).encode() if payload is not None else b''
        self.headers['Content-Length'] = str(len(raw))
        self.rfile, self.wfile = BytesIO(raw), BytesIO()
        self.sent = {}
        self.code = None

    def send_response(self, code, message=None):
        self.code = code

    def send_header(self, name, value):
        self.sent[name] = value

    def end_headers(self):
        pass

    def send_error(self, code, message=None, explain=None):
        self.code = code

    def body(self):
        return json.loads(self.wfile.getvalue())


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


@pytest.fixture
def desk(tmp_path, monkeypatch):
    import adb_ui
    now = dt.datetime.now()
    day = str(now.date())
    day_folder = tmp_path/'outputs'/'Daily'/day
    vid = 'S' + day.replace('-', '') + '_1'
    folder = day_folder/vid
    job = {'title':'One good scene #Shorts','script':'A scene opens the video.', 'id':vid, 'format':'short'}
    save(day_folder/'jobs'/f'{vid}.json',job)
    save(folder/'state.json',{'title':job['title'],'pipeline':[{'id':'render','outputs':['video.mp4']}],
                              'stages':{'render':{'status':'running','started':now.isoformat(timespec='seconds')}},
                              'status':'running','kind':'youtube','job':str(day_folder/'jobs'/f'{vid}.json')})
    save(folder/'plan.json',{'beats':[{'text':'A scene opens the video.','must_show':'the exact prop'}]})
    save(folder/'storyboard.json',{'beats':[{'start':0,'sent':0,'mode':'still'}]})
    save(folder/'review.json',[{'opening_ok':False,'defects':[{'shot':1,'note':'Wrong scene','severity':'high'}]}])
    save(folder/'opening.json',{'ok':False,'note':'No scene matches'})
    (folder/'video.mp4').write_bytes(b'0123456789')
    report=folder/'reports'/'render.log'
    report.parent.mkdir(exist_ok=True)
    report.write_text('Rendering fixture\n')
    other='S'+day.replace('-','')+'_2'
    save(tmp_path/'outputs'/'Extra'/day/'jobs'/f'{other}.json',
         {'title':'Second clip','post':False,'script':'A second clip.', 'id':other})
    save(tmp_path/'outputs'/'Extra'/day/other/'upload.json',{'ready':True,'file':str(folder/'video.mp4')})
    save(tmp_path/'outputs'/'TikTok'/'posted.json',
         [{'id':vid+'_DE','title':'German fixture','slot':now.strftime('%Y-%m-%d %H:%M')}])
    log=tmp_path/'events.jsonl'
    event={'event':'render_failed','id':vid,'at':now.isoformat(timespec='seconds'),'error':'Opening mismatch'}
    log.write_text(json.dumps(event)+'\ninvalid line\n')
    perf=tmp_path/'perf.json'
    save(perf,{'rows':[{'title':'Sample #Shorts','v':42,'c':2,'id':vid}]})
    patches={'ROOT':tmp_path,'DAILY':day_folder.parent,'LOG':log,'FIXES':tmp_path/'fixes.jsonl',
             'TT_POSTED':tmp_path/'outputs/TikTok/posted.json','PERF':perf,'CUSTOM_DIR':tmp_path/'outputs/CustomRequests'}
    for module in (reports,process_scan,routes_state,routes_media,routes_orders):
        for name,value in patches.items():
            if hasattr(module,name):
                monkeypatch.setattr(module,name,value)
    monkeypatch.setenv('FACTORY_DATA',str(tmp_path/'outputs'))
    from sections.ui import context
    monkeypatch.setattr(context, '_override', context.for_root(tmp_path/'outputs'))   # the dashboard's data root
    monkeypatch.setattr(adb_ui,'device',lambda:'')
    monkeypatch.setattr(process_scan,'WINDOWS',False)
    monkeypatch.setattr(routes_state,'WINDOWS',False)
    fake_ps=SimpleNamespace(stdout=f'11 01:32 00:04 python -m studio step {folder} render\n'
                                    '12 02:14 00:05 python daily_writer.py\n'
                                    '13 01:55 00:02 python dashboard.py\n'
                                    '14 00:22 00:08 ffmpeg -v quiet\n')
    monkeypatch.setattr(process_scan,'subprocess',SimpleNamespace(run=lambda *a,**k:fake_ps))
    monkeypatch.setattr(process_scan,'_PROC',{'at':0,'rows':[]})
    monkeypatch.setattr(routes_state,'_HEALTH',{'at':0})
    return SimpleNamespace(day=day,vid=vid,folder=folder,root=tmp_path)


def get(path, **headers):
    request=LocalRequest(path,headers=headers)
    request.do_GET()
    return request


def test_dashboard_read_routes_show_live_fixture_reports(desk):
    reports.journal('picture', status='FIXING', problem='Wrong opening')
    state=get('/api/state')
    assert state.code == 200 and state.body()['pipeline'][0]['id']==desk.vid
    assert state.body()['perf'][0]['v']==42
    assert state.body()['extras'][0]['status']=='ready to download'
    active=get('/api/active').body()
    assert any(job['id']==desk.vid for job in active['jobs'])
    assert any('Writing' in job['stage'] for job in active['jobs'])
    assert any(proc['pid']==12 for proc in active['procs'])
    scene=get('/screening/'+desk.vid)
    assert scene.body()['shots'][0]['notes']==['Wrong scene']
    assert get('/flow/'+desk.vid).body()['shots']==1
    assert get('/api/video/'+desk.vid).body()['script']=='A scene opens the video.'
    (desk.folder/'pro_job.json').write_text(json.dumps({'script': 'A checked scene opens the video.'}), encoding='utf-8')
    assert get('/api/video/'+desk.vid).body()['script']=='A checked scene opens the video.'   # after the fact check
    assert get('/api/caps').body()['languages']
    assert get('/classic').code == 404               # the classic page is retired (checkpoint: tag dashboard-classic-checkpoint)
    shell = get('/')                                 # the new app: no inline script, strict policy enforced
    assert b'<script type="module" src="/static/js/app.js">' in shell.wfile.getvalue()
    assert get('/unknown').code == 404               # unknown paths are refused (they used to fall back to the page)
    assert get('/screening/missing').code==404


def test_dashboard_serves_ranges_and_platform_metadata(desk):
    request=get('/preview/'+desk.vid,Range='bytes=3-5')
    assert request.code==206 and request.wfile.getvalue()==b'345'
    assert request.sent['Content-Range']=='bytes 3-5/10'
    assert get('/preview/'+desk.vid,Range='bytes=99-').code==416
    assert get('/api/platforms').body()['main']=='youtube'
    assert get('/api/writer').body()['today']['have']==1
    onboarding=get('/api/onboarding/quick')
    assert onboarding.code==200 and onboarding.body()['live']['on'] is False


def test_dashboard_order_route_saves_only_a_manual_request(desk):
    path='/api/extra'
    unauth=LocalRequest(path,payload={'topic':'Historical outfit'})
    unauth.do_POST()
    assert unauth.code==403
    invalid=LocalRequest(path,payload={'topic':'x'},headers={'X-Dashboard':'1'})
    invalid.do_POST()
    assert invalid.code==400
    manual=LocalRequest(path,payload={'topic':'Historical outfit','production':'source','language':'de',
                                      'mode':'download','request_id':'example-request'},
                        headers={'X-Dashboard':'1'})
    manual.do_POST()
    assert manual.code==200 and 'manual production' in manual.body()['msg']
    duplicate=LocalRequest(path,payload={'topic':'Historical outfit','request_id':'example-request'},headers={'X-Dashboard':'1'})
    duplicate.do_POST()
    assert 'already received' in duplicate.body()['msg']


def test_retired_engine_report_keeps_existing_video_files(desk,monkeypatch):
    from studio import config
    cfg=config.load()
    chores.daily_report(cfg)
    report=cfg.root/'Daily_Report.md'
    assert report.exists() and desk.vid in report.read_text()
    assert (desk.folder/'video.mp4').read_bytes()==b'0123456789'
    chores.daily_report(cfg)
    called=[]
    def unavailable(*a,**k):
        raise OSError('offline')
    monkeypatch.setattr(chores.socket,'create_connection',unavailable)
    monkeypatch.setattr(chores.subprocess,'Popen',lambda args,**kwargs:called.append((args,kwargs)))
    chores.dashboard_tick(cfg)
    assert called[0][0][-1].endswith('dashboard.py')
    assert called[0][1]['env']['FACTORY_DATA']==str(cfg.root)


@pytest.mark.parametrize('host', ['evil.example:8765', '', f'localhost:{shared.PORT + 1}', 'localhost.evil.example'])
def test_requests_for_another_host_are_refused(host):
    read = LocalRequest('/api/platforms', headers={'Host': host})
    read.do_GET()
    change = LocalRequest('/api/platforms', payload={'youtube': {'post': True}}, headers={'Host': host, 'X-Dashboard': '1'})
    change.do_POST()
    for request in (read, change):
        assert request.code == 403 and request.wfile.getvalue() == b''


def test_local_addresses_are_served_on_one_canonical_origin():
    request = LocalRequest('/api/platforms', headers={'Host': f'127.0.0.1:{shared.PORT}'})
    request.do_GET()
    assert request.code == 200
    for name in ('localhost', '[::1]'):                     # the session cookie belongs to 127.0.0.1: go there first
        request = LocalRequest('/api/platforms?x=1', headers={'Host': f'{name}:{shared.PORT}'})
        request.do_GET()
        assert request.code == 308 and request.sent['Location'] == f'http://127.0.0.1:{shared.PORT}/api/platforms?x=1'


def test_owner_approves_a_waiting_video_from_the_dashboard(desk):
    import hashlib
    from studio import preflight
    save(desk.folder/'state.json', {'status':'waiting','stages':{'upload':{'status':'waiting',
         'wait_reason':'waiting for your approval of this exact video on YouTube - it passed every check'}}})
    detail = get('/api/video/'+desk.vid).body()
    assert detail['approval']['platform'] == 'youtube' and detail['approval']['waiting']
    assert any('waiting for your approval' in r for r in detail['approval']['reasons'])
    refused = LocalRequest('/api/approve', payload={'id':desk.vid})                  # no X-Dashboard header
    refused.do_POST()
    assert refused.code == 403 and not (desk.folder/preflight.APPROVAL).exists()
    for bad in ('../../etc', 'S2026', ''):
        wrong = LocalRequest('/api/approve', payload={'id':bad}, headers={'X-Dashboard':'1'})
        wrong.do_POST()
        assert wrong.code == 400
    ok = LocalRequest('/api/approve', payload={'id':desk.vid}, headers={'X-Dashboard':'1'})
    ok.do_POST()
    assert ok.code == 200 and ok.body()['ok']
    saved = json.loads((desk.folder/preflight.APPROVAL).read_text())
    assert saved['youtube']['decision'] == 'approved'
    assert saved['youtube']['video_sha256'] == hashlib.sha256(b'0123456789').hexdigest()
    assert preflight.approved(desk.folder, 'youtube') and not preflight.approved(desk.folder, 'tiktok')
