"""Command line for onboarding (run from work/agency_management):

    python -m onboarding scan                       # detect this machine, save and print the profile
    python -m onboarding plan "My niche is space history"
    python -m onboarding answer space-history owner_footage=no priority=quality hours_per_day=6
    python -m onboarding recommend space-history
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import service
from .models import to_dict
from .store import Store


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog='python -m onboarding', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--data', help='data folder (default: FACTORY_DATA or <repo>/outputs)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('scan')
    p = sub.add_parser('plan'); p.add_argument('niche')
    a = sub.add_parser('answer'); a.add_argument('channel'); a.add_argument('pairs', nargs='*', help='key=value')
    r = sub.add_parser('recommend'); r.add_argument('channel')
    lr = sub.add_parser('learn', help='fair same-age comparison of the channel\'s own results')
    lr.add_argument('--snapshot', default=str(Path(__file__).resolve().parents[1] / 'perf_snapshot.json'))
    lr.add_argument('--age', type=float, default=2)
    args = ap.parse_args(argv)
    store = Store(args.data)

    if args.cmd == 'learn':
        from . import learn
        snap = json.loads(Path(args.snapshot).read_text(encoding='utf-8-sig'))
        jobs = [json.loads(p.read_text(encoding='utf-8-sig')) for p in (store.root.parent / 'Daily').glob('*/jobs/*.json')]
        rows = learn.rows_from_factory(snap, jobs)
        for var in ('hook_type', 'ending_type'):
            print(json.dumps(learn.compare(rows, var, age_days=args.age), indent=1))
        return 0
    if args.cmd == 'scan':
        out = service.scan_device(store)
    elif args.cmd == 'plan':
        key, out = service.plan_channel(store, args.niche)
        print(f'saved as "{key}"', file=sys.stderr)
    elif args.cmd == 'answer':
        out = service.set_answers(store, args.channel, dict(p.split('=', 1) for p in args.pairs))
    else:
        out = service.recommend_for(store, args.channel)
    print(json.dumps(to_dict(out), indent=1, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
