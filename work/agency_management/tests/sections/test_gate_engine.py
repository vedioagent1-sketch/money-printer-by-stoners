import json

import pytest

from sections.base import CheckContext
from sections.engine.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    put(tmp_path,'job.json',{'id':'one'})
    put(tmp_path,'state.json',{'status':'done','pipeline':[{'id':'write'}],'stages':{'write':{'status':'done','attempts':1}}})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('state.json', {'status': []}, 'error', 'engine status'), ('state.json', {'pipeline': {}}, 'error', 'stage records'), ('state.json', {'pipeline': [{'id': []}]}, 'error', 'matching stage'), ('state.json', {'pipeline': [{'id': 'unknown'}]}, 'error', 'matching stage'), ('state.json', {'stages': {'write': []}}, 'error', 'not readable'), ('state.json', {'stages': {'write': {'status': 'pending', 'attempts': 0}}}, 'error', 'unfinished stages'), ('state.json', {'status': 'running', 'stages': {'write': {'status': 'running', 'attempts': 1}}}, 'warning', 'process ID'), ('state.json', {'status': 'failed', 'stages': {'write': {'status': 'failed', 'attempts': 1}}}, 'warning', 'no reason'), ('state.json', {'stages': {'write': {'status': 'done', 'attempts': True}}}, 'warning', 'attempt count')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

