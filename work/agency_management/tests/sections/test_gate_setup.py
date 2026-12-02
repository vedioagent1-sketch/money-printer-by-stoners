import json

import pytest

from sections.base import CheckContext
from sections.setup.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    put(tmp_path,'channel.json',{'promise':'Learn','series':['a'],'visual_sources':['b'],'shorts_per_day':2,'long_per_week':1})
    put(tmp_path,'test_video.json',{'state':'good','attempt':1,'tries':2,'message':''})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('test_video.json', {'state': []}, 'error', 'state'), ('test_video.json', {'attempt': 3}, 'error', 'attempt count'), ('test_video.json', {'attempt': True}, 'error', 'attempt count'), ('test_video.json', {'state': 'stuck', 'message': ''}, 'error', 'no explanation'), ('channel.json', {'promise': ''}, 'error', 'no promise'), ('channel.json', {'series': []}, 'error', 'no series'), ('channel.json', {'visual_sources': {}}, 'error', 'no visual sources'), ('channel.json', {'shorts_per_day': 9}, 'error', 'allowed range'), ('channel.json', {'long_per_week': -1}, 'error', 'allowed range')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

