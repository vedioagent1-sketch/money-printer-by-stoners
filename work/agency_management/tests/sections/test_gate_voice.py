import json
import struct

import pytest

from sections.base import CheckContext
from sections.voice.checks import gate


def make_wav(seconds=2, tag=1, channels=1, rate=24000):
    bits = 16 if tag == 1 else 32
    align = channels * bits // 8
    data = bytes(int(seconds * rate) * align)
    fmt = struct.pack('<HHIIHH', tag, channels, rate, rate * align, align, bits)
    body = b'WAVEfmt ' + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(data)) + data
    return b'RIFF' + struct.pack('<I', len(body)) + body


@pytest.fixture
def folder(tmp_path):
    (tmp_path/'pro_job.json').write_text(json.dumps({'format':'short','script':'word '*5}))
    return tmp_path


@pytest.mark.parametrize('tag',[1,3])
def test_pass(folder,tag):
    (folder/'narration.wav').write_bytes(make_wav(tag=tag))
    assert gate(CheckContext(folder,stage='voice')).status == 'passed'


@pytest.mark.parametrize('data',[b'bad',make_wav()[:-1],make_wav(seconds=0),make_wav(tag=7)])
def test_bad_wav(folder,data):
    (folder/'narration.wav').write_bytes(data)
    assert not gate(CheckContext(folder,stage='voice')).ok


@pytest.mark.parametrize('seconds,channels,level,message',[(.5,1,'error','one second'),(181,1,'hold','180 seconds'),(10,1,'warning','too fast or too slow'),(2,3,'warning','more than two')])
def test_rules(folder,seconds,channels,level,message):
    (folder/'narration.wav').write_bytes(make_wav(seconds,channels=channels))
    result=gate(CheckContext(folder,stage='voice'))
    assert any(p.severity==level and message in p.what for p in result.problems)


def test_odd_chunk(folder):
    wav=make_wav()
    chunk=b'JUNK'+struct.pack('<I',1)+b'x\0'
    data=wav[:4]+struct.pack('<I',len(wav)-8+len(chunk))+wav[8:12]+chunk+wav[12:]
    (folder/'narration.wav').write_bytes(data)
    assert gate(CheckContext(folder,stage='voice')).ok
