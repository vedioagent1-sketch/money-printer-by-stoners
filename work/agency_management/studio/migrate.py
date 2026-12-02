"""Old factory state -> state.json (FAILED, render.lock, upload.json, published.json, tiktok.json, posted.json).

Used by the runner when it meets a folder the old factory already worked on (so nothing is uploaded twice), and
once by hand at switch-over:  python -m studio migrate          (dry run: prints what it would write)
                              python -m studio migrate --write  (only with the owner's OK: writes into live folders)
"""
from pathlib import Path

from .resources import pid_alive
from .state import read_json


def infer(folder, kind, pipeline, posted_ids=()):
    """Stage statuses implied by the old factory's files in `folder`."""
    f = Path(folder)
    ids = [s['id'] for s in pipeline]
    st = {i: {'status': 'pending', 'attempts': 0} for i in ids}

    def done(*names, note='old factory'):
        for n in names:
            if n in st:
                st[n] = {'status': 'done', 'attempts': 1, 'note': note}

    up = read_json(f / 'upload.json')
    lock = f / 'render.lock'
    rendering = lock.exists() and pid_alive(lock.read_text(encoding='utf-8').strip())
    if kind == 'tiktok':
        if (f / 'tiktok.json').exists() or f.name in posted_ids:
            done(*ids, note='old factory: scheduled on TikTok')
            return st
        jobs = f.parent / 'jobs' / f'{f.name}.json'
        if jobs.exists():
            done('translate')
    if (f / 'published.json').exists():
        done(*ids, note='old factory: published')
        return st
    if up is not None and not rendering:
        # rendered by the old factory: every step before posting counts as done (the pro steps too), so a rendered
        # video is never fact-checked, re-planned or re-rendered again - it only gets posted
        done(*[i for i in ids if i not in ('upload', 'schedule')], note='old factory: rendered')
        if not up.get('ready'):
            st['render'] = {'status': 'failed', 'attempts': 1, 'error': 'QC failed (old factory)'}
    elif (f / 'FAILED').exists():
        done('voice') if (f / 'narration.wav').exists() else None
        st['render'] = {'status': 'failed', 'attempts': 1,
                        'error': (f / 'FAILED').read_text(encoding='utf-8', errors='replace').strip()[:1500]}
    elif rendering:
        st['render'] = {'status': 'waiting', 'attempts': 0, 'wait_reason': 'old factory is rendering it'}
    return st
