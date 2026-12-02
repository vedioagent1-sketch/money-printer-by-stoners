"""Phase 8.10c editorial intelligence: no endless editorial loop, targeted repairs, a justified recovery action, and a
diagnostic render for qualification samples that can never be packaged, approved or released. No AI, no network."""
import json

import pytest

from sections.setup import profile
from sections.writing import editorial_guard as guard, editorial_v2
from tests.sections.test_writing_v8 import FakeAI, critique, fc_answer, snap, writer_answer

APOLLO = ("On Apollo 13, carbon dioxide reached dangerous levels in the lunar module. The command module's square air "
          "scrubbers didn't fit the lunar module's round openings. The ground team designed an adapter from plastic bags, "
          "cardboard and tape to connect one to the lunar module's system. The crew installed the first one, and within "
          "minutes carbon dioxide levels dropped significantly.")


def test_story_complexity_is_measured_against_the_duration():
    five = {'script': APOLLO, 'claims': [{'id': f'c0{i}'} for i in range(1, 6)]}
    cx = guard.complexity(five, 22)
    assert cx['limits'] == {'claims': 4, 'sentences': 4, 'names': 5, 'sentence_words': 24}
    assert cx['flags'] == ['claims: 5 (a 22-second video holds 4)']
    assert guard.complexity(five, 30)['flags'] == [], 'the same story fits 30 seconds'
    assert 'Clark Kent' in guard.names('In 1946, Clark Kent recalls a boy. Listeners learn the caller is Chuck Riggs.')


def test_a_revision_changes_only_the_quoted_beats():
    beats = [{'id': 'b01', 'text': 'Carbon dioxide rose.'}, {'id': 'b02', 'text': 'The scrubbers did not fit.'},
             {'id': 'b03', 'text': 'The crew built an adapter.'}]
    crit = {'defects': [{'quote': 'scrubbers did not fit'}]}
    assert guard.affected_beats(beats, crit) == ['b02']
    keep = ['b01', 'b03']
    assert guard.untouched_problems(beats, keep, 'Carbon dioxide rose. The filters were square. The crew built an adapter.') == []
    bad = guard.untouched_problems(beats, keep, 'CO2 rose fast. The filters were square. The crew built an adapter.')
    assert bad and 'b01' in bad[0]
    assert guard.affected_beats(beats, {'defects': [{'quote': 'not in any beat'}]}) is None, 'cannot localise: free'
    pro = {'title': 'Square peg', 'hook_text': 'Dangerous air'}
    title_only = {'defects': [{'quote': 'Square peg'}]}
    guard.mark_title_quotes(pro, title_only)
    assert guard.affected_beats(beats, title_only) == [], 'a title defect touches no beat'


def test_the_reviser_is_rejected_when_it_rewrites_an_unquoted_beat():
    w = writer_answer()
    quote = w['beats'][1]['text'][:30]
    weak = critique({}, [{'severity': 'medium', 'dimension': 'clarity', 'quote': quote, 'what': 'vague', 'fix_hint': 'plain'},
                         {'severity': 'medium', 'dimension': 'hook', 'quote': w['title'], 'what': 'x', 'fix_hint': 'y'},
                         {'severity': 'medium', 'dimension': 'story', 'quote': w['title'], 'what': 'x', 'fix_hint': 'y'}])
    rewritten = json.loads(json.dumps(w))
    first = rewritten['beats'][0]['text']
    rewritten['beats'][0]['text'] = first.replace(first.split()[2], 'reportedly', 1)
    rewritten['script'] = ' '.join(b['text'] for b in rewritten['beats'])
    ai = FakeAI(weak, weak, rewritten, w, critique(5), critique(5))
    pro = {'id': 'S1', 'lang': 'en', **w, 'claims': fc_answer()['claims']}
    final, record, _ = editorial_v2.run(pro, snap(), lambda c: fc_answer(script=c['script']), ask=ai)
    revise_prompt, _ = ai.calls[2]
    assert 'TARGETED' in revise_prompt and '"change_only_beats": ["b02"]' in revise_prompt
    assert 'must stay word for word' in ai.calls[3][0], 'the corrective retry quotes the untouched-beat rule'
    assert record['decision'] == 'PASS' and record['ai_calls']['revise'] == 1


