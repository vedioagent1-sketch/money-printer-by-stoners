"""Shadow day vs the old factory's output for the same day (read-only on both sides).

python -m studio compare 2026-11-20 [--config studio/shadow.json]   -> prints a table, writes <shadow root>/compare_<day>.md
"""
import json
from pathlib import Path

from .config import PROJECT
from .state import read_json


def _row(folder):
    qc = read_json(folder / 'qc.json') or {}
    st = read_json(folder / 'state.json') or {}
    v = folder / 'video.mp4'
    try:
        from . import legacy
        secs = round(legacy.daily_writer().duration(str(v)), 1) if v.exists() else None   # ffprobe, reused
    except Exception:
        secs = None
    return {'pass': qc.get('pass'), 'lufs': qc.get('integrated_lufs'), 'peak': qc.get('true_peak'),
            'secs': secs, 'stale': qc.get('longest_stale_sec'),
            'mb': round(v.stat().st_size / 1e6, 1) if v.exists() else None, 'fails': qc.get('fail_reasons'),
            'worked_min': round(sum(s.get('active_s', 0) for s in st.get('stages', {}).values()) / 60, 1) if st else None,
            'tries': sum(s.get('attempts', 0) for s in st.get('stages', {}).values()) if st else None}


def compare(cfg, day):
    from . import legacy
    legacy.bind(cfg)
    live = PROJECT / 'outputs' / 'Daily' / day
    shadow = cfg.daily / day
    lines = [f'# Shadow vs old factory - {day}', '',
             '| video | old QC | new QC | old LUFS | new LUFS | old s | new s | old MB | new MB | new work min | failed tries |',
             '|---|---|---|---|---|---|---|---|---|---|---|']
    for f in sorted(shadow.glob('*_SH')):
        o, n = _row(live / f.name[:-3]), _row(f)
        lines.append(f"| {f.name[:-3]} | {o['pass']} | {n['pass']} | {o['lufs']} | {n['lufs']} | {o['secs']} | {n['secs']} | "
                     f"{o['mb']} | {n['mb']} | {n['worked_min']} | {n['tries']} |")
        if n['fails']:
            lines.append(f"|  | new QC notes: {n['fails']} |||||||||| ")
    tt = Path(cfg.tiktok_root)
    de = sorted(tt.glob('*_SH_DE'))
    if de:
        lines += ['', '| German copy | new QC | new s | new work min | failed tries |', '|---|---|---|---|---|']
        for f in de:
            n = _row(f)
            lines.append(f"| {f.name} | {n['pass']} | {n['secs']} | {n['worked_min']} | {n['tries']} |")
    text = '\n'.join(lines) + '\n'
    (cfg.root / f'compare_{day}.md').write_text(text, encoding='utf-8')
    return text
