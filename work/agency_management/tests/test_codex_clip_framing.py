"""Owner rule: heads are never cut. A Codex clip of any shape is fitted into the video frame, never zoomed and cropped."""
import shutil
import subprocess

import pytest
from PIL import Image

from studio import stages_comic as comic

comic._lib()
import codex_animate  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg is required')


def tall_gif(path, width=400, height=520):
    """A portrait clip like Codex returns: a red 'head' band at the very top and a blue 'feet' band at the bottom."""
    frames = []
    for i in range(4):
        im = Image.new('RGB', (width, height), (90, 90, 90))
        im.paste((255, 0, 0), (0, 0, width, 30))
        im.paste((0, 0, 255), (0, height - 30, width, height))
        im.paste((255, 255, 255), (40 + i * 20, 200, 120 + i * 20, 280))   # something moves
        frames.append(im)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=120, loop=0)


def frame(video, tmp_path):
    png = tmp_path / 'frame.png'
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', '0.1', '-i', str(video), '-frames:v', '1', str(png)],
                   check=True)
    return Image.open(png).convert('RGB')


@pytest.mark.parametrize('mode', ['loop', 'hold'])
def test_portrait_clip_in_landscape_video_keeps_head_and_feet(tmp_path, mode):
    gif, mp4 = tmp_path / 'A8.gif', tmp_path / 'mp4' / 'A8.mp4'
    tall_gif(gif)
    codex_animate.to_mp4(gif, mp4, mode, 1620, 1080)
    im = frame(mp4, tmp_path)
    assert im.size == (1620, 1080)
    column = [im.getpixel((810, y)) for y in range(1080)]
    red = [y for y, (r, g, b) in enumerate(column) if r > 180 and g < 90 and b < 90]
    blue = [y for y, (r, g, b) in enumerate(column) if b > 180 and r < 90 and g < 90]
    assert red and red[0] < 60, 'the head band at the top of the clip was cropped away'
    assert blue and blue[-1] > 1020, 'the feet band at the bottom of the clip was cropped away'


def test_landscape_request_tells_codex_to_keep_the_full_frame(tmp_path, monkeypatch):
    seen = {}

    def run(cmd, input, **_):
        seen['prompt'] = input
        raise OSError('no codex in tests')

    monkeypatch.setattr(codex_animate.subprocess, 'run', run)
    (tmp_path / 'art' / 'inbox').mkdir(parents=True)
    codex_animate.animate(tmp_path, 'A8', 'Reed steps into the aisle', 'hold', landscape=True)
    assert 'LANDSCAPE' in seen['prompt'] and 'every head' in seen['prompt']