def test_a_script_already_judged_is_not_judged_again_and_repairs_are_bounded_per_job(tmp_path):
    w = writer_answer()
    pro = {'id': 'S1', 'lang': 'en', **w, 'claims': fc_answer()['claims']}
    weak = critique({}, [{'severity': 'medium', 'dimension': d, 'quote': 'zzz', 'what': 'x', 'fix_hint': 'y'}
                         for d in ('hook', 'story', 'clarity')])
    h = editorial_v2.script_digest(w['script'])
    (tmp_path / guard.LEDGER).write_text(json.dumps({'runs': [
        {'critic_revision': editorial_v2.CRITIC_REVISION, 'repairs': 3,
         'rounds': [{'attempt': 0, 'script_hash': h, 'critique': weak, 'score': editorial_v2.score(weak, {**editorial_v2.RUBRIC_V2, 'pass': 85})}]}]}))
    ai = FakeAI()
    with pytest.raises(editorial_v2.EditorialHold) as held:
        editorial_v2.run(pro, snap(), lambda c: pytest.fail('no revision'), ask=ai, folder=tmp_path)
    ev = held.value.evidence
    assert ai.calls == [], 'the same critic revision already judged this exact script: no AI call'
    assert ev['rounds'][0]['reused_from_ledger'] and '3 of 3 since the last operator input' in ev['stopped']
    runs = json.loads((tmp_path / guard.LEDGER).read_text())['runs']
    assert len(runs) == 2 and runs[-1]['recovery']['action'] == ev['recovery']['action']


def test_recovery_names_a_justified_next_step():
    def rnd(total, sev=None, kind='craft'):
        return {'attempt': 0, 'script_hash': 'h', 'score': {'total': total, 'ratings': {'clarity': 3, 'payoff': 5}},
                'critique': {'defects': [{'severity': sev, 'kind': kind}] if sev else []}}
    calm = {'flags': []}
    assert guard.recovery([rnd(82)], calm, {'runs': []}, True)['action'] == 'targeted_operator_revision'
    r = guard.recovery([rnd(82)], calm, {'runs': []}, True)
    assert r['repeated_low_dimensions'] == ['clarity'] and r['diagnostic_render_available']
    assert guard.recovery([rnd(82)], {'flags': ['claims: 4']}, {'runs': []}, True)['action'] == 'simplify_angle'
    assert guard.recovery([rnd(70)], calm, {'runs': []}, False)['action'] == 'simplify_angle'
    two = {'runs': [{'recovery': {'action': 'simplify_angle'}}] * 2}
    assert guard.recovery([rnd(72)], calm, two, True)['action'] == 'new_topic'
    fact = guard.recovery([rnd(80, 'critical', 'factual')], calm, {'runs': []}, True)
    assert fact['action'] == 'fix_facts' and not fact['diagnostic_render_available']
    assert not guard.recovery([rnd(80, 'high')], calm, {'runs': []}, True)['diagnostic_render_available']
    assert not guard.recovery([rnd(82)], calm, {'runs': []}, False)['diagnostic_render_available'], 'samples only'


def test_the_critic_is_duration_aware_and_kinds_are_checked():
    rubric = {**editorial_v2.RUBRIC_V2, 'pass': 85}
    p = editorial_v2.critic_prompt({'script': APOLLO}, rubric, seconds=22, complexity={'flags': ['claims: 4']},
                                   earlier=[['say what the canisters do']])
    assert 'DURATION: this is a 22-second video (46-60 spoken words)' in p and 'say what the canisters do' in p
    ok = critique(4)
    assert editorial_v2.validate_critique(ok, rubric) == []
    no_kind = critique(4); no_kind['defects'] = [{'severity': 'low', 'quote': 'q', 'dimension': 'hook'}]
    assert 'kind' in editorial_v2.validate_critique(no_kind, rubric)[0]
    pref = critique(4, [{'severity': 'critical', 'kind': 'preference', 'quote': 'q', 'dimension': 'hook'}])
    assert 'never critical or high' in editorial_v2.validate_critique(pref, rubric)[0]


