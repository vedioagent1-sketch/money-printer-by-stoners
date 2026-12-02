"""What would the runner do with the live folders? Read-only: prints each unit and its inferred stage statuses.

python -m studio.dryrun [--config studio/studio.json]
"""
import datetime as dt
import json
import sys
from pathlib import Path

from . import config, migrate, pipeline as pl
from .state import read_json


def main(argv):
    cfg = config.load(argv[argv.index('--config') + 1] if '--config' in argv else None)
    pipes = pl.load(cfg.pipeline)
    m = cfg.get('pipelines') or {}
    posted = {p.get('id') for p in (read_json(Path(cfg.tiktok_root) / 'posted.json', []) or [])}
    today = dt.date.today()
    days = [today - dt.timedelta(days=k) for k in range(cfg.days_back, -2, -1)]
    rows = []
    for d in days[:2]:
        for job in sorted((cfg.extra / str(d) / 'jobs').glob('*.json')):
            rows.append(('youtube', cfg.extra / str(d) / job.stem, job))
    for d in days:
        for job in sorted((cfg.daily / str(d) / 'jobs').glob('*.json')):
            rows.append(('youtube', cfg.daily / str(d) / job.stem, job))
            if job.stem.startswith('S'):
                rows.append(('tiktok', Path(cfg.tiktok_root) / f'{job.stem}_DE', None))
    for kind, folder, job in rows:
        fmt = json.loads(job.read_text(encoding='utf-8-sig')).get('format') if job else 'short'
        name = m.get(f'{kind}_{fmt}', m.get(kind, kind))
        if (folder / 'state.json').exists():
            st = {k: v['status'] for k, v in read_json(folder / 'state.json')['stages'].items()}
        else:
            st = {k: v['status'] for k, v in migrate.infer(folder, kind, pipes[name], posted).items()}
        todo = [k for k, v in st.items() if v not in ('done', 'skipped')]
        print(f'{folder.name:<20} {name:<12} to do: {", ".join(todo) or "nothing"}')
    tomorrow = today + dt.timedelta(days=1)
    print(f'writer: tomorrow {tomorrow} has {len(list((cfg.daily / str(tomorrow) / "jobs").glob("*.json")))} jobs; '
          f'writes at {cfg.write_hour}:00 if fewer than 6')


if __name__ == '__main__':
    main(sys.argv[1:])
