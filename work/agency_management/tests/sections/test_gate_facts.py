import json

import pytest

from sections.base import CheckContext
from sections.facts.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    put(tmp_path,'job.json',{'script':'word '*100})
    put(tmp_path,'pro_job.json',{'script':'word '*100})
    put(tmp_path,'factcheck.json',{'script':'word '*100,'claims':[{'label':'FACT','verified':True,'source':'https://example.com','claim':'test'}]})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder, stage='factcheck'))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('factcheck.json', {'claims': {}}, 'error', 'claim list'), ('factcheck.json', {'claims': [[]]}, 'error', 'incomplete'), ('factcheck.json', {'claims': [{'label': 'FACT', 'verified': False, 'source': 'https://example.com', 'claim': 'test'}]}, 'hold', 'not verified'), ('factcheck.json', {'claims': [{'label': 'FACT', 'verified': 'yes', 'source': 'https://example.com', 'claim': 'test'}]}, 'hold', 'not verified'), ('factcheck.json', {'claims': [{'label': 'FACT', 'verified': True, 'source': 'http://[', 'claim': 'test'}]}, 'warning', 'no web source'), ('factcheck.json', {'claims': []}, 'warning', 'no recorded claims'), ('pro_job.json', {'script': 'different'}, 'error', 'differs')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder, stage='factcheck'))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

def test_missing_corrected(folder):
    (folder/'pro_job.json').unlink()
    assert not gate(CheckContext(folder,stage='factcheck')).ok
