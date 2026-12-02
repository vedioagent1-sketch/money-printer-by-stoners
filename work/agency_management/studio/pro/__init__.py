"""Pro editing add-on (practice runs first). Plugs into the existing editor at render time; live files stay untouched.

1 hook-first opening      hook.py + board.py   (2-6 word hook, title first, no dead air, first cut ~1.2 s)
2 right picture/sentence  plan.py + visuals.py + match.py (beat sheet, per-sentence search, SigLIP2 ranking)
3 face-aware camera       faces.py + ../camera.py (YuNet film faces, anime faces, subject mask fallback)
4 mood music + SFX        audio.py (mood library, no-repeat rotation, made-here SFX, ducking)
5 variety + fact tagging  variety.py + factcheck.py
render.py runs make_video with these plugged in.
"""
from pathlib import Path

from ..config import PROJECT

MODELS = PROJECT / 'work' / 'comic_pipeline' / 'models'
