"""Worker entry point: python -m studio.step <video_dir> <stage_id>  (started by the runner, not by hand)."""
import os
import sys
from pathlib import Path

from . import config, workers
from .state import Video


def main(argv):
    video = Video(Path(argv[0]))
    sid = argv[1]
    cfg = config.load(os.environ.get('STUDIO_CONFIG'), base=os.environ.get('STUDIO_BASE') or None)
    stage = next(s for s in video.load()['pipeline'] if s['id'] == sid)
    res = workers.run_step(cfg, video, stage, os.environ.get('STUDIO_LAST_ERROR') or None)
    workers.write_result(video, sid, res)
    print(res, flush=True)


if __name__ == '__main__':
    main(sys.argv[1:])
