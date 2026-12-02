import json

import pytest

from sections.base import CheckContext
from sections.platform.checks import gate


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    put(tmp_path,'settings.json',{'ffmpeg':'ffmpeg','ffprobe':'ffprobe','font':'font.ttf','pixabay_key':'fake_key_123456789','pexels_key':'fake_key_123456789'})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('settings.json', {'ffmpeg': ''}, 'error', 'ffmpeg'), ('settings.json', {'ffprobe': []}, 'error', 'ffprobe'), ('settings.json', {'font': ''}, 'error', 'font'), ('settings.json', {'workspace': 'path/to/work'}, 'error', 'example value'), ('settings.json', {'pixabay_key': 'not valid secret', 'pexels_key': ''}, 'warning', 'no free stock-picture key')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

def test_key_not_disclosed(folder):
    secret='not valid secret'
    record=json.loads((folder/'settings.json').read_text())
    record['pixabay_key']=secret
    put(folder,'settings.json',record)
    result=gate(CheckContext(folder))
    assert secret not in repr(result.as_dict())


def test_one_stock_key_is_enough(folder):
    record = json.loads((folder / 'settings.json').read_text(encoding='utf-8-sig'))
    del record['pexels_key']
    put(folder, 'settings.json', record)
    assert gate(CheckContext(folder, stage='setup')).status == 'passed'
    del record['pixabay_key']
    put(folder, 'settings.json', record)
    assert [p.what for p in gate(CheckContext(folder, stage='setup')).problems] == ['No free stock-picture key: everyday pictures become text cards']
