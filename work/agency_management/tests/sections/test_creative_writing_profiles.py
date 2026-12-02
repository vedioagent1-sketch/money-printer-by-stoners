"""Phase 9.2 P1: channel-aware creative writing profiles - opt-in, backward compatible, options not formulas,
visual intention kept apart from sourceable pictures, canon kept out of the factual pipeline."""
import hashlib
import json

import pytest

from sections.setup import presets
from sections.writing import creative_profiles as cp
from sections.writing import documentary, editorial_v2

APOLLO = ('Apollo 13 carbon dioxide filters', 'S1', 50, 'en', ['Old title'])
# sha256 of the documentary prompt for these arguments at d1fd741..0be5eb6 (before P1); the default must not change
LEGACY_PROMPT_SHA = '7a8d88108aac2da45ff09b6bb23ab37c48345e172f1eb4d5c368deb9b8ec32ab'


def test_default_writer_prompt_is_byte_identical_to_the_pre_p1_writer():
    p = documentary.prompt(*APOLLO, research='R' * 50, style='calm')
    assert hashlib.sha256(p.encode()).hexdigest() == LEGACY_PROMPT_SHA
    assert documentary.prompt(*APOLLO, research='R' * 50, style='calm', creative_profile=None) == p


REFERENCE_PROFILES = ('lore_second_person', 'lore_history', 'human_story', 'invention_story', 'mechanism_teardown')


def test_five_distinct_profiles_from_the_owner_references():
    refs = {cp.PROFILES[p]['reference']['channel'] for p in REFERENCE_PROFILES}
    assert refs == {'Born in Lore', 'Rover Explains', 'Ink Explainer', 'Quill Explains', 'Exploded Works'}
    assert set(cp.PROFILES) == {*REFERENCE_PROFILES, 'developer_own_edit_v1'}
    keys = ('voice', 'hook_options', 'structure_options', 'devices', 'humour', 'visual_language', 'artwork', 'facts')
    assert all(all(p[k] for k in keys) for p in cp.PROFILES.values())
    assert len({json.dumps([p[k] for k in keys]) for p in cp.PROFILES.values()}) == len(cp.PROFILES)   # distinct
    assert all(set(p['devices']) <= set(cp.DEVICES) and set(p['artwork']) <= set(cp.ARTWORK_KINDS)
               for p in cp.PROFILES.values())
    with pytest.raises(ValueError, match='unknown creative writing profile'):
        cp.get('universal')


@pytest.mark.parametrize('pid', sorted(cp.PROFILES))
def test_profile_prompt_offers_options_without_quotas_or_the_global_genre_ban(pid):
    p = documentary.prompt(*APOLLO, research='evidence', creative_profile=pid)
    assert 'NOT a film, TV or comic channel' not in p
    assert 'nothing in it is a quota or a formula' in p and 'none is required' in p
    for banned in ('every 1-3 seconds', 'every clause', 'must include a joke', 'must include a callback'):
        assert banned not in p
    assert '"visual_intent"' in p and '"artwork_needs"' in p and 'otherwise ""' in p
    assert f'"id": "{pid}"' in p
    assert ('canon story' in p) == (cp.PROFILES[pid]['facts'] == 'canon')
    assert 'never fabricate quotes' in p or 'never invent canon' in p


def _answer(creative=True):
    beats = [{'id': f'b0{i}', 'text': t, 'purpose': pur, 'claims': ['c01'] if i == 1 else []}
             for i, (t, pur) in enumerate((('Your phone knows where you are.', 'hook'),
                                           ('Satellites send the time.', 'mechanism'),
                                           ('So the dot follows you.', 'outcome')), 1)]
    if creative:
        for b in beats:
            b.update(visual_intent='a lost driver glances at a glowing blue dot', visual='', devices=[],
                     artwork_needs=[], emotion='relief')
        beats[0]['devices'] = ['question']
        beats[0]['artwork_needs'] = [{'kind': 'environment', 'description': 'a night highway exit'}]
    return {'id': 'S1', 'title': 'The blue dot', 'hook_text': 'How does it know?', 'description': 'GPS.',
            'script': ' '.join(b['text'] for b in beats), 'beats': beats,
            'claims': [{'id': 'c01', 'text': 'GPS satellites broadcast time signals.'}]}


