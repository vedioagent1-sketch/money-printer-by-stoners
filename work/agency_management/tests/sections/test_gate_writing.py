import json

import pytest

from sections.base import CheckContext
from sections.writing.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    put(tmp_path, 'channel.json', {'name':'test'})
    put(tmp_path, 'job.json', {'script':'word '*100,'format':'short','title':'A title','hook_text':'Hook','tags':['test'],'pilot':False,'post':False})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder, stage='write'))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('job.json', {'script': ''}, 'error', 'script is missing'), ('job.json', {'title': ''}, 'error', 'title is missing'), ('job.json', {'format': ''}, 'error', 'format is missing'), ('job.json', {'format': []}, 'error', 'not short or long'), ('job.json', {'script': 'word word word word word word word word word word word word word word word word word word word '}, 'error', '20 words'), ('job.json', {'script': 'word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word '}, 'warning', 'suggested range'), ('job.json', {'title': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}, 'error', '100 characters'), ('job.json', {'hook_text': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}, 'warning', '60 characters'), ('job.json', {'tags': ['aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa']}, 'warning', '500 characters'), ('job.json', {'tags': [[]]}, 'warning', 'list of words'), ('job.json', {'pilot': True, 'post': True}, 'hold', 'test video'), ('job.json', {'script': 'word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word TODO'}, 'error', 'placeholders'), ('job.json', {'script': 'word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word [NAME]'}, 'error', 'placeholders'), ('job.json', {'script': 'word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word {{foo'}, 'error', 'placeholders'), ('job.json', {'script': 'word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word word as an AI'}, 'error', 'placeholders')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder, stage='write'))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

def test_missing_job(folder):
    # channel.json lives in onboarding/channels/<key>/, not in the job folder, so writing has no job-folder input
    (folder / 'job.json').unlink()
    assert not gate(CheckContext(folder, stage='write', declared_outputs=('job.json',))).ok
    assert not gate(CheckContext(folder, stage='write')).ok
