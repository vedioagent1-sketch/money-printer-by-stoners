"""Dashboard shared."""


import html
import json
import os
import subprocess
from pathlib import Path
from platform_paths import tool
from platform_paths import bundled_ffmpeg


from typing import Any


HERE = Path(__file__).resolve().parents[2]


ROOT = HERE.parents[1]          # the repository; data folders come from sections/ui/context.py


LOG = HERE / 'Factory_Log.jsonl'


PERF = HERE / 'perf_snapshot.json'


FF = tool('ffmpeg', bundled_ffmpeg('ffmpeg'))


PORT = int(os.environ.get('DASHBOARD_PORT', 8765))   # a second checkout (dev / demo) can run beside production


E = html.escape


HIDDEN_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def jload(p: Any, default: Any = None) -> Any:
    try:
        return json.loads(Path(p).read_text(encoding='utf-8-sig'))
    except Exception:
        return default
