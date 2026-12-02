"""Phase 8.1 (W01-W05): documentary writer prompt, fact check with claim IDs, independent editorial lock with bounded
revisions, lock invalidation, strict AI output handling. Mock AI only - no subscription quota is used."""
import json

import pytest

from sections.common import AIOutputError, ask_json
from sections.facts import factcheck_v2
from sections.setup import profile
from sections.writing import documentary, editorial_v2

BEAT_TEXT = ['Apollo 13 had a problem no spare part could solve. Two days into the flight, an oxygen tank exploded and the crew moved into the small lunar module to survive.', 'There the danger was the air itself. Carbon dioxide was building up, and the square filter cartridges from the command module did not fit the round openings of the lunar module.', 'Engineers in Houston designed an adapter from parts the crew had on board: plastic bags, cardboard from the flight plan and tape. They read the steps up by radio, the crew built it, and the carbon dioxide level fell.', 'All three astronauts returned home safely on 17 April 1970, and the adapter became a lasting lesson in engineering with what you have.']
SCRIPT = ' '.join(BEAT_TEXT)
BEATS = [{'id': 'b01', 'text': BEAT_TEXT[0], 'purpose': 'hook', 'claims': ['c01'], 'visual': 'damaged service module'},
         {'id': 'b02', 'text': BEAT_TEXT[1], 'purpose': 'complication', 'claims': ['c02'], 'visual': 'square vs round'},
         {'id': 'b03', 'text': BEAT_TEXT[2], 'purpose': 'mechanism', 'claims': ['c03'], 'visual': 'mailbox adapter'},
         {'id': 'b04', 'text': BEAT_TEXT[3], 'purpose': 'outcome', 'claims': ['c04'], 'visual': 'splashdown'}]
CLAIMS = [{'id': f'c0{i}', 'text': t} for i, t in enumerate(['no spare part', 'filters did not fit', 'adapter designed', 'returned 17 April 1970'], 1)]
SRC = [{'url': 'https://www.nasa.gov/history/afj/ap13fj/15day4-mailbox.html', 'locator': 'Day 4',
        'excerpt': 'the crew built the mailbox adapter'}]
# what the factory downloads for SRC in these tests (no network): the excerpt and the claims' names and numbers
PAGE = {'ok': True, 'status': 200, 'final_url': SRC[0]['url'], 'ms': 1,
        'text': '<p>Day 4. The crew built the mailbox adapter. They returned on 17 April 1970.</p>'}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    from sections.facts import sources_v2
    monkeypatch.setattr(sources_v2, 'fetch_page', lambda url: dict(PAGE) if url == SRC[0]['url'] else
                        {'ok': False, 'status': 404, 'final_url': url, 'text': '', 'error': 'HTTP 404', 'ms': 1})


def writer_answer(**over):
    return {'id': 'S1', 'title': 'Apollo 13: the filters that did not fit', 'hook_text': 'No spare part could fix this',
            'script': SCRIPT, 'description': 'How a filter mismatch nearly ended Apollo 13.', 'tags': ['apollo13'],
            'brief': {'audience': 'curious adults', 'angle': 'engineering', 'takeaway': 'improvised engineering'},
            'claims': CLAIMS, 'beats': BEATS, 'pronunciation_terms': [{'term': 'Haise', 'spoken_hint': 'Haze'}],
            'evidence_needs': ['NASA photo of the adapter'], **over}


def fc_answer(script=SCRIPT, label='FACT', status='verified', sources=SRC, **over):
    return {'claims': [{'id': c['id'], 'claim': c['text'], 'label': label, 'status': status, 'sources': sources} for c in CLAIMS],
            'script': script, 'title': 'Apollo 13: the filters that did not fit', 'hook_text': 'No spare part could fix this',
            'changes': [], 'misleading': [], **over}


OLD_DIMS = {'hook_stakes': 'hook', 'structure': 'story', 'specificity': 'originality'}   # rubric v1 names in old tests
SEV = {4: 'low', 3: 'medium', 2: 'high', 1: 'critical', 0: 'critical'}


