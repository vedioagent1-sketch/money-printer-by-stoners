import copy
import hashlib

import pytest

from sections.facts.factcheck_v2 import CanonReference
from sections.pictures import provenance
from sections.setup import profile
from sections.writing import editorial_v2
from studio import doe_fixture


@pytest.fixture
def dossier(tmp_path):
    canon = 'A studio performer deliberately let a fleeing thief escape.'
    imagined = 'Imagine he had caught him. Maybe the ending would have changed.'
    primary = 'https://original.example/issue'
    other = 'https://archive.example/commentary'
    pro = {
        'script': canon + ' ' + imagined,
        'beats': [
            {'id': 'b1', 'text': canon + ' ', 'mode': 'canon', 'claims': ['c1']},
            {'id': 'b2', 'text': imagined, 'mode': 'hypothetical', 'claims': ['c2']},
        ],
        'claims': [
            {'id': 'c1', 'beat': 'b1', 'text': canon, 'basis': 'canon', 'source': 'Fixture #1',
             'continuity': 'Original', 'sources': [{'url': url, 'excerpt': canon} for url in (primary, other)]},
            {'id': 'c2', 'beat': 'b2', 'text': imagined, 'basis': 'hypothetical'},
        ],
    }
    job = dict(profile='comic_consequences_v1', writer='developer_own_edit_v1',
               recipe='original_illustration', scope='private_fixture')
    image = tmp_path / 'fixture.svg'
    image.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    record = dict(sha256=provenance.sha256(image), recipe='original_illustration', scope='private_fixture',
                  origin='original_stand_in', media_kind='illustration', rights_status='cleared',
                  depiction='original_or_generic', presented_as='illustration',
                  source='test fixture', creator='test', permission_reference='private fixture')
    critique = dict(ratings={key: dict(rating=5, reason='fixture') for key in editorial_v2.RUBRIC_V2['weights']},
                    defects=[], verdict='ACCEPT')
    kwargs = dict(reference=CanonReference('Fixture #1', 'Original', primary),
                  fetch=lambda url: dict(ok=True, text=canon, final_url=url),
                  supports=lambda claim, passage: claim == passage,
                  assets=[(image, record, profile.content_hash(record))],
                  accepted_script_hash=hashlib.sha256(pro['script'].encode()).hexdigest())
    return job, pro, critique, kwargs


def test_private_pass_and_live_dispatch_rejection(dossier):
    job, pro, critique, kwargs = dossier
    record = doe_fixture.review(job, pro, critique, **kwargs)
    assert record['decision'] == 'FIXTURE_PASS', record['problems']
    assert doe_fixture.lock_problem(record, doe_fixture.review(job, pro, critique, **kwargs)) is None
    assert 'PRIVATE DOE REVIEW' in editorial_v2.critic_prompt(pro, editorial_v2.RUBRIC_V2, doe_fixture=True)
    assert '"beat_modes"' in editorial_v2.critic_prompt(pro, editorial_v2.RUBRIC_V2, doe_fixture=True)
    assert 'PRIVATE DOE REVIEW' not in editorial_v2.critic_prompt(pro, editorial_v2.RUBRIC_V2)
    with pytest.raises(ValueError, match='unknown creative profile'):
        profile.pipeline_for(job, 'youtube')
    assert profile.pipeline_for({}, 'youtube') is None
    with pytest.raises(ValueError, match='isolated'):
        profile.doe_fixture_snapshot({**job, 'scope': 'production'}, pro['script'])


