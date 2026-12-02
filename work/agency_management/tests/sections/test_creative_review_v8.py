"""Phase 8.7 (Q01-Q08): the creative review scores on the server, never passes without evidence (voice/audio need the
owner's listening record for this exact narration), keeps facts/rights/technical as separate hard gates, routes
repairs by root cause, and the release gate refuses missing, stale or failed creative evidence for v2 videos only."""
import json

import pytest

from sections.review import creative_v2 as cq
from sections.setup import profile

RUBRIC = profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'en')['payload']['creative_rubric']
GOOD_GATES = {'technical': True, 'rights': [], 'facts': [], 'listened': (True, 'owner listened'), 'evidence': []}


def answer(r=5, defects=(), **ratings):
    rs = {k: {'rating': ratings.get(k, r), 'reason': 'x', 'evidence': []} for k in cq.DIMENSIONS}
    return {'ratings': rs, 'defects': list(defects), 'hard_gates': {}, 'verdict': 'PASS'}


def defect(sev='high', cause='asset', **kw):
    return {'id': 'D1', 'start': 1.0, 'end': 2.0, 'shot_id': 'b01-s01', 'beat_id': 'b01', 'severity': sev,
            'root_cause': cause, 'what': 'x', 'fix_hint': 'y', **kw}


def test_score_is_computed_on_the_server_from_weighted_anchors():
    s = cq.score(answer(5), RUBRIC, GOOD_GATES)
    assert s['total'] == 100 and s['decision'] == 'PASS'
    s = cq.score(answer(4, story=5, visual_storytelling=5), RUBRIC, GOOD_GATES)
    assert s['total'] == pytest.approx(20 + 25 + 15 * .8 * 3 + 5 * .8 * 2) and s['decision'] == 'PASS'
    assert cq.score(answer(5, captions=2), RUBRIC, GOOD_GATES)['decision'] == 'REVISE', 'one dimension below 3'
    assert cq.score(answer(5, defects=[defect()]), RUBRIC, GOOD_GATES)['decision'] == 'REVISE', 'a high defect'
    assert cq.score(answer(4, editing=3, visual_storytelling=3), RUBRIC, GOOD_GATES)['decision'] == 'REVISE', 'below 85'


def test_no_listening_no_voice_score_and_the_reviewer_cannot_claim_it():
    s = cq.score(answer(5), RUBRIC, {**GOOD_GATES, 'listened': (False, 'owner has not listened')})
    assert s['decision'] == 'UNVERIFIABLE' and set(s['unverified']) == {'voice', 'audio'} and s['total_raw'] == 80
    assert s['total'] == 100.0, '28 Nov: the total is over the judged dimensions; the decision still needs listening'
    assert cq.score(answer(5, voice=None), RUBRIC, GOOD_GATES)['decision'] == 'UNVERIFIABLE'
    assert cq.score(answer(5), RUBRIC, {**GOOD_GATES, 'evidence': ['no hook frames']})['decision'] == 'UNVERIFIABLE'
    hurt = answer(5, voice=None)
    hurt["defects"] = [{"id": "D1", "severity": "high", "root_cause": "graphic", "start": 1.0}]
    assert cq.score(hurt, RUBRIC, GOOD_GATES)["decision"] == "REVISE", "unheard voice never hides a serious defect"


@pytest.mark.parametrize('gates,flag', [({'technical': False}, 'technical'), ({'rights': ['licence unknown']}, 'rights'),
                                        ({'facts': ['c03 is not verified']}, 'facts')])
def test_hard_gates_hold_whatever_the_score(gates, flag):
    s = cq.score(answer(5), RUBRIC, {**GOOD_GATES, **gates})
    assert s['decision'] == 'HOLD' and any(flag in h for h in s['hard_failures'])
    a = answer(5)
    a['hard_gates'] = {'misleading_imagery': True}
    assert cq.score(a, RUBRIC, GOOD_GATES)['decision'] == 'HOLD'


def test_repairs_are_routed_by_root_cause_and_a_good_photo_is_never_banned_for_an_edit_problem():
    plan = cq.route(answer(4, defects=[defect(cause='asset'), defect(cause='crop', id='D2'), defect(cause='voice', id='D3'),
                                         defect(cause='captions', id='D4', severity='low')]))
    assert [d['id'] for d in plan['automatic']] == ['D1', 'D3']
    assert plan['owner'] == {'render': ['D2']}, 'crop is a render repair; low defects route nowhere'


def test_validation_requires_every_dimension_and_typed_defects():
    assert cq.validate(answer(5)) == []
    bad = answer(5)
    del bad['ratings']['audio']
    assert 'audio' in cq.validate(bad)[0]
    assert cq.validate(answer(5, story=7))
    assert cq.validate(answer(5, defects=[defect(cause='vibes')]))


def write(folder, name, data):
    (folder / name).write_text(json.dumps(data), encoding='utf-8')


