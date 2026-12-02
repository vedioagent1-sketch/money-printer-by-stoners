import json

import pytest

from sections.base import CheckContext
from sections.pictures.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    put(tmp_path,'plan.json',{'beats':[{}]})
    put(tmp_path,'visuals.json',{'beats':[{'still':'asset.png'}]})
    put(tmp_path,'banned.json',[])
    put(tmp_path,'matchcheck.json',{})
    put(tmp_path,'opening.json',{'ok':True})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder, stage='visuals'))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('visuals.json', {'beats': []}, 'error', 'no shot entries'), ('visuals.json', {'beats': [{}, {}]}, 'error', 'different sentence counts'), ('visuals.json', {'beats': [{}]}, 'error', 'neither')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder, stage='visuals'))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

@pytest.mark.parametrize('key',['still','still2','clip'])
def test_banned(folder,key):
    put(folder,'visuals.json',{'beats':[{key:'./asset.png'}]})
    put(folder,'banned.json',['asset.png'])
    assert any(p.severity=='hold' for p in gate(CheckContext(folder,stage='visuals')).problems)


def test_bad_matchcheck(folder):
    put(folder,'matchcheck.json',[])
    assert not gate(CheckContext(folder,stage='visuals')).ok


def test_opening(folder):
    put(folder,'opening.json',{'ok':False})
    assert any(p.severity=='hold' for p in gate(CheckContext(folder,stage='opening')).problems)
    put(folder,'opening.json',{})
    assert not gate(CheckContext(folder,stage='opening')).ok
