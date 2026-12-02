"""Diagnose the artifacts of an existing video folder without starting work."""
from pathlib import Path

from .base import CheckContext, SECTIONS, evaluate

MARK = {'passed': '✅', 'failed': '❌', 'warning': '⚠️', 'not_applicable': '—'}


def check(folder: Path) -> int:
    if not folder.is_dir():
        raise SystemExit(f'Video folder does not exist: {folder}')
    print(f'Section checks for {folder.name}')
    failed = False
    for section in SECTIONS:
        result = evaluate(section, CheckContext(folder))
        print(f'{MARK[result.status]} {section:<10} {result.status.replace("_", " ")}')
        for issue in result.problems:
            print(f'   {issue.what}. {issue.fix_hint}')
        failed |= not result.ok
    return int(failed)
