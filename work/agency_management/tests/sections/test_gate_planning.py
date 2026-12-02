import json

import pytest

from sections.base import CheckContext
from sections.planning.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    put(tmp_path,'pro_job.json',{'script':'Sentence.'})
    put(tmp_path,'plan.json',{'beats':[{'i':1,'still_query':'a','queries':[],'must_show':'a'}]})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder, stage='plan'))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('plan.json', {'beats': []}, 'error', 'no shots'), ('plan.json', {'beats': [None]}, 'error', 'valid entry'), ('plan.json', {'beats': [{'i': True, 'still_query': 'a', 'queries': [], 'must_show': 'a'}]}, 'error', 'sequence number'), ('plan.json', {'beats': [{'i': 1, 'still_query': 'a', 'queries': [], 'must_show': ''}]}, 'error', 'required subject'), ('plan.json', {'beats': [{'i': 1, 'still_query': '', 'queries': [None], 'must_show': 'a'}]}, 'error', 'search query'), ('plan.json', {'beats': [{'i': 1, 'still_query': 'a', 'queries': [], 'must_show': 'a'}, {'i': 2, 'still_query': 'a', 'queries': [], 'must_show': 'a'}]}, 'warning', 'repetitive pictures')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder, stage='plan'))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

def test_variety_runs_checks(folder):
    put(folder,'plan.json',{'beats':[]})
    assert not gate(CheckContext(folder,stage='variety')).ok
