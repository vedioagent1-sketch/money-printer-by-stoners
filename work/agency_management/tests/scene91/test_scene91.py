import copy
import json
import os
from pathlib import Path
import sys

import pytest

if sys.platform != 'linux':
    pytest.skip('experimental worker is Linux only', allow_module_level=True)
from studio.scene91.cache import Cache, key_for
from studio.scene91.compositor import CPU
from studio.scene91.schema import CapabilityFailure, SceneFailure, sample, validate
from studio.scene91.supervisor import Reading, supervise

FIXTURES=Path(__file__).with_name('fixtures')


def load(name='linear'):
    return json.loads((FIXTURES/f'{name}.json').read_bytes())


def test_validator_typed_unsupported_and_cycle():
    with pytest.raises(CapabilityFailure) as fault:
        validate(load('unsupported'))
    assert (fault.value.layer,fault.value.feature)==('child','mask')
    d=load('nested')
    validate(d)
    d['layers'][1]['parent']='child'
    with pytest.raises(SceneFailure,match='cycle'):
        validate(d)


def test_interpolation_masks_compositing_and_parity():
    d=load()
    cpu=CPU()
    a,b,c=[cpu.frame(d,f,(540,960)) for f in (0,10,19)]
    assert a.getpixel((145,500))==(255,191,93)
    assert a.getpixel((205,500))==(36,64,92)
    blended=b.getpixel((230,500))
    assert 180<blended[0]<195 and blended==c.getpixel((230,500))
    assert b.getpixel((2,100))==(36,64,92) and a.getpixel((2,100))==(0,0,0)
    assert sample([[0,0],[10,1]],5,'ease-in')==.25
    assert sample([[0,0],[10,1]],5)==.5
    assert sample([[0,0],[10,1]],9,'hold')==0
    assert sample([[0,0],[10,1]],10,'hold')==1
    d=load('nested')
    sites=[(204,708),(258,715),(45,150),(410,510)]
    small=cpu.frame(d,10,(540,960))
    big=cpu.frame(d,10,(1080,1920))
    assert [small.getpixel(p) for p in sites]==[big.getpixel((2*x,2*y)) for x,y in sites]
    assert (233,66,83) in set(small.getdata())
    assert cpu.frame(d,10,(540,960)).tobytes()==cpu.frame(d,19,(540,960)).tobytes()


@pytest.mark.parametrize(('readings','reason'),[
    ([Reading(95,0,0,0,0)],'overheat'),
    ([Reading(None,0,0,0,0)]*2,'telemetry-loss'),
    ([Reading(64,4*1024**3,0,0,0)],'resource-breach'),
    ([Reading(64,0,300*1024**2,0,0)],'resource-breach'),
    ([Reading(64,0,0,600*1024**2,0)],'resource-breach'),
    ([Reading(90,0,0,0,0)]*10,'sustained-heat'),
    ([Reading(70,0,0,0,0,2),Reading(70,0,0,0,0,4)],'thermal-throttling'),
])
def test_supervisor_fault_stops_child(tmp_path,readings,reason):
    feed=iter(readings)
    ids=[]
    def measure(group,_):
        ids.append(group)
        return next(feed)
    with pytest.raises(RuntimeError,match=reason):
        supervise([sys.executable,'-c','import time; time.sleep(60)'],tmp_path,
                  measure=measure,temperature=lambda:65,interval=.001)
    with pytest.raises(ProcessLookupError):
        os.killpg(ids[0],0)


def test_thermal_admission_is_fail_closed(tmp_path):
    with pytest.raises(RuntimeError,match='admission'):
        supervise(['never-launched'],tmp_path,temperature=lambda:None)
    with pytest.raises(RuntimeError,match='admission'):
        supervise(['never-launched'],tmp_path,temperature=lambda:75)


