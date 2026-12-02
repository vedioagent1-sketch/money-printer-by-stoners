"""Dashboard process scan."""


import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path
from platform_paths import WINDOWS


from typing import Any


from .shared import HIDDEN_WINDOW
from . import context as ctx


_PROC: dict[str, Any] = {'at': 0, 'rows': []}


def engine_alive() -> Any:
    """True when THIS installation's engine runs. Every engine writes its pid to its own <data>/_studio/runner.lock, so
    a second installation on the same computer (a demo copy, a second channel) is never mistaken for this one."""
    data = ctx.data()
    try:
        pid = int((data / '_studio' / 'runner.lock').read_text().strip())
    except (OSError, ValueError):
        return False
    return any(p.get('pid') == pid and is_engine(p.get('cmd') or '') for p in processes())


def is_engine(cmd: str) -> bool:
    """'python -m studio run' and 'python -m studio --config x.json run' (26 Nov: an engine started with --config was
    shown as stopped while it ran)."""
    import re
    return bool(re.search(r'\bstudio(?:\s+--config\s+\S+)?\s+run\b', cmd))


def _secs(s: Any) -> Any:
    """'[[dd-]hh:]mm:ss[.cc]' (ps etime / time) -> seconds."""
    days, _, rest = s.strip().rpartition('-')
    parts = [float(x) for x in rest.split(':')]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return (int(days) if days else 0) * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]


def ps_unix() -> Any:
    """macOS / Linux: same rows as the Windows query (name, cmd, start, cpu) from `ps`."""
    out = subprocess.run(['ps', '-axo', 'pid=,etime=,time=,command='], capture_output=True, text=True, timeout=10).stdout
    rows, now = [], dt.datetime.now()
    for line in out.splitlines():
        bits = line.split(None, 3)
        if len(bits) < 4:
            continue
        pid, et, cpu, cmd = bits
        exe = Path(cmd.split()[0]).name.lower()
        name = 'python.exe' if exe.startswith('python') else 'ffmpeg.exe' if exe == 'ffmpeg' else 'adb.exe' if exe == 'adb' else None
        if not name:
            continue
        start = (now - dt.timedelta(seconds=_secs(et))).isoformat(timespec='seconds')
        rows.append({'pid': int(pid), 'name': name, 'cmd': cmd, 'start': start, 'cpu': round(_secs(cpu))})
    return rows


_PROGRESS = re.compile(r'^\s*([A-Za-z][\w .-]{1,40}?):\s+(\d{1,3})%\|')
_DOWNLOAD = re.compile(r'\[download\]\s+(\d{1,3}(?:\.\d)?)%')
_NOISE = re.compile(r'^\s*\[ ?(WARN|INFO|DEBUG)|warnings?\.warn|DeprecationWarning|FutureWarning|UserWarning|^\s*deprecate\(|^\s*warnings\.', re.I)
_PROGRESS_NAMES = {'sampling': 'Voice synthesis', 'transcribing': 'Transcribing', 'encoding': 'Encoding'}


def friendly_detail(log: str) -> str:
    """The worker's newest meaningful line in plain words: progress bars and downloads as a percentage, a stage
    result dict as its note, library warnings skipped (pilot 26 Nov: Live work showed raw tqdm bars and Python dicts)."""
    import ast
    lines = [line.strip() for line in log.replace('\r', '\n').splitlines() if line.strip()]
    for line in reversed(lines[-60:]):
        if _NOISE.search(line):
            continue
        bar = _PROGRESS.match(line)        # tqdm redraws with \r: every redraw is its own line here
        if bar:
            name = bar.group(1).strip()
            return f"{_PROGRESS_NAMES.get(name.lower(), name)} {int(bar.group(2))} %"
        d = list(_DOWNLOAD.finditer(line))
        if d:
            return f'Downloading {round(float(d[-1].group(1)))} %'
        if line.startswith('{') and line.endswith('}'):
            try:
                value = ast.literal_eval(line)
            except (ValueError, SyntaxError):
                value = None
            if isinstance(value, dict):
                note = value.get('note') or value.get('error') or ''
                return str(note)[:110] if note else ('done' if value.get('ok') else '')
        return line[:110]
    return ''


