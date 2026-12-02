from pathlib import Path

from sections.base import CheckContext, CheckResult, Problem
from .contract import CONTRACT


def _local_file(folder: Path, value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        root = folder.resolve(strict=True)
        path = (root / value).resolve(strict=True)
        return path.is_relative_to(root) and path.is_file()
    except (OSError, ValueError, RuntimeError):
        return False


def gate(ctx: CheckContext) -> CheckResult:
    result = CONTRACT.validate(ctx)
    if not result.ok or not result.applicable:
        return result
    issues = list(result.problems)
    if ctx.stage not in (None, 'package', 'upload'):
        return result
    if ctx.stage is not None or (ctx.folder / 'upload.json').is_file():
        upload = ctx.record('upload.json')
        if upload.get('ai_disclosure') is not True:
            issues.append(Problem('hold', 'The required AI disclosure is not on', 'Enable the AI label before posting.'))
        if upload.get('ready') is True and ctx.record('qc.json').get('pass') is not True:
            issues.append(Problem('hold', 'The video is marked ready without passing quality checks', 'Resolve the quality report before posting.'))
        title, description = upload.get('title'), upload.get('description')
        if not isinstance(title, str) or not title.strip() or len(title) > 100 or '<' in title or '>' in title:
            issues.append(Problem('error', 'The upload title is invalid', 'Use a title of 1 to 100 characters without angle brackets.'))
        if not isinstance(description, str) or len(description) > 5000:
            issues.append(Problem('error', 'The upload description is invalid or too long', 'Save a description of at most 5000 characters.'))
        tiktok_copy = ctx.record('state.json').get('kind') == 'tiktok'     # #Shorts is a YouTube tag only
        if upload.get('format') == 'short' and not tiktok_copy and not any(isinstance(v, str) and '#shorts' in v.casefold() for v in (title, description)):
            issues.append(Problem('warning', 'The Short has no #Shorts tag in its title or description', 'Add #Shorts if appropriate.'))
        if not _local_file(ctx.folder, upload.get('file')):
            issues.append(Problem('error', 'The upload file is missing or outside the video folder', 'Select the rendered file inside this video folder.'))
    if ctx.stage in (None, 'upload') and (ctx.folder / 'published.json').is_file():
        receipt = ctx.record('published.json')
        video_id = receipt.get('video_id')              # youtube_upload.py writes only this key
        if not isinstance(video_id, str) or not video_id.strip():
            issues.append(Problem('error', 'The published video has no saved video ID', 'Check YouTube Studio and record the existing video ID.'))
    return CheckResult(result.section, tuple(issues))
