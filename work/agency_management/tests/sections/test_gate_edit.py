import json

import pytest

from sections.base import CheckContext
from sections.edit.checks import gate
import hashlib


def put(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def folder(tmp_path):
    (tmp_path/'video.mp4').write_bytes(b'video')
    (tmp_path/'narration.wav').write_bytes(b'voice')
    put(tmp_path,'visuals.json',{})
    put(tmp_path,'media_probe.json',{'video_sha256':hashlib.sha256(b'video').hexdigest(),'duration_s':1.0,'size_bytes':5,'width':1080,'height':1920,'streams':[{'codec_type':'video','codec_name':'h264'},{'codec_type':'audio','codec_name':'aac'}]})
    return tmp_path


def test_pass(folder):
    result = gate(CheckContext(folder, stage='render'))
    assert result.ok and result.applicable and not result.problems, result.problems


@pytest.mark.parametrize("name, changes, severity, message", [('media_probe.json', {'duration_s': False}, 'error', 'duration'), ('media_probe.json', {'duration_s': float('nan')}, 'error', 'duration'), ('media_probe.json', {'size_bytes': 0}, 'error', 'size'), ('media_probe.json', {'width': 0}, 'error', 'dimensions'), ('media_probe.json', {'streams': [{'codec_type': []}]}, 'error', 'video stream'), ('media_probe.json', {'streams': [{'codec_type': 'video', 'codec_name': 'h264'}]}, 'error', 'audio stream'), ('media_probe.json', {'video_sha256': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}, 'error', 'older render'), ('media_probe.json', {'video_sha256': []}, 'error', 'fingerprint')])
def test_rules(folder, name, changes, severity, message):
    path = folder / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    put(folder, name, value)
    result = gate(CheckContext(folder, stage='render'))
    assert any(p.severity == severity and message.casefold() in p.what.casefold() for p in result.problems), result.problems
    assert result.ok == (severity == "warning"), result.problems

def test_missing_probe(folder):
    (folder/'media_probe.json').unlink()
    assert not gate(CheckContext(folder,stage='render')).ok
    assert gate(CheckContext(folder)).status=='warning'


def test_modified_video(folder):
    (folder/'video.mp4').write_bytes(b'other')
    assert not gate(CheckContext(folder,stage='render')).ok