def processes() -> Any:
    """Our running programs (python scripts + ffmpeg) with start time and CPU seconds. Cached 5 s."""
    from .reports import stage_name
    import time
    if time.time() - _PROC['at'] < 5:
        return _PROC['rows']
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='ffmpeg.exe' or Name='adb.exe'\" | "
          "% { [pscustomobject]@{pid=$_.ProcessId;name=$_.Name;cmd=$_.CommandLine;"
          "start=$_.CreationDate.ToString('s');cpu=[math]::Round(($_.KernelModeTime+$_.UserModeTime)/1e7)} } | ConvertTo-Json -Compress")
    try:
        if WINDOWS:
            r = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True, timeout=20, creationflags=HIDDEN_WINDOW)
            rows = json.loads(r.stdout or '[]')
            rows = rows if isinstance(rows, list) else [rows]
        else:
            rows = ps_unix()
    except Exception:
        rows = []
    keep = []
    for p in rows:
        cmd = p.get('cmd') or ''
        if 'dashboard.py' in cmd:
            continue
        if p['name'] == 'python.exe' and not any(k in cmd for k in ('agency_management', 'helpers', 'comic_pipeline', '.py', '-m studio')):
            continue
        what = cmd
        if '-m studio' in cmd:   # new engine
            import re as _re
            shadow = 'shadow' in cmd.lower()
            pre = 'Practice: ' if shadow else ''
            m = _re.search(r'studio\.step\s+"?(.+?)"?\s+(\w+)\s*$', cmd)
            mod = _re.search(r'-m\s+studio\.([\w.]+)\s+"?(.+?)"?\s*$', cmd)
            row = {'pid': p['pid'], 'start': p.get('start'), 'cpu': p.get('cpu'), 'cmd': cmd[-200:]}
            if m:
                row.update(what=pre + stage_name(m.group(2)), job=Path(m.group(1)).name + ':' + m.group(2))
            elif _re.search(r'-m\s+studio\s+run', cmd):
                row.update(what='Practice run (never posts)' if shadow else 'New factory engine (runs everything)',
                           job='shadow' if shadow else 'live')
            elif mod:
                row.update(what=pre + mod.group(1).split('.')[-1] + ' (worker)', job=Path(mod.group(2)).name + ':' + mod.group(1))
            else:
                row.update(what=pre + 'studio command', job=str(p['pid']))
            keep.append(row)
            continue
        for key, label in (('make_video.py', 'Video render'),
                           ('daily_writer.py', 'Script writer (Claude)'), ('tiktok_schedule.py', 'TikTok scheduling (phone)'),
                           ('perf_snapshot.py', 'Reading YouTube views'), ('upload', 'YouTube upload'), ('tts', 'Voice (TTS)')):
            if key in cmd:
                what = label
                break
        else:
            if p['name'] == 'ffmpeg.exe':
                what = 'ffmpeg (video encode)'
            elif p['name'] == 'adb.exe':
                what = 'phone link (adb)'
            else:
                what = Path(cmd.split('.py')[0].split()[-1].strip('"')).name + '.py' if '.py' in cmd else cmd[:60]
        keep.append({'pid': p['pid'], 'what': what, 'start': p.get('start'), 'cpu': p.get('cpu'), 'cmd': cmd[-200:],
                     'job': next((w for w in cmd.replace('"', ' ').split() if w.endswith('.json')), '')})
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}   # venv launcher + worker = 2 processes for one job: show one row, keep the busy one
    for p in keep:
        k = (p['what'], p['job']) if p['what'] not in ('ffmpeg (video encode)',) else (p['pid'],)
        if k not in merged or (p.get('cpu') or 0) > (merged[k].get('cpu') or 0):
            merged[k] = p
    keep = list(merged.values())
    # live CPU % = CPU-seconds used since the last sample / wall seconds / cores (total CPU-seconds since start made a
    # long-running idle program like adb look like the busiest one)
    now, cores = time.time(), os.cpu_count() or 1
    prev = _PROC.get('cpu_prev', {})
    for p in keep:
        was = prev.get(p['pid'])
        if was and now > was[1]:
            p['pct'] = round(max(0.0, ((p.get('cpu') or 0) - was[0]) / (now - was[1]) / cores * 100), 1)
    _PROC.update(at=now, rows=keep, cpu_prev={p['pid']: (p.get('cpu') or 0, now) for p in keep})
    return keep


def typical_minutes(events: Any) -> Any:
    """Median render time per format from the log (fallbacks: short 17 min, long 90 min)."""
    import statistics
    starts: dict[str, str] = {}
    d: dict[str, list[float]] = {'S': [], 'L': []}
    for e in events:
        if e.get('event') == 'render_start':
            starts[e['id']] = e['at']
        elif e.get('event') == 'render_done' and e.get('id') in starts:
            m = (dt.datetime.fromisoformat(e['at']) - dt.datetime.fromisoformat(starts.pop(e['id']))).total_seconds() / 60
            if 2 < m < 400:
                d[e['id'][0]].append(m)
    return {k: statistics.median(v) if v else (17 if k == 'S' else 90) for k, v in d.items()}


