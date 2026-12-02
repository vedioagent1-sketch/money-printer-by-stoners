import json

import pytest

from sections.base import CheckContext
from sections.review.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    (tmp_path/'video.mp4').write_bytes(b'video')
    put(tmp_path,'storyboard.json',{})
    put(tmp_path,'job.json',{'format':'short'})
    put(tmp_path,'qc.json',{'pass':True,'video_sha256':'a'*64})
    put(tmp_path,'upload.json',{'ready':True})
    put(tmp_path,'media_probe.json',{'video_sha256':'a'*64})
    put(tmp_path,'review.json',[{'defects':[],'opening_ok':True,'video_sha256':'a'*64}])
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder, stage='review'))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('qc.json', {'pass': 1}, 'error', 'QC failed'), ('upload.json', {'ready': False}, 'error', 'QC failed'), ('qc.json', {'video_sha256': 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'}, 'error', 'older render'), ('qc.json', {'video_sha256': None}, 'warning', 'fingerprint')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder, stage='review'))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

@pytest.mark.parametrize('change,severity,message', [({'video_sha256':'b'*64},'error','older render'),({'video_sha256':None},'warning','fingerprint'),({'defects':{}},'error','defect entries'),({'opening_ok':None},'error','opening decision'),({'opening_ok':False},'hold','rendered opening'),({'defects':[{'severity':'high'}]*2},'hold','serious picture mismatches')])
def test_visual(folder,change,severity,message):
    rounds=json.loads((folder/'review.json').read_text())
    rounds[-1].update(change)
    put(folder,'review.json',rounds)
    result=gate(CheckContext(folder,stage='review'))
    assert any(p.severity==severity and message in p.what for p in result.problems), result.problems


def test_long_limit(folder):
    put(folder,'job.json',{'format':'long'})
    put(folder,'review.json',[{'video_sha256':'a'*64,'opening_ok':True,'defects':[{'severity':'high'}]*4}])
    assert gate(CheckContext(folder,stage='review')).ok
    put(folder,'review.json',[{'video_sha256':'a'*64,'opening_ok':True,'defects':[{'severity':'high'}]*5}])
    assert not gate(CheckContext(folder,stage='review')).ok


def test_empty_rounds(folder):
    put(folder,'review.json',[])
    assert not gate(CheckContext(folder,stage='review')).ok