def critique(ratings=5, defects=(), verdict='ACCEPT'):
    """A rubric v2 critique. A rating below 5 is backed by a weakness of the anchored severity (rubric v2 requires it)."""
    from sections.writing import editorial_v2
    dims = list(editorial_v2.RUBRIC_V2['weights'])
    given = ratings if isinstance(ratings, dict) else {}
    rate = {d: (given.get(d, given.get(next((o for o, n in OLD_DIMS.items() if n == d), ''), 5))
                if isinstance(ratings, dict) else ratings) for d in dims}
    filed = [{'kind': 'craft', 'dimension': 'hook', 'what': 'w', 'fix_hint': 'f', 'quote': 'q', **d} for d in defects]
    auto = [{'kind': 'craft', 'dimension': d, 'severity': SEV[int(r)], 'quote': f'weak {d}', 'what': 'w', 'impact': 'i',
             'fix_hint': 'f'} for d, r in rate.items() if r < 5 and not any(x['dimension'] == d for x in filed)]
    return {'ratings': {d: {'rating': r, 'reason': 'r', 'quotes': []} for d, r in rate.items()},
            'defects': filed + auto, 'revision_requests': [], 'verdict': verdict}


def snap():
    return profile.snapshot({'profile': 'documentary_v2', 'topic_kind': 'factual'}, 'S1', 'en')


class FakeAI:
    """Replies in order; records every prompt and the options (provider preference)."""
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, prompt, **opts):
        self.calls.append((prompt, opts))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


# ---------------------------------------------------------------- W01
def test_documentary_prompt_is_topic_specific_not_the_film_channel():
    p = documentary.prompt('Apollo 13 carbon dioxide filters', 'S1', 50, 'en', ['Old title'])
    assert 'documentary writer for a factual channel' in p and 'NOT a film, TV or comic channel' in p
    assert 'hidden truth' not in p.lower().replace('do not write "hidden truth" content', '')
    assert '"spoken_words_range": [104, 138]' in p and 'Old title' in p
    from sections.pictures import provenance  # noqa: F401  (the legacy film prompt is untouched)
    import daily_writer
    assert 'hidden truth' in json.dumps(daily_writer.EXTRA_STYLES).lower() or 'theory' in json.dumps(daily_writer.EXTRA_STYLES)


def test_writer_answer_is_validated_strictly():
    assert documentary.validate(writer_answer(), 'S1', (40, 140)) == []
    bad = writer_answer(beats=BEATS[:3], hook_text='one two three four five six seven eight')
    problems = documentary.validate(bad, 'S1', (40, 140))
    assert any('exactly the full script' in p for p in problems) and any('2-7 words' in p for p in problems)
    assert any('spoken words' in p for p in documentary.validate(writer_answer(), 'S1', (200, 300)))
    job = documentary.write('Apollo 13', 'S1', 50, ask=FakeAI(writer_answer()))
    assert job['profile'] == 'documentary_v2' and job['topic_kind'] == 'factual' and job['writer']['prompt_revision']


# ---------------------------------------------------------------- fact check
def test_fact_check_fails_closed_on_unverified_or_unsourced_facts():
    ok = factcheck_v2.check({'script': SCRIPT, 'claims': CLAIMS}, ask=FakeAI(fc_answer()))
    assert ok['problems'] == []
    unknown = factcheck_v2.check({'script': SCRIPT, 'claims': CLAIMS}, ask=FakeAI(fc_answer(status='unknown')), max_repairs=0)
    assert unknown['problems'] and 'not verified' in unknown['problems'][0]
    no_url = factcheck_v2.check({'script': SCRIPT, 'claims': CLAIMS}, ask=FakeAI(fc_answer(sources=[{'url': 'nasa archive', 'locator': 'x'}])), max_repairs=0)
    assert no_url['problems']
    reported = factcheck_v2.check({'script': SCRIPT, 'claims': CLAIMS}, ask=FakeAI(fc_answer(label='REPORTED', status='unknown', sources=[])), max_repairs=0)
    assert reported['problems'] and 'no factual basis remains' in reported['problems'][0]


# ---------------------------------------------------------------- W02 / W04 / editorial lock
def test_good_script_is_locked_with_hashes_and_beats():
    ai = FakeAI(critique(5), critique(5))          # near the bar: two independent judgments
    pro = {'id': 'S1', 'lang': 'en', **{k: v for k, v in writer_answer().items() if k != 'claims'}, 'claims': fc_answer()['claims']}
    final, record, beats = editorial_v2.run(pro, snap(), lambda c: pytest.fail('no recheck needed'), ask=ai)
    assert record['decision'] == 'PASS' and record['score']['total'] == 100.0
    assert record['inputs']['script_hash'] == editorial_v2.script_digest(SCRIPT) and len(beats['beats']) == 4
    assert ai.calls[0][1].get('prefer') == 'codex', 'the critic prefers the other subscription than the writer'
    assert ai.calls[1][1].get('prefer') == 'claude' and record['score']['judge_totals'] == [100.0, 100.0]


