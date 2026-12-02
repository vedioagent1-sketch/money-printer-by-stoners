"""Compatibility entry points for the shared caption styles."""
from sections.platform.paths import add_import_paths

add_import_paths()
from captions import ass_color as ass_color, pro_caption_file as caption_file, stamp as cv_stamp  # noqa: E402
