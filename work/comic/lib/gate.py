"""Owner gates for comic episodes. AUTHORIZATION.json in the episode folder holds the owner-authorized counts
({"images": 10, "clips": 7, "by": "...", "at": "..."}). Every Codex image/animation request (successful or not)
counts against it - a blocked or failed request still used the owner's subscription."""
import json
from pathlib import Path


def allowed(ep: Path, kind: str) -> int:
    """The episode's own AUTHORIZATION.json, else the owner's standing budget set on the dashboard (../settings.json,
    written only by the dashboard's owner session). Neither: 0 - nothing may be generated."""
    for f in (ep / 'AUTHORIZATION.json', ep.parent / 'settings.json'):
        if f.is_file():
            return int(json.loads(f.read_text()).get(kind, 0) or 0)
    return 0


def check(ep: Path, kind: str) -> None:
    limit = allowed(ep, kind)
    if limit <= 0:
        raise SystemExit(f'{ep.name}: no {kind} budget - the owner sets it on the dashboard (Comic episodes)')
    files = (ep / 'art' / 'raw').glob('*.json') if kind == 'images' else (ep / 'animation-test').glob('receipt-*.json')
    used = sum(json.loads(f.read_text()).get('sent', True) is not False for f in files)  # never-sent attempts are free
    if used >= limit:
        raise SystemExit(f'{ep.name}: {kind} credit used {used}/{limit} - ask the owner before any more')
    print(f'{ep.name}: {kind} {used + 1}/{limit}')