def test_sensational_hook_is_revised_then_held_when_not_fixed():
    bad = critique(4, [{'severity': 'critical', 'quote': 'saved by duct tape alone', 'what': 'single-cause exaggeration', 'fix_hint': 'name the team'}])
    rechecks = []
    pinned = 'https://example.invalid/original-research'

    def recheck(candidate):
        if not rechecks:
            assert candidate['claims'][0]['research_urls'] == [pinned]
        rechecks.append(candidate['script'])
        return fc_answer(script=candidate['script'])
    ai = FakeAI(bad, writer_answer(), bad)        # 68 < CONFIRM_FROM: one judgment per round
    pro = {'id': 'S1', 'lang': 'en', **writer_answer(), 'claims': fc_answer()['claims']}
    pro['claims'][0]['research_urls'] = [pinned]
    with pytest.raises(editorial_v2.EditorialHold, match='HOLD: best editorial score 68.0') as held:
        editorial_v2.run(pro, snap(), recheck, ask=ai)
    ev = held.value.evidence
    assert len(ev['rounds']) == 2 and ev['rounds'][-1]['critique']['defects'][0]['severity'] == 'critical'
    # Phase 8.10c: a revision that does not beat the best score stops the loop (no second, identical rewrite)
    assert ev['stopped'].startswith('stagnant') and ev['recovery']['action'] in ('simplify_angle', 'targeted_operator_revision')
    assert len(rechecks) == 1 and len(ai.calls) == 3, 'one revision, fact-checked, then hold (bounded, stagnant)'
    assert held.value.best_pro is not None and ev['ai_calls'] == {'critic': 2, 'critic_reused': 0, 'revise': 1, 'factcheck': 1}


def test_generic_ending_is_quoted_and_a_revision_can_pass():
    weak = critique({'hook_stakes': 5, 'structure': 4, 'clarity': 4, 'specificity': 4, 'spoken': 4, 'payoff': 2},
                    [{'severity': 'high', 'quote': 'Would you have trusted duct tape?', 'what': 'generic debate ending', 'fix_hint': 'end on the outcome'}])
    ai = FakeAI(weak, weak, writer_answer(), critique(5), critique(5))
    pro = {'id': 'S1', 'lang': 'en', **writer_answer(), 'claims': fc_answer()['claims']}
    final, record, _ = editorial_v2.run(pro, snap(), lambda c: fc_answer(script=c['script']), ask=ai)
    first = record['rounds'][0]
    assert first['score']['decision'] == 'REVISE' and first['critique']['defects'][0]['quote'].startswith('Would you')
    assert record['decision'] == 'PASS' and len(record['rounds']) == 2
    # the critic and the reviser ask for the stronger model (27 Nov: the smallest one judged 82-point drafts at 56)
    assert [o.get('model') for _, o in ai.calls] == [editorial_v2.MODEL] * 5 and editorial_v2.MODEL == 'claude-sonnet-5-5'
    assert [o.get('prefer') for _, o in ai.calls] == ['codex', 'claude', 'claude', 'codex', 'claude'], 'two judges, then the writer'


def test_score_is_computed_by_the_server_not_the_critic():
    rubric = {**editorial_v2.RUBRIC_V2, 'pass': 85}
    c = critique({'hook': 5, 'story': 5, 'clarity': 4, 'spoken': 4, 'engagement': 4, 'originality': 4, 'payoff': 4})
    c['ratings']['hook']['rating'] = 1          # what the critic SAYS does not count: ratings follow the filed weaknesses
    s = editorial_v2.score(c, rubric)
    assert s['ratings']['hook'] == 5.0 and s['total'] == 20 + 20 + 12 + 12 + 8 + 8 + 8 and s['decision'] == 'PASS'
    assert editorial_v2.score(critique(5, verdict='UNVERIFIABLE'), rubric)['decision'] == 'UNVERIFIABLE'


def test_unverifiable_critic_holds():
    pro = {'id': 'S1', 'lang': 'en', **writer_answer(), 'claims': fc_answer()['claims']}
    with pytest.raises(ValueError, match='could not judge'):
        editorial_v2.run(pro, snap(), lambda c: fc_answer(), ask=FakeAI(critique(5, verdict='UNVERIFIABLE'), critique(5)))


