"""Manual interventions per video (Phase 8.9): every human or developer action that the factory needed - a listening
verdict, a regenerate request, a retry, a rerun, a replan, a hold. Counted in performance.json to answer whether a
video was made unattended. Append-only interventions.jsonl in the video folder."""
import datetime as dt
import json
from pathlib import Path


def record(folder, kind, detail='', by='owner'):
    entry = {'at': dt.datetime.now().isoformat(timespec='seconds'), 'kind': kind, 'by': by, 'detail': str(detail)[:400]}
    with open(Path(folder) / 'interventions.jsonl', 'a', encoding='utf-8') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    return entry


def load(folder):
    path = Path(folder) / 'interventions.jsonl'
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
