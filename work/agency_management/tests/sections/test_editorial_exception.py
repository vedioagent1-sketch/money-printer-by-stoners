import pytest

from sections.writing import editorial_exception as exception, editorial_v2 as ed
from studio.state import write_json


@pytest.fixture
def held(tmp_path):
    script = 'This exact script was reviewed.'
    claims = [{'id': 'c01', 'claim': script, 'label': 'FACT', 'status': 'verified',
               'sources': [{'url': 'https://example.test/source', 'excerpt': script}],
               'source_check': {'confirmed': True}}]
    pro = {'id': 'sample', 'script': script, 'claims': claims}
    write_json(tmp_path / 'pro_job.json', pro)
    write_json(tmp_path / 'factcheck.json', {'script': script, 'claims': claims})
    write_json(tmp_path / 'state.json', {'section_checks': {'facts': {'factcheck': {'ok': True}}}})
    r = {'script': script, 'script_hash': ed.script_digest(script), 'claims_hash': ed.claims_digest(claims),
         'critique': {'defects': [{'kind': 'craft', 'severity': 'medium'}]},
         'score': {'decision': 'REVISE', 'total': 79}}
    write_json(tmp_path / 'editorial_held.json', {'rounds': [r], 'reviewer': {'critic_prompt': ed.CRITIC_REVISION}})
    return tmp_path


def test_exception_requires_explicit_current_authorization(held):
    r = exception.review(held)
    assert r['score'] == 79 and not r['blocked'] and not exception.authorized(held)
    write_json(held / 'editorial_override.json', {'script_authorization': {**r, 'reason': 'test', 'by': 'owner (dashboard)'}})
    assert exception.authorized(held)
    pro = exception.read(held, 'pro_job.json')
    write_json(held / 'pro_job.json', {**pro, 'script': pro['script'] + ' '})
    assert not exception.authorized(held)


@pytest.mark.parametrize('severity,kind', [('low', 'factual'), ('high', 'craft'), ('critical', 'craft')])
def test_ineligible_finding(held, severity, kind):
    record = exception.read(held, 'editorial_held.json')
    record['rounds'][0]['critique']['defects'].append(dict(kind=kind, severity=severity))
    write_json(held / 'editorial_held.json', record)
    assert exception.review(held)['blocked']


@pytest.mark.parametrize('name,record', [('qc.json', {'pass': False}), ('creative_qc.json', {'score': {'decision': 'HOLD'}}),
                                        ('factcheck.json', {'problems': ['unsupported']})])
def test_failed_mandatory_gate_blocks_exception(held, name, record):
    write_json(held / name, record)
    assert exception.review(held)['blocked']


def test_dashboard_exception_through_editorial_lock(held, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from sections.ui import audit, context, quality_center
    from sections.ui.http import HttpError
    from studio import interventions, stages_v2
    folder = tmp_path / 'Daily' / '2099-01-01' / 'S20990101_1'
    folder.mkdir(parents=True)
    for f in held.glob('*.json'):
        f.rename(folder / f.name)
    monkeypatch.setattr(context, '_override', context.for_root(tmp_path))
    pro = exception.read(folder, 'pro_job.json')
    beats = [{'id': f'b{i}', 'purpose': 'hook', 'text': t} for i, t in enumerate(['This exact', 'script was', 'reviewed.'])]
    write_json(folder / 'pro_job.json', {**pro, 'beats': beats})
    state = exception.read(folder, 'state.json')
    write_json(folder / 'state.json', {**state, 'status': 'failed', 'pipeline': [{'id': 'editorial'}],
                                       'stages': {'editorial': {'status': 'failed'}}})
    current = exception.review(folder)
    body = {**current, 'job': 'daily/2099-01-01/S20990101_1', 'reason': 'Accept the craft finding for this cut.'}
    with pytest.raises(HttpError):
        quality_center.authorize_script(body)
    quality_center.authorize_script({**body, 'authorized': True})
    assert interventions.load(folder)[0]['kind'] == 'editorial_override'
    assert audit.read()[0]['action'] == 'editorial.override'
    monkeypatch.setattr(stages_v2, 'snapshot', lambda _: {'locale': 'en'})
    stages_v2.editorial(SimpleNamespace(dir=folder))
    assert exception.read(folder, ed.EDITORIAL)['decision'] == 'OWNER_OVERRIDE'
    assert ed.lock_problem(folder) is None
    write_json(folder / 'qc.json', {'pass': False})
    assert ed.lock_problem(folder)