@pytest.mark.parametrize('fault,expected', [
    ('continuity', 'unknown original'), ('primary', 'independent corroboration'),
    ('same_host', 'independent corroboration'), ('snippet', 'independent corroboration'),
    ('semantic', 'semantic support'), ('label', 'signposting'), ('status', 'mislabelled'),
    ('late', 'signposting'), ('bytes', 'byte fingerprint'), ('asset', 'missing or changed'),
    ('film', 'eligible'), ('rights', 'clearance'), ('depiction', 'original illustration'),
    ('unpinned', 'not pinned'), ('factual', 'editorial gate'), ('high', 'editorial gate'),
    ('score', 'editorial gate'), ('override', 'verdict'),
])
def test_private_gate_rejects_fault(dossier, fault, expected):
    job, pro, critique, kwargs = dossier
    before = doe_fixture.review(job, pro, critique, **kwargs)
    if fault == 'continuity':
        pro['claims'][0]['continuity'] = 'Film'
    elif fault == 'primary':
        pro['claims'][0]['sources'].pop()
    elif fault == 'same_host':
        pro['claims'][0]['sources'][1]['url'] = kwargs['reference'].primary_url + '-mirror'
    elif fault == 'snippet':
        pro['claims'][0]['sources'][1]['kind'] = 'search_snippet'
    elif fault == 'semantic':
        kwargs['supports'] = lambda *_: False
    elif fault == 'label':
        pro['beats'][1]['mode'] = 'canon'
    elif fault == 'status':
        pro['claims'][1]['status'] = 'verified'
    elif fault == 'late':
        pro['beats'][1]['text'] = 'He caught him. Imagine the consequences.'
        pro['script'] = ''.join(b['text'] for b in pro['beats'])
    elif fault == 'bytes':
        pro['beats'][0]['text'] += ' '
        pro['script'] = ''.join(b['text'] for b in pro['beats'])
    elif fault == 'asset':
        kwargs['assets'][0][0].write_text('changed')
    elif fault in ('film', 'rights', 'depiction', 'unpinned'):
        path, record, pin = kwargs['assets'][0]
        key, value = {'film': ('media_kind', 'trailer'), 'rights': ('rights_status', 'unknown'),
                      'depiction': ('depiction', 'published_likeness'), 'unpinned': ('creator', 'new')}[fault]
        record[key] = value
        kwargs['assets'][0] = path, record, pin if fault == 'unpinned' else profile.content_hash(record)
    elif fault == 'override':
        critique['verdict'] = 'OWNER_OVERRIDE'
    else:
        defect = dict(dimension='hook', severity='high' if fault == 'high' else 'low',
                      kind='factual' if fault == 'factual' else 'craft', quote='A studio performer',
                      what='fixture weakness', fix_hint='fixture fix')
        critique['defects'] = [defect] if fault != 'score' else [
            {**defect, 'dimension': dim, 'severity': 'medium'} for dim in editorial_v2.RUBRIC_V2['weights']]
    after = doe_fixture.review(job, pro, critique, **kwargs)
    assert after['decision'] == 'HOLD'
    assert any(expected in problem for problem in after['problems']), after
    assert doe_fixture.lock_problem(before, after)


def test_lock_rejects_changed_evidence_even_when_current_passes(dossier):
    job, pro, critique, kwargs = dossier
    before = doe_fixture.review(job, pro, critique, **kwargs)
    after = copy.deepcopy(pro)
    after['claims'][0]['note'] = 'additional commentary'
    current = doe_fixture.review(job, after, critique, **kwargs)
    assert current['decision'] == 'FIXTURE_PASS'
    assert doe_fixture.lock_problem(before, current) == 'private editorial lock is stale'


def test_real_world_uses_documentary_gate(dossier):
    job, pro, critique, kwargs = dossier
    text = 'The original work was published in 1962.'
    pro['beats'][-1]['text'] += ' '
    pro['script'] += ' ' + text
    pro['beats'].append(dict(id='b3', text=text, mode='real_world', claims=['c3']))
    pro['claims'].append(dict(id='c3', beat='b3', text=text, basis='real_world'))
    kwargs['accepted_script_hash'] = hashlib.sha256(pro['script'].encode()).hexdigest()
    checked = dict(script=pro['script'], claims=[
        dict(id='c3', claim=text, label='FACT', status='verified',
             sources=[dict(url='https://archive.example/issue', excerpt=text)],
             source_check=dict(confirmed=True)),
    ])
    assert doe_fixture.review(job, pro, critique, **kwargs, checked_real_world=checked)['decision'] == 'FIXTURE_PASS'
    checked['claims'][0]['source_check']['confirmed'] = False
    assert doe_fixture.review(job, pro, critique, **kwargs, checked_real_world=checked)['decision'] == 'HOLD'
