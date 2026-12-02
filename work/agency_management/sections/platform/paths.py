"""Import legacy media helpers from the package shipped with this installation."""
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[4]
AGENCY = PROJECT / 'work/agency_management'
HELPERS = next((p / 'helpers' for p in sorted((PROJECT / 'plugins').iterdir()) if (p / 'helpers/make_video.py').exists()),
               PROJECT / 'plugins/video-factory/helpers')


def add_comic_lib() -> None:
    """work/comic/lib (the comic production line's tools: picture, animation, voice and render helpers)."""
    path = str(AGENCY.parent / 'comic' / 'lib')
    if path not in sys.path:
        sys.path.insert(0, path)


def add_import_paths() -> None:
    for folder in (AGENCY, HELPERS):
        path = str(folder)
        if path not in sys.path:
            sys.path.insert(0, path)
