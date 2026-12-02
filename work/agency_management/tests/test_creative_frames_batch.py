"""creative_review_v2.Frames: long episodes need more evidence frames than one ffmpeg select expression can hold."""
import shutil
import subprocess

import pytest

from studio.pro import creative_review_v2 as crv


@pytest.mark.skipif(shutil.which('ffmpeg') is None, reason='needs ffmpeg')
def test_more_frames_than_one_select_expression_holds(tmp_path):
    video = tmp_path / 'v.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=s=64x64:r=30', '-frames:v', '400',
                    '-pix_fmt', 'yuv420p', str(video)], check=True)
    frames = crv.Frames(video, 30)
    outs = [frames(n / 30, tmp_path / 'out' / f'{n:04d}.png') for n in range(0, 400, 3)]      # 134 requests
    assert len(outs) > crv.SELECT_BATCH + 40
    frames.extract(400)
    assert all(o.exists() and o.stat().st_size > 0 for o in outs)
    assert not (tmp_path / 'out' / '_pass').exists()
