"""Rebuild only the soundtrack of a finished pro video (after a sound change), keeping the picture as it is.

venv python -m studio.pro.remix <video_dir> [<video_dir> ...]
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .. import legacy
from ..state import read_json
from . import audio


def remix(folder):
    folder = Path(folder)
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    sb = read_json(folder / 'storyboard.json')
    total = cv.duration(sb['narration'])
    beats = cv.plan_times(sb['beats'], total)
    tmp = tempfile.mkdtemp(prefix='remix_')
    mix = audio.build_audio(sb, beats, total, tmp, cv.FF)
    video = folder / 'video.mp4'
    out = folder / 'video.remix.mp4'
    subprocess.run([cv.FF, '-v', 'error', '-i', str(video), '-i', mix, '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac',
                    '-b:a', '192k', '-shortest', '-movflags', '+faststart', '-y', str(out)], check=True)
    out.replace(video)
    shutil.rmtree(tmp, ignore_errors=True)
    n = len(audio.events(sb, beats, total))
    print(folder.name, f'{n} sound effects')


if __name__ == '__main__':
    for f in sys.argv[1:]:
        remix(f)