def test_beats_are_resegmented_when_the_final_script_changed():
    pro = {'id': 'S1', 'lang': 'en', **writer_answer(), 'claims': fc_answer()['claims'], 'script': SCRIPT + ' Their mission ended safely.'}
    seg = {'beats': BEATS[:3] + [{**BEATS[3], 'text': BEATS[3]['text'] + ' Their mission ended safely.'}]}
    final, record, beats = editorial_v2.run(pro, snap(), lambda c: fc_answer(), ask=FakeAI(critique(5), critique(5), seg))
    assert beats['beats'][-1]['text'].endswith('ended safely.')


# ---------------------------------------------------------------- W03 lock invalidation
def test_changed_script_or_claims_break_the_lock(tmp_path):
    pro = {'id': 'S1', 'lang': 'en', **writer_answer(), 'claims': fc_answer()['claims']}
    final, record, beats = editorial_v2.run(pro, snap(), lambda c: fc_answer(), ask=FakeAI(critique(5), critique(5)))
    (tmp_path / 'pro_job.json').write_text(json.dumps(final))
    (tmp_path / editorial_v2.EDITORIAL).write_text(json.dumps(record))
    assert editorial_v2.lock_problem(tmp_path) is None
    (tmp_path / 'pro_job.json').write_text(json.dumps({**final, 'script': final['script'] + ' New claim.'}))
    assert 'script changed' in editorial_v2.lock_problem(tmp_path)
    (tmp_path / 'pro_job.json').write_text(json.dumps({**final, 'claims': final['claims'][:2]}))
    assert 'claim evidence changed' in editorial_v2.lock_problem(tmp_path)
    (tmp_path / editorial_v2.EDITORIAL).unlink()
    assert 'no editorial lock' in editorial_v2.lock_problem(tmp_path)


# ---------------------------------------------------------------- W05 strict AI output
def test_malformed_output_gets_one_corrective_retry_then_a_typed_failure():
    ai = FakeAI(RuntimeError('AI call failed: bad JSON: Expecting value'), {'x': 1})
    with pytest.raises(AIOutputError):
        ask_json('prompt', lambda d: [] if d.get('ok') else ['missing ok'], ask=ai)
    assert 'YOUR PREVIOUS ANSWER WAS INVALID' in ai.calls[1][0]
    assert ask_json('p', lambda d: [] if d.get('ok') else ['missing ok'], ask=FakeAI({'nope': 1}, {'ok': True})) == {'ok': True}


def test_quota_limits_propagate_as_waits_and_never_become_results():
    from studio.limits import LimitError
    ai = FakeAI(LimitError('claude/codex', 'usage limit', '2099-12-31T04:25'))
    with pytest.raises(LimitError):
        ask_json('p', lambda d: [], ask=ai)
    assert len(ai.calls) == 1, 'no retry is spent on a quota wait'


def test_v2_stages_write_locked_artifacts_and_keep_the_facts_gate_green(tmp_path, monkeypatch):
    from sections.base import CheckContext
    from sections.engine.context import Hold
    from sections.facts.checks import gate
    from studio import stages_v2
    from studio.pro import ai
    folder = tmp_path / 'S1'
    job = {**writer_answer(), 'profile': 'documentary_v2', 'topic_kind': 'factual', 'lang': 'en', 'format': 'short'}
    profile.write_snapshot(folder, job, 'en')
    jf = tmp_path / 'S1.json'
    jf.write_text(json.dumps(job))
    ctx = type('C', (), {'dir': folder, 'job': lambda self: json.loads(jf.read_text())})()
    replies = FakeAI(fc_answer(), critique(5), critique(5))
    monkeypatch.setattr(ai, 'ask', replies)
    assert '4 claims, 4 verified' in stages_v2.factcheck(ctx)
    assert 'editorial PASS 100.0/100' in stages_v2.editorial(ctx)
    for name in ('pro_job.json', 'factcheck.json', 'editorial.json', 'beats.json'):
        assert (folder / name).is_file()
    assert [p for p in gate(CheckContext(folder)).problems if p.severity in ('error', 'hold')] == []
    stages_v2.require_lock(ctx)
    pro = json.loads((folder / 'pro_job.json').read_text())
    (folder / 'pro_job.json').write_text(json.dumps({**pro, 'script': pro['script'] + ' Extra.'}))
    with pytest.raises(Hold, match='script changed after the editorial lock'):
        stages_v2.require_lock(ctx)
    monkeypatch.setattr(ai, 'ask', FakeAI(*[fc_answer(status='unknown')] * 3))    # first check + 2 repairs
    with pytest.raises(Hold, match='not verified'):
        stages_v2.factcheck(ctx)
