import hashlib
import json
import subprocess
from unittest.mock import patch

import pytest
from sections.edit.probe import write_media_probe


def detail():
    return {'format':{'duration':'1.5','size':'5'},'streams':[{'codec_type':'video','codec_name':'h264','width':1080,'height':1920},{'codec_type':'audio','codec_name':'aac'}]}


def test_probe(tmp_path):
    video=tmp_path/'video.mp4'
    video.write_bytes(b'video')
    with patch('sections.edit.probe.subprocess.run') as run:
        run.return_value.stdout=json.dumps(detail())
        result=write_media_probe(video,'ffprobe')
        assert run.call_args.kwargs['timeout']==15
        assert run.call_args.kwargs['check'] is True
    assert result['video_sha256']==hashlib.sha256(b'video').hexdigest()
    assert result['duration_s']==1.5
    assert json.loads((tmp_path/'media_probe.json').read_text())==result


@pytest.mark.parametrize('payload',[{}, {'format':{'duration':'nan','size':'5'},'streams':[]}, {'format':{'duration':'1','size':'7'},'streams':[]}])
def test_bad_probe(tmp_path,payload):
    video=tmp_path/'video.mp4'
    video.write_bytes(b'video')
    with patch('sections.edit.probe.subprocess.run') as run:
        run.return_value.stdout=json.dumps(payload)
        with pytest.raises(ValueError):
            write_media_probe(video,'ffprobe')
    assert not (tmp_path/'media_probe.json').exists()


def test_timeout(tmp_path):
    video=tmp_path/'video.mp4'
    video.write_bytes(b'video')
    with patch('sections.edit.probe.subprocess.run',side_effect=subprocess.TimeoutExpired('ffprobe',15)):
        with pytest.raises(subprocess.TimeoutExpired):
            write_media_probe(video,'ffprobe')
    assert not (tmp_path/'media_probe.json').exists()
