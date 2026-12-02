"""Fail CI if any section falls below its agreed line-coverage floor."""
import json
from pathlib import Path
import sys
from typing import cast

from .base import SECTIONS

CRITICAL = {'review', 'pictures', 'publish', 'tiktok', 'engine'}


def below_floor(report: dict[str, object]) -> list[str]:
    files = report['files']
    if not isinstance(files, dict):
        raise ValueError('Coverage report has no file results')
    counts = {name: [0, 0] for name in SECTIONS}
    for filename, values in files.items():
        parts = str(filename).replace('\\', '/').split('/')
        if 'sections' not in parts:
            continue
        start = parts.index('sections') + 1
        section = parts[start]
        if section in counts:
            totals = values['summary']
            counts[section][0] += int(totals['covered_lines'])
            counts[section][1] += int(totals['num_statements'])
    failures = []
    for section, (covered, total) in counts.items():
        pct = covered * 100 / total if total else 0
        required = 70 if section in CRITICAL else 50
        if pct < required:
            failures.append(f'{section}: {pct:.1f}% measured, {required}% required')
    return failures


def main(path: Path) -> int:
    report = cast(dict[str, object], json.loads(path.read_text(encoding='utf-8')))
    failures = below_floor(report)
    for failure in failures:
        print(failure)
    if not failures:
        print('All section coverage floors passed.')
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main(Path(sys.argv[1])))