@pytest.fixture
def diagnostic(tmp_path):
    """A qualification sample folder locked as DIAGNOSTIC from a held review's best fact-checked candidate."""
    folder = tmp_path / 'S1'
    profile.write_snapshot(folder, {'profile': 'documentary_v2', 'topic_kind': 'factual', 'sample_seconds': [18, 26]}, 'en')
    w = writer_answer()
    best = {'id': 'S1', 'lang': 'en', **w, 'claims': fc_answer()['claims']}
    evidence = {'decision': 'REVISE', 'score': {'total': 82.0}, 'recovery': {'action': 'targeted_operator_revision'}}
    pro, rec, beats, marker = editorial_v2.diagnostic_lock(best, evidence)
    for name, data in (('pro_job.json', pro), (editorial_v2.EDITORIAL, rec), (editorial_v2.BEATS, beats),
                       (editorial_v2.DIAGNOSTIC, marker)):
        (folder / name).write_text(json.dumps(data))
    return folder, rec, marker


def test_a_diagnostic_record_runs_production_stages_only_for_a_marked_sample(diagnostic):
    folder, rec, marker = diagnostic
    assert rec['decision'] == 'DIAGNOSTIC' and marker['editorial_status'] == 'HELD' and marker['never_publish']
    assert marker['release_authorization'] is None and 'Not a qualified production video' in marker['note']
    assert editorial_v2.lock_problem(folder, diagnostic_ok=True) is None
    assert 'did not pass' in editorial_v2.lock_problem(folder), 'any other caller still sees a failed review'
    (folder / editorial_v2.DIAGNOSTIC).unlink()
    assert 'marked qualification sample' in editorial_v2.lock_problem(folder, diagnostic_ok=True)


def test_a_diagnostic_render_is_never_packaged_approved_or_released(diagnostic, monkeypatch):
    from sections.engine.context import Hold
    from sections.publish import run as publish
    from studio import preflight, release
    folder, _, _ = diagnostic
    ctx = type('C', (), {'dir': folder})()
    with pytest.raises(Hold, match='never packaged'):
        publish.package(ctx)
    with pytest.raises(ValueError, match='never packaged, approved or released'):
        preflight.approve(folder, 'youtube')
    (folder / 'video.mp4').write_bytes(b'x' * 10)
    with pytest.raises(release.Blocked, match='never packaged'):
        release.intend(folder, folder / 'video.mp4', 'slot', 'title')
    (folder / editorial_v2.DIAGNOSTIC).unlink()
    assert editorial_v2.diagnostic_problem(folder), 'the DIAGNOSTIC record alone still blocks'