def test_owner_listening_must_cover_this_exact_narration_and_leave_nothing_open(tmp_path):
    write(tmp_path, 'narration_manifest.json', {'narration_sha256': 'n1', 'segments': [{'id': 'b01-01', 'audio_sha256': 'a1'}]})
    write(tmp_path, 'alignment.json', {'flags': [], 'segments': []})
    assert not cq.owner_listened(tmp_path)[0]
    write(tmp_path, 'voice_listening.json', {'checks': [{'segment': 'all', 'term': 'delivery', 'verdict': 'ok', 'audio_sha256': 'n0'}]})
    assert 'another narration' in cq.owner_listened(tmp_path)[1]
    write(tmp_path, 'voice_listening.json', {'checks': [{'segment': 'all', 'term': 'delivery', 'verdict': 'ok', 'audio_sha256': 'n1'}]})
    assert cq.owner_listened(tmp_path)[0]
    write(tmp_path, 'alignment.json', {'flags': [{'kind': 'needs_listening', 'segment': 'b01-01', 'term': 'Haise',
                                                  'severity': 'unverified'}], 'segments': []})
    assert 'still open' in cq.owner_listened(tmp_path)[1]


def test_release_needs_a_current_creative_pass_for_v2_only(tmp_path):
    (tmp_path / 'video.mp4').write_bytes(b'v1')
    assert cq.release_problems(tmp_path, 'x') == [], 'legacy videos keep their existing release rules'
    write(tmp_path, 'creative_profile.json', {'profile_id': 'documentary_v2'})
    assert 'no creative_qc.json' in cq.release_problems(tmp_path, 'd1')[0]
    rec = {'video_sha256': 'd1', 'inputs': cq.fingerprints(tmp_path), 'score': {'decision': 'PASS'}}
    write(tmp_path, cq.FILE, rec)
    assert cq.release_problems(tmp_path, 'd1') == []
    assert 'another render' in cq.release_problems(tmp_path, 'd2')[0]
    write(tmp_path, 'timeline_v2.json', {'changed': True})
    assert 'inputs changed' in cq.release_problems(tmp_path, 'd1')[0]
    write(tmp_path, cq.FILE, {**rec, 'inputs': cq.fingerprints(tmp_path), 'score': {'decision': 'UNVERIFIABLE'}})
    assert 'UNVERIFIABLE' in cq.release_problems(tmp_path, 'd1')[0]


def test_preflight_includes_the_creative_gate():
    import inspect
    from studio import preflight
    assert 'creative_v2.release_problems(folder, digest)' in inspect.getsource(preflight._evidence)


def test_v2_section_gates_judge_v2_artifacts_not_legacy_files(tmp_path):
    """Pilot 26 Nov: the visuals stage succeeded but the pictures gate demanded the legacy plan.json."""
    from sections.base import CheckContext, evaluate
    write(tmp_path, 'creative_profile.json', {'profile_id': 'documentary_v2'})
    write(tmp_path, 'asset_decisions.json', {'shots': [{'shot_id': 'b01-s01', 'selected': None,
                                                        'fallback': {'kind': 'graphic'}}], 'unfilled_beats': []})
    assert evaluate('pictures', CheckContext(tmp_path, stage='visuals')).ok
    write(tmp_path, 'asset_decisions.json', {'shots': [{'shot_id': 'b03-s01', 'selected': None, 'fallback': {'kind': 'unfilled'}}],
                                             'unfilled_beats': ['b03']})
    r = evaluate('pictures', CheckContext(tmp_path, stage='visuals'))
    assert any(p.severity == 'hold' and 'b03' in p.what for p in r.problems)
    write(tmp_path, 'asset_decisions.json', {'shots': [{'shot_id': 'b01-s01', 'selected': {'path': 'x.jpg', 'depiction': 'same_type_example',
                                                                                         'context_label': ''}}], 'unfilled_beats': []})
    assert any('depiction' in p.what for p in evaluate('pictures', CheckContext(tmp_path, stage='visuals')).problems)
    (tmp_path / 'video.mp4').write_bytes(b'v')
    write(tmp_path, 'qc.json', {'pass': True, 'video_sha256': 'h'})
    write(tmp_path, 'upload.json', {'ready': True})
    write(tmp_path, 'media_probe.json', {'video_sha256': 'h'})
    r = evaluate('review', CheckContext(tmp_path, stage='review'))
    assert any('creative_qc.json' in p.what for p in r.problems), 'no legacy review.json demanded, the creative review is'
    write(tmp_path, cq.FILE, {'video_sha256': 'h', 'score': {'decision': 'PASS'}})
    assert evaluate('review', CheckContext(tmp_path, stage='review')).ok


def test_automated_voice_evidence_rates_voice_and_audio_4_never_5_and_says_so():
    s = cq.score(answer(5, voice=None, audio=None), RUBRIC, {**GOOD_GATES, 'listened': ('automated', 'automated evidence')})
    assert s['ratings']['voice'] == 4 and s['ratings']['audio'] == 4 and s['voice_basis'] == 'automated'
    assert 'voice' not in s['unverified'] and s['decision'] in ('PASS', 'REVISE')
    s = cq.score(answer(5), RUBRIC, {**GOOD_GATES, 'listened': (None, 'a name needs a listener')})
    assert s['decision'] == 'UNVERIFIABLE' and s['voice_basis'] == 'unverified'