def test_creative_validation_checks_shape_not_quotas():
    assert documentary.validate(_answer(), 'S1', (5, 40), 'invention_story') == []
    plain = _answer(creative=False)
    assert documentary.validate(plain, 'S1', (5, 40)) == []                                  # legacy unchanged
    probs = documentary.validate(plain, 'S1', (5, 40), 'invention_story')
    assert any('visual_intent' in p for p in probs)
    bad = _answer()
    bad['beats'][1]['devices'] = ['explosion']
    bad['beats'][2]['artwork_needs'] = [{'kind': 'vibes', 'description': 'x'}]
    probs = documentary.validate(bad, 'S1', (5, 40), 'invention_story')
    assert any('devices' in p for p in probs) and any('artwork_needs' in p for p in probs)
    no_devices = _answer()
    for b in no_devices['beats']:
        b['devices'], b['artwork_needs'] = [], []
    assert documentary.validate(no_devices, 'S1', (5, 40), 'mechanism_teardown') == []       # no compulsory device


class FakeAI:
    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def __call__(self, text, **kw):
        self.prompts.append(text)
        return json.loads(json.dumps(self.answer))


@pytest.mark.parametrize('pid, kind', [('invention_story', 'factual'), ('lore_history', 'fiction'),
                                       ('lore_second_person', 'fiction'), ('mechanism_teardown', 'factual')])
def test_write_records_the_profile_and_keeps_canon_out_of_the_factual_pipeline(pid, kind):
    ai = FakeAI(_answer())
    job = documentary.write('GPS', 'S1', 6, ask=ai, creative_profile=pid)
    assert job['creative_writing_profile'] == pid and job['topic_kind'] == kind
    assert job['writer']['prompt_revision'] == cp.PROFILE_REVISION
    assert job['broll'] == ['', '', '']                     # imagined pictures never become archive search hints
    legacy = documentary.write('GPS', 'S1', 6, ask=FakeAI(_answer(creative=False)))
    assert 'creative_writing_profile' not in legacy and legacy['topic_kind'] == 'factual'
    assert legacy['writer']['prompt_revision'] == documentary.PROMPT_REVISION


def test_setup_lists_exactly_the_writing_profiles():
    assert set(presets.WRITING_PROFILES) == set(cp.PROFILES)


def test_channel_preferences_select_a_profile_explicitly_and_default_to_none(tmp_path):
    base = {'voice': 'kokoro_michael', 'styles': {'explainer': 1}}
    assert 'writing_profile' not in presets.normalise(base)
    assert presets.resolve(base)['writing_profile'] is None
    chosen = presets.normalise({**base, 'writing_profile': 'human_story'})
    assert chosen['writing_profile'] == 'human_story' and presets.resolve(chosen)['writing_profile'] == 'human_story'
    with pytest.raises(ValueError):
        presets.normalise({**base, 'writing_profile': 'viral_formula'})
    saved = presets.choose(tmp_path, {**base, 'writing_profile': 'lore_history'})
    assert saved['writing_profile'] == 'lore_history' and presets.current(tmp_path)['writing_profile'] == 'lore_history'


def test_editorial_keeps_creative_fields_only_for_profile_jobs():
    pro = {'id': 'S1', 'title': 't', 'hook_text': 'h', 'script': 'a b c', 'beats': [], 'claims': []}
    crit = {'defects': [], 'revision_requests': []}
    assert 'visual_intent' not in editorial_v2.revise_prompt(pro, crit, 50)
    assert 'visual_intent' in editorial_v2.revise_prompt({**pro, 'creative_writing_profile': 'human_story'}, crit, 50)
    rubric = {'weights': {'hook': 1}}
    assert 'creative_profile' not in editorial_v2.critic_prompt(pro, rubric)
    assert 'Human life and science' in editorial_v2.critic_prompt({**pro, 'creative_writing_profile': 'human_story'},
                                                                   rubric)