def job_progress(vid: Any, started: Any, typical: Any) -> Any:
    """Estimate % done from elapsed time vs. typical, clamped to the stage the files show."""
    from .routes_media import find_folder
    f = find_folder(vid)
    start = dt.datetime.fromisoformat(started)
    el = (dt.datetime.now() - start).total_seconds() / 60
    def newer(name: str) -> bool:
        return bool(f and (f / name).exists() and
                    dt.datetime.fromtimestamp((f / name).stat().st_mtime) >= start - dt.timedelta(seconds=5))
    if newer('video.mp4'):
        stage, lo, hi = 'Quality check (frames, loudness)', 92, 99
    elif newer('storyboard.json'):
        stage, lo, hi = 'Building frames + effects + captions', 40, 92
    elif newer('narration.wav') or (f and (f / 'narration.wav').exists() and vid.startswith('S')):
        stage, lo, hi = 'Collecting footage & film stills', 30, 40
    else:
        stage, lo, hi = 'Recording voice' + (' (Chatterbox)' if vid.startswith(('S', 'L')) else ''), 0, 30
    pct = max(lo, min(hi, 100 * el / typical))
    detail = ''
    log = f / 'render_stderr.log' if f else None
    if log and log.exists() and (dt.datetime.now().timestamp() - log.stat().st_mtime) < 120:
        tail = log.read_text(encoding='utf-8', errors='replace').replace('\r', '\n').strip().splitlines()[-1:]
        detail = tail[0][:90] if tail else ''
    left = max(1, typical - el) if pct < 99 else 1
    return {'id': vid, 'stage': stage, 'pct': round(pct), 'elapsed': round(el), 'left': round(left), 'detail': detail,
            'kind': 'LONG' if vid.startswith('L') else 'SHORT'}


def active() -> Any:
    from .reports import log_events, stage_name, studio_current, studio_states
    from .routes_media import find_folder
    events = log_events()
    typ = typical_minutes(events)
    now = dt.datetime.now()
    running = {}
    for e in events:
        if e.get('event') == 'render_start':
            running[e['id']] = e['at']
        elif e.get('event', '').startswith('render_') and e.get('id') in running:
            running.pop(e['id'])
    running = {k: v for k, v in running.items() if (now - dt.datetime.fromisoformat(v)).total_seconds() < 6 * 3600}
    for k in list(running):   # finished while the factory restarted (no render_done logged): not live work any more
        f = find_folder(k)
        if f and ((f / 'upload.json').exists() or (f / 'published.json').exists()):
            running.pop(k)
    procs = processes()
    for p in procs:   # renders started by hand (not through the factory)
        if p['what'] == 'Video render' and p['job']:
            vid = Path(p['job']).stem.replace('re_', '')
            if vid not in running and p.get('start'):
                running[vid] = p['start']
    jobs = [job_progress(v, s, typ.get(v[0], 30)) for v, s in running.items()]
    for folder, st in studio_states():   # new engine: one live job per video with a running stage
        sid, cur = studio_current(st)
        if cur.get('status') != 'running' or not cur.get('started'):
            continue
        ids = [s['id'] for s in st.get('pipeline', [])]
        i = ids.index(sid) if sid in ids else 0
        el = (now - dt.datetime.fromisoformat(cur['started'][:19])).total_seconds() / 60
        steps = [{'name': stage_name(s), 'status': st.get('stages', {}).get(s, {}).get('status') or 'pending'} for s in ids]
        # live detail: the step's own log tail (what the worker is printing right now)
        detail = ''
        for lf in sorted((folder / 'reports').glob(f'{sid}*.log'), key=lambda p: p.stat().st_mtime)[-1:] if (folder / 'reports').exists() else []:
            if dt.datetime.now().timestamp() - lf.stat().st_mtime < 300:
                detail = friendly_detail(lf.read_text(encoding='utf-8', errors='replace'))
        jobs.append({'id': folder.name, 'kind': {'tiktok': 'TIKTOK', 'day': 'WRITE'}.get(st.get('kind'), 'LONG' if folder.name.startswith('L') else 'SHORT'),
                     'stage': f'Step {i + 1}/{len(ids)}: {stage_name(sid)}', 'pct': round(100 * i / max(1, len(ids))),
                     'elapsed': round(el), 'left': None, 'detail': detail or (st.get('title') or '').replace('#Shorts', '')[:90],
                     'steps': steps})
    for p in procs:   # script writing shows as a live job too (it used to look like nothing was happening)
        if p['what'].startswith('Script writer') and p.get('start'):
            el = (now - dt.datetime.fromisoformat(p['start'])).total_seconds() / 60
            extra = '--extra' in (p.get('cmd') or '')
            typical = 8 if extra else 25
            jobs.insert(0, {'id': 'EXTRA SHORTS' if extra else 'TOMORROW (6 scripts)', 'kind': 'WRITE',
                            'stage': 'Writing scripts (Claude/Codex + web research, variety check)' if extra else
                                     'Writing 6 scripts (Codex -> Claude), variety check, then the long voice',
                            'pct': round(min(95, 100 * el / typical)), 'elapsed': round(el), 'left': max(1, round(typical - el)),
                            'detail': ''})
    for p in procs:
        if p.get('start'):
            p['mins'] = round((now - dt.datetime.fromisoformat(p['start'])).total_seconds() / 60)
    return {'jobs': jobs, 'procs': procs, 'typical': {k: round(v) for k, v in typ.items()}, 'at': f'{now:%H:%M:%S}'}


def pid_alive(pid: Any) -> Any:
    from sections.common import pid_alive as check_process
    return check_process(pid, ())
