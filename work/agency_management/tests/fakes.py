"""Fake workers (like napstar-420's fake-codex): stage steps whose behaviour a test controls through fake.json
in the video folder. They run in real worker processes, so the runner is tested end to end."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from studio.limits import LimitError, parse_reset
from studio.resources import Wait


def _ctl(ctx):
    f = ctx.dir / 'fake.json'
    return json.loads(f.read_text()) if f.exists() else {}


def _count(ctx, key):
    f = ctx.dir / f'count_{key}.txt'
    n = int(f.read_text()) + 1 if f.exists() else 1
    f.write_text(str(n))
    return n


def _write_outputs(ctx):
    for o in ctx.stage.get('outputs', []):
        p = ctx.dir / o
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('x')


def step(ctx):
    """Generic fake step. fake.json: {"<stage>": {"mode": ..., ...}}"""
    sid = ctx.stage['id']
    c = _ctl(ctx).get(sid, {})
    n = _count(ctx, sid)
    (ctx.dir / f'last_error_{sid}.txt').write_text(ctx.last_error or '')
    mode = c.get('mode', 'ok')
    if mode == 'fail_times' and n <= c.get('times', 1):
        raise RuntimeError(f"{c.get('error', 'boom')} (call {n})")
    if mode == 'fail':
        raise RuntimeError(c.get('error', 'boom'))
    if mode == 'wait_until_file' and not (ctx.dir / c['file']).exists():
        raise Wait(c.get('reason', 'phone not connected'))
    if mode == 'error_text_until_file' and not (ctx.dir / c['file']).exists():
        raise RuntimeError(c['text'])              # an old script's error that means "resource missing"
    if mode == 'limit':
        raise LimitError('codex', 'limit', parse_reset(c['text']))
    if mode == 'sleep':
        time.sleep(c.get('seconds', 60))
    if mode == 'spawn_child':                      # a child that would outlive a plain kill (ffmpeg under make_video)
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
        (ctx.dir / 'child.pid').write_text(str(child.pid))
        (ctx.dir / 'me.pid').write_text(str(os.getpid()))
        time.sleep(120)
    if mode == 'hold':
        from studio.stages import Hold
        raise Hold(c.get('reason', 'quality hold'))
    if mode == 'network_until_file' and not (ctx.dir / c['file']).exists():
        import urllib.error
        raise urllib.error.URLError('[Errno -3] Temporary failure in name resolution')
    if mode == 'no_outputs':
        return 'forgot outputs'
    _write_outputs(ctx)
    return f'{sid} ok (call {n})'


def check_flag(ctx):
    ok = (ctx.dir / 'check_ok').exists()
    return ok, '' if ok else 'QC failed: fake check'
