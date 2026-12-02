"""Read quality results for the Production board and old saved videos."""
from pathlib import Path

from sections.base import CheckContext, SECTIONS, evaluate


def _platform_skips(folder: Path, state: dict[str, object]) -> set[str]:
    """Sections that do not apply to this video's platform when an old folder is diagnosed: a YouTube video's
    upload.json is not a TikTok caption, and a TikTok copy is not published by the YouTube section."""
    kind = str(state.get('kind') or '')
    tiktok = kind.startswith('tiktok') or folder.name.endswith(('_DE', '_TT', '_TV'))
    return {'publish'} if tiktok else {'tiktok'}


def section_rows(folder: Path, *, diagnose: bool = False) -> list[dict[str, object]]:
    ctx = CheckContext(folder)
    state = ctx.record('state.json')
    records = state.get('section_checks')
    skip = _platform_skips(folder, state)
    rows: list[dict[str, object]] = []
    for section in SECTIONS:
        stages = records.get(section) if isinstance(records, dict) else None
        checks = [check for check in stages.values() if isinstance(check, dict)] if isinstance(stages, dict) else []
        if checks:
            selected = next((check for check in checks if check.get('status') == 'failed'), checks[-1])
            rows.append(selected)
        elif diagnose and section not in skip:
            result = evaluate(section, ctx)
            if result.applicable:
                rows.append(result.as_dict())
    return rows