def test_the_editorial_stage_holds_when_the_job_ai_budget_is_used(tmp_path):
    from studio import stages_v2
    studio_dir = tmp_path / '_studio'
    studio_dir.mkdir()
    old = [{'video': 'S9', 'stage': 'editorial', 'at': '2026-11-27T09:00:00'}] * 100
    new = [{'video': 'S9', 'stage': 'editorial', 'at': '2026-11-27T12:00:00'}] * stages_v2.AI_CALLS_PER_ATTEMPT
    (studio_dir / 'usage.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in old + new))
    folder = tmp_path / 'S9'
    folder.mkdir()
    ctx = type('C', (), {'dir': folder, 'cfg': type('Cfg', (), {'studio_dir': studio_dir})()})()
    assert 'AI usage budget used (160 of 60' in stages_v2._ai_budget_problem(ctx, 'S9')
    (folder / 'interventions.jsonl').write_text(json.dumps({'at': '2026-11-27T11:00:00', 'kind': 'qualification input revision'}) + '\n')
    assert 'AI usage budget used (60 of 60 calls for S9 since the last operator input)' in stages_v2._ai_budget_problem(ctx, 'S9')
    (folder / 'interventions.jsonl').write_text(json.dumps({'at': '2026-11-27T13:00:00', 'kind': 'qualification input revision'}) + '\n')
    assert stages_v2._ai_budget_problem(ctx, 'S9') is None, 'a new operator draft starts a new automatic budget'
    assert stages_v2._ai_budget_problem(ctx, 'S8') is None


def test_near_the_bar_two_independent_judgments_are_averaged_and_either_can_block():
    """Calibration (27 Nov): the same script scored 71, 76, 80 and 85. A lucky single pass no longer passes alone, a
    harsh outlier no longer fails alone; a severe defect or a rating below 3 from EITHER judge still blocks."""
    rubric = {**editorial_v2.RUBRIC_V2, 'pass': 85}
    lucky = critique({'hook': 4, 'clarity': 3, 'spoken': 4})
    strict = critique({'hook': 3, 'story': 4, 'clarity': 4, 'spoken': 3, 'originality': 4, 'payoff': 3})
    assert editorial_v2.score(lucky, rubric)['decision'] == 'PASS'
    merged, v = editorial_v2.combine(lucky, strict, rubric)
    assert v['judge_totals'] == [87.0, 73.0] and v['total'] == 80.0 and v['decision'] == 'REVISE'
    good = critique(5)
    assert editorial_v2.combine(good, critique(4), rubric)[1]['decision'] == 'PASS'
    two = critique({'payoff': 2})
    assert editorial_v2.combine(good, two, rubric)[1]['decision'] == 'REVISE', 'a high weakness from either judge blocks'
    sev = critique(5, [{'severity': 'high', 'quote': 'q', 'what': 'w', 'fix_hint': 'f'}])
    assert editorial_v2.combine(good, sev, rubric)[1]['decision'] == 'REVISE', 'a severe defect from either judge blocks'
    assert len(merged['judges']) == 2


def test_the_director_learns_which_shots_no_archive_could_fill():
    """27 Nov Apollo: three plans asked again for a "Mission Report passage" photo; the director now sees the failed
    shot, what it asked for and the reviewer's reasons, plus what was accepted elsewhere."""
    from sections.planning import director
    from studio import stages_v2
    plan = {'shots': [{'shot_id': 'b01-s02', 'role': 'authentic_photo', 'query': 'Apollo 13 Mission Report passage',
                       'must_show': 'the original report passage'},
                      {'shot_id': 'b03-s02', 'role': 'authentic_photo', 'query': 'Apollo 13 mailbox', 'must_show': 'rig'}]}
    decisions = {'shots': [
        {'shot_id': 'b01-s02', 'selected': None, 'fallback': {'kind': 'unfilled'},
         'candidates': [{'critic': {'verdict': 'reject', 'reason': 'The required mission report passage is absent.'}}]},
        {'shot_id': 'b02-s02', 'selected': None, 'fallback': {'kind': 'graphic'}, 'candidates': []},
        {'shot_id': 'b03-s02', 'selected': {'title': 'Interior view of "mail box"'}, 'candidates': []}]}
    failed = stages_v2.failed_shots(decisions, plan)
    assert [f['shot_id'] for f in failed] == ['b01-s02'], 'filled shots and planned graphics are not failures'
    assert failed[0]['why_refused'] == ['The required mission report passage is absent.']
    assert failed[0]['accepted_elsewhere'] == ['Interior view of "mail box"']
    snapshot = profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'en')
    p = director.prompt({'title': 't', 'claims': []}, [], snapshot, [], failed)
    assert 'previously_failed_shots' in p and 'Do not plan the same kind of shot again' in p
    assert 'previously_failed_shots' not in director.prompt({'title': 't', 'claims': []}, [], snapshot, [])
    assert director.PROMPT_REVISION == 'p4-director-8'


