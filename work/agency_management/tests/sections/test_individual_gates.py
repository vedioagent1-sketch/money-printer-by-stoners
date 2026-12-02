import importlib
import json

import pytest

from sections.base import CheckContext, SECTIONS, evaluate


ARTIFACTS = {
    'writing': ('job.json', {'script': 'One short script.'}),
    'facts': ('factcheck.json', {'claims': []}),
    'planning': ('plan.json', {'beats': []}),
    'pictures': ('opening.json', {'ok': True}),
    'voice': ('narration.wav', b'fixture'),
    'edit': ('storyboard.json', {'beats': []}),
    'review': ('qc.json', {'pass': True}),
    'publish': ('upload.json', {'ready': True}),
    'tiktok': ('tiktok.json', {'slot': '18:00'}),
    'engine': ('state.json', {'status': 'done', 'pipeline': [{'id': 'voice'}],
                              'stages': {'voice': {'status': 'done', 'attempts': 1}}}),
    'setup': ('channel.json', {'name': 'Example', 'promise': 'Short history lessons', 'series': ['history'],
                               'visual_sources': ['stock'], 'shorts_per_day': 2, 'long_per_week': 1}),
    'platform': ('settings.json', {'ffmpeg': 'ffmpeg', 'ffprobe': 'ffprobe', 'font': 'font.ttf',
                                   'pexels_key': 'example_key_1234567890'}),
}


@pytest.mark.parametrize('name', SECTIONS)
def test_section_has_passing_and_explained_failing_gate(name, tmp_path):
    if name == 'ui':
        good = evaluate(name, CheckContext(tmp_path, response_status=200))
        bad = evaluate(name, CheckContext(tmp_path, response_status=500))
    else:
        filename, payload = ARTIFACTS[name]
        artifact = tmp_path / filename
        # a stage runs after the steps that write its inputs, so the fixture folder holds them
        for needed in importlib.import_module(f'sections.{name}.contract').CONTRACT.inputs:
            (tmp_path / needed).write_text('{}' if needed.endswith('.json') else 'fixture')
        if name == 'review':
            (tmp_path / 'upload.json').write_text('{"ready": true}')
            (tmp_path / 'media_probe.json').write_text(json.dumps({'video_sha256': 'a' * 64}))
            payload = {**payload, 'video_sha256': 'a' * 64}
        ctx = CheckContext(tmp_path, 'fixture', (filename,))
        bad = evaluate(name, ctx)
        artifact.write_bytes(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
        good = evaluate(name, ctx)
    assert good.status == 'passed'
    assert bad.status == 'failed' and bad.section == name
    for problem in bad.problems:
        assert len(problem.what.strip()) > 10 and len(problem.fix_hint.strip()) > 15
