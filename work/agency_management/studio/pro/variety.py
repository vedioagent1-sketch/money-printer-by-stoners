"""Item 5a - variety engine. YouTube (July 2025 / July 2026) demonetises whole channels for "generic, repetitive or
template content". So each video of a day gets a different combination of: look (colour), music mood, pacing,
opening style - on top of the writer's different hook_type / ending_type (daily_writer.sameness, reused).
The day's choices and any problems are written to variety.md in the day folder."""
import json
import re
from pathlib import Path

PACES = {'fast': 2.4, 'medium': 3.0, 'calm': 3.6}          # seconds per shot (Shorts)
OPENINGS = ['face', 'action', 'evidence']                  # frame 0: a face close-up, a moving clip, or an evidence card


def slot_day(job_id):
    m = re.match(r'([SL])(\d{8})(?:_(\d+))?', job_id)
    return (int(m.group(3) or 0), int(m.group(2)[-2:])) if m else (0, 0)


def assign(job_id):
    """Deterministic, different per slot and shifted every day."""
    slot, day = slot_day(job_id)
    paces = list(PACES)
    return {'pacing': paces[(slot + day) % len(paces)], 'opening': OPENINGS[(slot * 2 + day) % len(OPENINGS)]}


def used_moods(day_dir, exclude):
    out = []
    for p in Path(day_dir).glob('*/plan.json'):
        if p.parent.name != exclude:
            try:
                out.append(json.loads(p.read_text(encoding='utf-8'))['mood'])
            except Exception:
                pass
    return out


def check_day(day_dir):
    """All Shorts of a day must differ in look/mood/pacing/opening combination; reuse the writer's sameness check."""
    from .. import legacy
    from ..state import read_json
    rows, probs = [], []
    jobs = []
    for f in sorted(Path(day_dir).glob('*/state.json')):
        st = read_json(f) or {}
        job = read_json(f.parent / 'pro_job.json') or (read_json(st.get('job')) if st.get('job') else None)
        plan = read_json(f.parent / 'plan.json') or {}
        if not job or job.get('format') != 'short':
            continue
        jobs.append(job)
        a = assign(f.parent.name)
        look = legacy.make_video().pick_look(f.parent.name)
        rows.append((f.parent.name, look, plan.get('mood'), a['pacing'], a['opening'], job.get('hook_type'), job.get('ending_type')))
    for k, name in ((1, 'look'), (2, 'mood')):
        vals = [r[k] for r in rows if r[k]]
        dup = sorted({v for v in vals if vals.count(v) > 1})
        if dup:
            probs.append(f'{name} repeated: {dup}')
    combos = [r[1:5] for r in rows]
    if len(set(combos)) < len(combos):
        probs.append('two Shorts share the same look+mood+pacing+opening')
    try:
        probs += legacy.daily_writer().sameness(jobs)
    except Exception as e:
        probs.append(f'sameness check failed: {e}')
    lines = ['# Variety check', '', '| video | look | mood | pacing | opening | hook type | ending type |', '|---|---|---|---|---|---|---|']
    lines += [f'| {" | ".join(str(x) for x in r)} |' for r in rows]
    lines += ['', '## Problems'] + ([f'- {p}' for p in probs] or ['- none'])
    (Path(day_dir) / 'variety.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return probs