# ---------------------------------------------------------------- DOE (owner decision 1 Dec 2026)
# prompts of the five accepted P1 profiles at f9195af: adding DOE must not change them
P1_PROFILE_PROMPT_SHA = {
    'lore_second_person': '419b30656308e907a6040a2171a9b0a477b4794d6d480a4fb05e839dfe23ae76',
    'lore_history': '4671529c091720e2a79f6b40f3a2e4a330577e704f4caeb43099707bfac15155',
    'human_story': '47d6245f789549bfbeea67a75f8e0d598a5afc2fd7422d09fce22fe2bdc4372b',
    'invention_story': '95c767dcf7c4c09e65fde31add65e0d82812a8121e4cd46ff841555c5b787c0d',
    'mechanism_teardown': 'cb82f04a42210b7444a746c080a5ff6ec599eb90e5bfad4f9506ec4016af1e40',
}


@pytest.mark.parametrize('pid', REFERENCE_PROFILES)
def test_accepted_p1_profile_prompts_are_unchanged_by_doe(pid):
    p = documentary.prompt('X', 'S1', 60, research='R', creative_profile=pid)
    assert hashlib.sha256(p.encode()).hexdigest() == P1_PROFILE_PROMPT_SHA[pid]


def test_doe_profile_focuses_on_consequences_with_labelled_hypotheticals():
    doe = cp.get('developer_own_edit_v1')
    assert doe['facts'] == 'canon' and doe['hypotheticals'] is True
    for word in ('decisions', 'consequences', 'moral conflicts', 'transformations', 'Not a biography'):
        assert word in doe['scope']
    p = documentary.prompt('Spider-Man', 'S1', 75, research='R', creative_profile='developer_own_edit_v1')
    assert 'signposted in the narration itself' in p and '"mode": "canon|analysis|hypothetical"' in p
    assert '"basis": "canon|hypothetical"' in p and 'own original identity' in p
    assert 'Rover Explains' in p and 'not quotas' in p


def _doe_answer():
    a = _answer()
    for b, mode in zip(a['beats'], ('canon', 'analysis', 'hypothetical')):
        b['mode'] = mode
    a['claims'] = [{'id': 'c01', 'text': 'He let the thief pass.', 'basis': 'canon',
                    'source': 'Amazing Fantasy #15 (1962)'},
                   {'id': 'c02', 'text': 'Had he stopped him, the story would differ.', 'basis': 'hypothetical'}]
    return a


def test_doe_requires_modes_and_claim_basis_with_source_work():
    assert documentary.validate(_doe_answer(), 'S1', (5, 40), 'developer_own_edit_v1') == []
    bad = _doe_answer()
    del bad['beats'][2]['mode']
    bad['claims'][0]['source'] = ''
    bad['claims'][1]['basis'] = 'maybe'
    probs = documentary.validate(bad, 'S1', (5, 40), 'developer_own_edit_v1')
    assert any('"mode"' in p for p in probs) and any('names its source work' in p for p in probs)
    assert any('"basis"' in p for p in probs)
    assert documentary.validate(_answer(), 'S1', (5, 40), 'lore_history') == []        # other profiles unchanged


def test_doe_jobs_are_fiction_and_selectable_by_channel():
    job = documentary.write('Spider-Man', 'S1', 6, ask=FakeAI(_doe_answer()), creative_profile='developer_own_edit_v1')
    assert job['topic_kind'] == 'fiction' and job['creative_writing_profile'] == 'developer_own_edit_v1'
    prefs = presets.normalise({'voice': 'kokoro_michael', 'styles': {'cinematic': 1},
                               'writing_profile': 'developer_own_edit_v1'})
    assert presets.resolve(prefs)['writing_profile'] == 'developer_own_edit_v1'
