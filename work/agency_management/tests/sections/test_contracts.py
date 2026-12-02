import json

from sections.base import CheckContext, SECTIONS, evaluate
from sections.cli import check


def test_every_section_has_a_gate(tmp_path):
    results = [evaluate(name, CheckContext(tmp_path)) for name in SECTIONS]
    assert [result.section for result in results] == list(SECTIONS)
    assert all(result.status == 'not_applicable' for result in results)


def test_cli_reports_invalid_artifact_without_changing_it(tmp_path, capsys):
    output = tmp_path / 'visuals.json'
    output.write_text(json.dumps(['invalid shape']))
    assert check(tmp_path) == 1
    assert output.read_text() == '["invalid shape"]'
    report = capsys.readouterr().out
    assert 'pictures   failed' in report and 'Recreate visuals.json' in report


def test_declared_stage_artifacts_are_required(tmp_path):
    result = evaluate('edit', CheckContext(tmp_path, 'render', ('video.mp4',)))
    assert not result.ok
    assert 'video.mp4 is missing' in [problem.what for problem in result.problems]