def test_stale_fence_crash_before_and_after_publish_and_rights(tmp_path):
    now=[0]
    c=Cache(tmp_path,now=lambda:now[0])
    key='a'*64
    validate_clip=lambda p: p.read_bytes()
    rights=lambda: None
    old,staging=c.reserve(key,ttl=1)
    (staging/'scene.mp4').write_bytes(b'partial')
    assert c.adopt(key,rights,validate_clip) is None
    now[0]=2
    new,ready=c.reserve(key)
    with pytest.raises(RuntimeError,match='stale'):
        c.publish(key,old,rights,validate_clip)
    (ready/'scene.mp4').write_bytes(b'complete')
    committed=c.publish(key,new,rights,validate_clip)
    assert Cache(tmp_path).adopt(key,rights,validate_clip)==committed
    def revoked():
        raise PermissionError('rights revoked')
    with pytest.raises(PermissionError):
        c.adopt(key,revoked,validate_clip)
    committed.write_bytes(b'corrupt')
    assert c.adopt(key,rights,validate_clip) is None
    assert len(list(tmp_path.glob(f'{key}.invalid-*')))==1
    c.cancel(key,old)
    assert not staging.exists()


def test_three_scene_keys_target_only_changed_content(tmp_path):
    scenes=[]
    for idx in range(3):
        d=load()
        d['sceneId']=str(idx)
        scenes.append(d)
    before=[key_for(d,'preview','test-engine') for d in scenes]
    altered=copy.deepcopy(scenes)
    altered[1]['layers'][1]['opacity'][0][1]=.8
    after=[key_for(d,'preview','test-engine') for d in altered]
    assert [a==b for a,b in zip(before,after)]==[True,False,True]
    assert key_for(scenes[0],'preview','test-engine',handles=['edge-a'])!=before[0]


def test_production_pipeline_does_not_import_or_register_scene91():
    agency=Path(__file__).resolve().parents[2]
    for path in ('studio/__main__.py','studio/stages_v2.py','studio/pipeline.json'):
        assert 'scene91' not in (agency/path).read_text()
    from studio.scene91.run import render
    with pytest.raises(ValueError,match='isolated'):
        render(FIXTURES/'linear.json','preview',agency)


@pytest.mark.parametrize('after_publication',[False,True])
def test_process_exit_and_cache_recovery(tmp_path,after_publication):
    import subprocess
    key='b'*64
    program='''
import os, sys
from studio.scene91.cache import Cache
c=Cache(sys.argv[1],now=lambda:0)
key='b'*64
token, stage=c.reserve(key,ttl=1)
(stage/'scene.mp4').write_bytes(b'fixture')
if sys.argv[2]=='True':
    c.publish(key,token,lambda:None,lambda p:p.read_bytes())
os._exit(27)
'''
    proc=subprocess.run([sys.executable,'-c',program,str(tmp_path),str(after_publication)])
    assert proc.returncode==27
    c=Cache(tmp_path,now=lambda:2)
    adopted=c.adopt(key,lambda:None,lambda p:p.read_bytes())
    if after_publication:
        assert adopted and adopted.read_bytes()==b'fixture'
    else:
        assert adopted is None
        token,stage=c.reserve(key)
        assert (stage/'scene.mp4').exists() is False
        c.cancel(key,token)


def test_fault_kills_process_group_descendant(tmp_path):
    import time
    marker=tmp_path/'child'
    code=('import subprocess,sys,time,pathlib; '
          'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]); '
          'pathlib.Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(60)')
    def measure(group,_):
        return Reading(96 if marker.exists() else 65,0,0,0,0)
    with pytest.raises(RuntimeError,match='overheat'):
        supervise([sys.executable,'-c',code,str(marker)],tmp_path,measure=measure,
                  temperature=lambda:65,interval=.01,timeout=5)
    pid=marker.read_text()
    deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        node=Path('/proc')/pid/'stat'
        if not node.exists() or node.read_text().rsplit(')',1)[1].split()[0]=='Z':
            break
        time.sleep(.01)
    else:
        pytest.fail('descendant still running after thermal stop')


def test_cooldown_resets_on_warm_sample_and_fails_on_missing_telemetry():
    from studio.scene91.supervisor import cooldown
    now=[0]
    def sleep(seconds):
        now[0]+=seconds
    cooldown(temperature=lambda:80 if now[0]==25 else 65,clock=lambda:now[0],sleep=sleep)
    assert now[0]==56
    with pytest.raises(RuntimeError,match='telemetry'):
        cooldown(temperature=lambda:None,clock=lambda:now[0],sleep=sleep)