def test_rejected_wording_is_never_reintroduced_and_required_wording_is_kept():
    rules = {'rejected_wording': [r'^captain america punched hitler', r'despite the threats'],
             'required_wording': {'hook_text': ['cover']}}
    bad = {'hook_text': 'Captain America punched Hitler before Pearl Harbor', 'script': 'Despite the threats, it sold.'}
    probs = guard.wording_problems(bad, rules)
    assert any('already rejected' in p and 'hook_text' in p for p in probs)
    assert any('script uses wording' in p for p in probs) and any('must say "cover"' in p for p in probs)
    good = {'hook_text': 'The comic cover that punched Hitler', 'script': 'It sold nearly one million copies.'}
    assert guard.wording_problems(good, rules) == [] and guard.wording_problems(bad, {}) == []


def test_precheck_catches_length_names_coverage_attribution_and_rejected_wording():
    job = {'script': 'A comic cover showed it. Simon got letters.', 'hook_text': 'A cover',
           'claims': [{'id': 'c01', 'text': 'x'}, {'id': 'c02', 'text': 'y', 'attribution_required': True},
                      {'id': 'c03', 'text': 'z'}],
           'beats': [{'id': 'b01', 'text': 'A comic cover showed it.', 'claims': ['c01']},
                     {'id': 'b02', 'text': 'Simon got letters.', 'claims': ['c02']}],
           'rejected_wording': [r'punched hitler before'], 'required_wording': {'hook_text': ['cover']}}
    r = guard.precheck(job, 50, (100, 115))
    assert not r['ok'] and r['estimated_seconds'] == round(r['words'] / guard.WORDS_PER_SECOND, 1)
    assert any('words:' in p for p in r['problems']) and 'claim c03 is in no beat' in r['problems']
    assert any('claim c02 is a reported account' in p for p in r['problems'])
    job['beats'][1]['text'] = 'Simon later recalled letters.'
    assert not any('reported account' in p for p in guard.precheck(job, 50)['problems'])


def test_rubric_v2_ratings_follow_the_filed_weaknesses_by_fixed_anchors():
    """Owner, 28 Nov (rubric v2): every deduction is a quoted weakness with a fix; ratings follow fixed anchors; a
    preference or duration-scope wish is minor at most; one quote counts once per criterion; weak scripts still fail."""
    R = {**editorial_v2.RUBRIC_V2, 'pass': 85}
    assert sum(R['weights'].values()) == 100 and list(R['weights']) == [
        'hook', 'story', 'clarity', 'spoken', 'engagement', 'originality', 'payoff']

    def w(dim, sev, kind='craft', quote='q'):
        return {'dimension': dim, 'severity': sev, 'kind': kind, 'quote': quote, 'what': 'x', 'impact': 'i', 'fix_hint': 'f'}
    a = editorial_v2.anchored({'defects': [w('hook', 'low'), w('clarity', 'medium'), w('story', 'high', 'preference'),
                                           w('payoff', 'medium', quote='same'), w('payoff', 'medium', quote='Same')]}, R)
    assert a == {'hook': 4.0, 'story': 4.0, 'clarity': 3.0, 'spoken': 5.0, 'engagement': 5.0, 'originality': 5.0,
                 'payoff': 3.0}, 'preference capped at low; the same quote counted once'
    unbacked = critique(5)
    unbacked['ratings']['clarity']['rating'] = 3
    probs = editorial_v2.validate_critique(unbacked, R)
    assert probs and 'needs a weakness filed under that criterion: clarity' in probs[0]
    scope_high = critique(5, [w('story', 'high', 'scope')])
    assert 'never critical or high' in editorial_v2.validate_critique(scope_high, R)[0]
    # discrimination: minor issues pass, real problems do not, a single severe weakness always blocks
    assert editorial_v2.score(critique(5, [w('hook', 'low'), w('spoken', 'low')]), R)['decision'] == 'PASS'
    three_medium = critique(5, [w(d, 'medium') for d in ('hook', 'story', 'clarity')])
    assert editorial_v2.score(three_medium, R)['total'] == 78.0 and editorial_v2.score(three_medium, R)['decision'] == 'REVISE'
    one_high = critique(5, [w('payoff', 'high')])
    assert editorial_v2.score(one_high, R)['total'] == 94.0 and editorial_v2.score(one_high, R)['decision'] == 'REVISE'
