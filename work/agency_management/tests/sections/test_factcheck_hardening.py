"""Phase 8.10b fact-check hardening (owner, 27 Nov): the factory downloads every cited page and finds the quoted
excerpt on it; search snippets and general knowledge are never evidence; failed claims get bounded, targeted repair
rounds; each AI call records the model asked for and the fallback taken. Mock AI and mock pages only."""
import json

import pytest

from sections.facts import factcheck_v2, sources_v2

URL = 'https://www.nasa.gov/history/apollo-13/'
PAGE_TEXT = ('<html><script>var x="hidden excerpt words here"</script><p>On 13 April 1970 an oxygen tank exploded. '
             'Jim Lovell, Jack Swigert and Fred Haise took refuge in the Lunar Module Aquarius.</p></html>')
SCRIPT = 'An oxygen tank exploded on 13 April 1970. Lovell, Swigert and Haise moved into Aquarius.'
CLAIMS = [{'id': 'c01', 'text': 'An oxygen tank exploded on 13 April 1970.'},
          {'id': 'c02', 'text': 'Lovell, Swigert and Haise moved into Aquarius.'}]


def pages(**over):
    book = {URL: {'ok': True, 'status': 200, 'final_url': URL, 'text': sources_v2.html_text(PAGE_TEXT), 'ms': 3}}
    book.update(over)
    calls = []

    def fetch(url):
        calls.append(url)
        return dict(book.get(url) or {'ok': False, 'status': 404, 'final_url': url, 'text': '', 'error': 'HTTP 404'})
    fetch.calls = calls
    return fetch


def claim(cid, text, excerpt, url=URL, note='', **extra):
    return {'id': cid, 'claim': text, 'label': 'FACT', 'status': 'verified', 'note': note,
            'sources': [{'url': url, 'locator': 'para 1', 'excerpt': excerpt, **extra}]}


GOOD = [claim('c01', CLAIMS[0]['text'], 'On 13 April 1970 an oxygen tank exploded'),
        claim('c02', CLAIMS[1]['text'], 'Jim Lovell, Jack Swigert and Fred Haise took refuge')]


def answer(claims, script=SCRIPT, changes=()):
    return {'claims': claims, 'script': script, 'title': 'Apollo 13', 'hook_text': 'The tank that blew',
            'changes': list(changes), 'misleading': []}


class FakeAI:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, prompt, **opts):
        self.calls.append((prompt, opts))
        return self.replies.pop(0)


JOB = {'script': SCRIPT, 'claims': CLAIMS, 'lang': 'en'}


def test_confirmed_sources_pass_and_record_page_hash_and_excerpt():
    ai, fetch = FakeAI(answer(GOOD)), pages()
    res = factcheck_v2.check(JOB, ask=ai, fetch=fetch)
    assert res['problems'] == [] and len(ai.calls) == 1, 'no repair round when everything is confirmed'
    chk = res['claims'][0]['sources'][0]['check']
    assert chk['ok'] and len(chk['page_sha256']) == 64 and chk['matched_excerpt'] and chk['status'] == 200
    assert res['claims'][0]['source_check'] == {'confirmed': True, 'reasons': []}
    assert fetch.calls == [URL], 'one download per page, shared by the claims citing it'
    assert res['rounds'] == [{'round': 0, 'kind': 'full', 'claims': ['c01', 'c02'], 'problems': []}]
    assert res['pages_checked'][URL]['ok'] and res['prompt_revision'] == 'p2-factcheck-3'
    opts = ai.calls[0][1]
    assert opts['tools_required'] is True and opts['prefer'] == 'claude' and opts['model'] == factcheck_v2.MODEL


@pytest.mark.parametrize('bad, why', [
    (claim('c02', CLAIMS[1]['text'], 'the crew survived thanks to quick thinking'), 'excerpt not found'),
    (claim('c02', CLAIMS[1]['text'], 'Aquarius'), 'too short'),
    (claim('c02', CLAIMS[1]['text'], 'hidden excerpt words here'), 'excerpt not found'),          # only in a <script>
    (claim('c02', CLAIMS[1]['text'], 'Jim Lovell, Jack Swigert and Fred Haise took refuge',
           url='https://example.org/gone'), 'could not be opened'),
    (claim('c02', CLAIMS[1]['text'], 'Jim Lovell, Jack Swigert and Fred Haise took refuge', kind='search_snippet'),
     'snippet is not a checked page'),
    (claim('c02', CLAIMS[1]['text'], 'Jim Lovell, Jack Swigert and Fred Haise took refuge',
           note='crew names from general knowledge'), 'general knowledge'),
    (claim('c02', CLAIMS[1]['text'], 'Jim Lovell, Jack Swigert and Fred Haise took refuge',
           note='seen in search results'), 'search snippet'),
    (claim('c02', 'Lovell, Swigert and Haise moved into Aquarius on 14 April 1970.',
           'Jim Lovell, Jack Swigert and Fred Haise took refuge'), 'not on any confirmed page: 14'),
])
def test_unconfirmed_evidence_holds_the_fact(bad, why):
    res = factcheck_v2.check(JOB, ask=FakeAI(answer([GOOD[0], bad])), fetch=pages(), max_repairs=0)
    assert len(res['problems']) == 1 and res['problems'][0].startswith('c02:') and why in res['problems'][0]


def test_no_source_check_record_never_passes():
    """problems() on a raw AI answer (nobody downloaded the pages) is not a pass."""
    assert factcheck_v2.problems(answer(GOOD)) and all('not confirmed' in p for p in factcheck_v2.problems(answer(GOOD)))


def test_repair_rounds_recheck_only_the_failed_claims_and_are_bounded():
    weak = claim('c02', CLAIMS[1]['text'], 'crew names were widely reported')
    fixed = GOOD[1]
    ai = FakeAI(answer([GOOD[0], weak]), answer([fixed]))
    res = factcheck_v2.check(JOB, ask=ai, fetch=pages())
    assert res['problems'] == [] and len(ai.calls) == 2
    repair_prompt = ai.calls[1][0]
    data = json.loads(repair_prompt.split('DATA:\n', 1)[1].split('\nReply with', 1)[0])
    assert [c['id'] for c in data['failed_claims']] == ['c02'] and 'excerpt not found' in data['why_they_failed'][0]
    assert [r['kind'] for r in res['rounds']] == ['full', 'repair'] and res['rounds'][1]['claims'] == ['c02']
    # never fixed: exactly 1 + MAX_REPAIR_ROUNDS calls, then the hold stands
    ai = FakeAI(answer([GOOD[0], weak]), *[answer([weak])] * factcheck_v2.MAX_REPAIR_ROUNDS)
    res = factcheck_v2.check(JOB, ask=ai, fetch=pages())
    assert len(ai.calls) == 1 + factcheck_v2.MAX_REPAIR_ROUNDS and res['problems'] and len(res['rounds']) == 3


def test_repair_may_correct_the_script_and_the_change_is_recorded():
    wrong = claim('c01', 'An oxygen tank exploded on 14 April 1970.', 'On 13 April 1970 an oxygen tank exploded')
    script2 = SCRIPT
    ai = FakeAI(answer([wrong, GOOD[1]], script=SCRIPT.replace('13', '14')),
                answer([GOOD[0]], script=script2, changes=[{'claim_id': 'c01', 'before': '14 April', 'after': '13 April'}]))
    res = factcheck_v2.check(JOB, ask=ai, fetch=pages())
    assert res['problems'] == [] and res['script'] == script2
    assert res['changes'] == [{'claim_id': 'c01', 'before': '14 April', 'after': '13 April', 'repair_round': 1}]


def test_repair_answer_touching_other_claims_is_rejected():
    assert factcheck_v2._validate_repair(answer(GOOD), ['c02'])


def test_tools_required_call_goes_to_claude_first_with_codex_as_the_tool_capable_backup(monkeypatch, tmp_path):
    from studio import legacy
    from studio.pro import ai
    import platform_paths
    import sections.writing.cli as cli
    seen = []
    monkeypatch.setattr(platform_paths, 'binaries', lambda: {'claude': '/bin/claude', 'codex': '/bin/codex'})
    monkeypatch.setattr(ai, 'owner_writers', lambda: (None, None))
    monkeypatch.setattr(ai, 'calls_today', lambda: {'claude': 9, 'codex': 0})       # codex would be first by load

    def run_cli(cmd, **kw):
        seen.append((cmd[0], dict(legacy.CONTEXT.get('call') or {})))
        return type('P', (), {'returncode': 0, 'stdout': '{"ok": 1}', 'stderr': ''})()
    monkeypatch.setattr(cli, 'run_cli', run_cli)
    assert ai.ask('p', tools=('WebSearch',), tools_required=True) == {'ok': 1}
    assert [c for c, _ in seen] == ['/bin/claude']                  # both connected: Claude first, despite the load
    assert seen[0][1]['order'] == ['claude', 'codex'] and seen[0][1]['tools_required'] is True
    assert seen[0][1]['fallback'] is None
    assert 'call' not in legacy.CONTEXT, 'labels are cleared after the call'
    seen.clear()
    ai.ask('p')                                                     # an ordinary call still load-splits
    assert seen[0][0] == '/bin/codex' and seen[0][1]['order'] == ['codex', 'claude']


def test_fallback_is_recorded_when_the_first_host_fails(monkeypatch):
    from studio import legacy
    from studio.pro import ai
    import platform_paths
    import sections.writing.cli as cli
    seen = []
    monkeypatch.setattr(platform_paths, 'binaries', lambda: {'claude': '/bin/claude', 'codex': '/bin/codex'})
    monkeypatch.setattr(ai, 'owner_writers', lambda: (None, None))

    def run_cli(cmd, **kw):
        seen.append(dict(legacy.CONTEXT['call']))
        ok = cmd[0] == '/bin/codex'
        return type('P', (), {'returncode': 0 if ok else 1, 'stdout': '{"a": 1}' if ok else '', 'stderr': 'boom'})()
    monkeypatch.setattr(cli, 'run_cli', run_cli)
    ai.ask('p', prefer='claude')
    assert seen[1]['try'] == 2 and seen[1]['fallback'].startswith('claude -> codex')


def test_usage_log_carries_the_call_labels(tmp_path, monkeypatch):
    from studio import legacy
    cfg = type('C', (), {'studio_dir': tmp_path})()
    token = legacy._cfg.set(cfg)
    try:
        legacy.CONTEXT['call'] = {'requested_model': 'claude-sonnet-5-5', 'fallback': None, 'order': ['claude']}
        legacy.record_usage({'host': 'claude', 'model': 'claude-sonnet-5-5', 'effort': 'medium'}, True, 12)
    finally:
        legacy.CONTEXT.pop('call', None)
        legacy._cfg.reset(token)
    row = json.loads((tmp_path / 'usage.jsonl').read_text().splitlines()[-1])
    assert row['requested_model'] == 'claude-sonnet-5-5' and row['order'] == ['claude'] and 'fallback' in row


def test_excerpt_matching_tolerates_typography_not_words():
    page = sources_v2.norm('The crew’s “mailbox” — built from bags, card and tape.')
    assert sources_v2.excerpt_on_page('the crew\'s "mailbox" - built from bags', page)[0]
    assert sources_v2.excerpt_on_page('the crew\'s mailbox ... from bags, card and tape', page)[0]
    assert not sources_v2.excerpt_on_page('the crew built a mailbox from bags', page)[0]


def test_downgrading_every_fact_cannot_clear_documentary_gate():
    claims = [{**c, 'label': 'REPORTED', 'status': 'partial'} for c in GOOD]
    res = factcheck_v2.check(JOB, ask=FakeAI(answer(claims)), fetch=pages(), max_repairs=0)
    assert len(res['problems']) == len(claims)
    assert all('no factual basis remains' in reason for reason in res['problems'])


def test_inline_markup_and_markdown_emphasis_do_not_split_words():
    """27 Nov Apollo hold: NASA writes CO<sub>2</sub> and <em>Aquarius</em>; the checker quoted "CO2" and "_Aquarius_".
    The words are the same, so the quote must match - while block tags still separate words and a changed word fails."""
    page = sources_v2.norm(sources_v2.html_text(
        '<p>within minutes after the astronauts installed the first one in <em>Aquarius</em>, CO<sub>2</sub> levels '
        'dropped significantly.</p><p>Next</p><li>para</li><li>graph</li>'))
    assert sources_v2.excerpt_on_page('within minutes after the astronauts installed the first one in _Aquarius_', page)[0]
    assert sources_v2.excerpt_on_page('CO2 levels dropped significantly', page)[0]
    assert 'significantly next para graph' in page, 'block tags still break words'
    assert not sources_v2.excerpt_on_page('CO2 levels dropped slightly', page)[0]
    assert not sources_v2.excerpt_on_page('installed the first one in Odyssey', page)[0]


def test_a_matched_quote_carries_the_whole_page_sentence_for_the_editor():
    """27 Nov Apollo hold: the checker quoted half of NASA's sentence, so the editor judged the payoff as supported by a
    note alone. The factory now copies the full sentence from the page it fetched; an unmatched quote gets none."""
    text = sources_v2.html_text('<p>The engineers tested it. Swigert and Lovell built two of the contraptions and within '
                                'minutes after the astronauts installed the first one in <em>Aquarius</em>, CO<sub>2</sub> '
                                'levels dropped significantly. Next topic.</p>')
    ctx = sources_v2.page_context('built two of the contraptions and within minutes after the astronauts installed', text)
    assert ctx == ('The engineers tested it. Swigert and Lovell built two of the contraptions and within minutes after '
                   'the astronauts installed the first one in Aquarius, CO2 levels dropped significantly. Next topic.'), \
        'the matched sentence with one sentence before and after (27 Nov: a date sat in the sentence before)'
    assert sources_v2.page_context('a sentence that is not there', text) == ''
    claim = {'id': 'c01', 'claim': 'Swigert and Lovell built two', 'sources': [
        {'url': 'https://example.org/p', 'excerpt': 'Swigert and Lovell built two of the contraptions'}]}
    page = {'ok': True, 'status': 200, 'final_url': 'https://example.org/p', 'text': text, 'ms': 1}
    rec = sources_v2.validate_claim(claim, lambda u: dict(page), {})['sources'][0]['check']
    assert rec['ok'] and 'CO2 levels dropped significantly' in rec['page_context']
    bad = {**claim, 'sources': [{'url': 'https://example.org/p', 'excerpt': 'Swigert and Haise built two of them'}]}
    assert 'page_context' not in sources_v2.validate_claim(bad, lambda u: dict(page), {})['sources'][0]['check']


def test_the_critic_is_told_page_context_is_factory_evidence():
    from sections.writing import editorial_v2
    p = editorial_v2.critic_prompt({'title': 't', 'claims': []}, {'weights': {'clarity': 100}})
    assert 'page_context' in p and 'a note alone is not evidence' in p
    assert editorial_v2.CRITIC_REVISION == 'p3-critic-4'


def test_the_reviser_is_told_the_word_limit_and_the_current_count():
    """27 Nov Superman: revisions came back at 61 and 68 words for a 46-60 range that sat only inside DATA."""
    from sections.writing import editorial_v2
    p = editorial_v2.revise_prompt({'id': 'S1', 'script': 'one two three four five'}, {'defects': []}, 22)
    assert 'LENGTH RULE: the revised script must have 46-60 spoken words; the current one has 5.' in p
    assert editorial_v2.REVISE_REVISION == 'p1-revise-4'


def test_the_checker_gets_factory_fetched_lead_text_when_its_own_webfetch_fails():
    """27 Nov Apollo: the checker's WebFetch could not load a NASA page the factory reads fine, so it hedged a true
    payoff as REPORTED. The factory now passes the page sentences around the quoted lead passages; a quote that is not
    on the page gives nothing, and an excerpt is still accepted only after the factory re-checks it on the page."""
    from sections.facts import factcheck_v2
    url = 'https://www.nasa.gov/history/x/'
    text = sources_v2.html_text('<p>The engineers tested it. Swigert and Lovell built two of the contraptions and within '
                                'minutes after the astronauts installed the first one in <em>Aquarius</em>, CO<sub>2</sub> '
                                'levels dropped significantly.</p>')
    job = {'claims': [
        {'id': 'c01', 'text': 'CO2 dropped within minutes', 'research_urls': [url, 'http://plain.example/'],
         'research_locator': 'NASA: "within minutes after the astronauts installed the first one in Aquarius" (see page)'},
        {'id': 'c02', 'text': 'x', 'research_urls': [url], 'research_locator': 'NASA: "a passage that is not on the page"'},
        {'id': 'c03', 'text': 'y'}]}
    calls = []

    def fetch(u):
        calls.append(u)
        return {'ok': True, 'status': 200, 'final_url': u, 'text': text, 'ms': 1}
    cache: dict = {}
    pages = factcheck_v2.lead_pages(job, fetch, cache)
    assert pages == [{'claim_id': 'c01', 'url': url, 'factory_text': [
        'The engineers tested it. Swigert and Lovell built two of the contraptions and within minutes after the '
        'astronauts installed the first one in Aquarius, CO2 levels dropped significantly.']}]
    assert calls == [url], 'https leads only, one download per page (shared with the source check)'
    p = factcheck_v2.prompt(job, pages)
    assert '"factory_pages"' in p and 'accepts only a word-for-word match' in p
    assert 'factory_pages' not in factcheck_v2.prompt(job, [])
    r = factcheck_v2.repair_prompt(job, {'claims': job['claims']}, ['c01'], ['c01: x'], pages)
    assert '"factory_pages"' in r and 'factory_pages' not in factcheck_v2.repair_prompt(
        job, {'claims': job['claims']}, ['c02'], ['c02: x'], pages)


def test_could_not_open_is_fine_only_when_the_excerpt_is_the_factorys_own_lead_text():
    """27 Nov Superman: the checker could not open the transcript itself and quoted the text the factory had downloaded
    for that claim - that page WAS opened (by the factory). A snippet, general knowledge or an excerpt the factory never
    supplied still blocks."""
    url = 'https://radio.example/show/9'
    text = 'KENT: Well, you see, Lois, some unidentified boy phoned me the night the Clan grabbed Tommy Lee. LOIS: Yes?'
    page = {'ok': True, 'status': 200, 'final_url': url, 'text': text, 'ms': 1}
    own = ['Well, you see, Lois, some unidentified boy phoned me the night the Clan grabbed Tommy Lee.']

    def claim(note, excerpt='some unidentified boy phoned me the night the Clan grabbed Tommy Lee'):
        return {'id': 'c01', 'claim': 'A boy phoned the night the Clan grabbed Tommy Lee.', 'note': note,
                'sources': [{'url': url, 'excerpt': excerpt}]}
    opened_by_factory = claim('I could not open the page myself, so the excerpt comes from factory_pages.')
    assert sources_v2.validate_claim(opened_by_factory, lambda u: dict(page), {}, own)['confirmed']
    assert not sources_v2.validate_claim(opened_by_factory, lambda u: dict(page), {})['confirmed'], 'no factory text'
    assert not sources_v2.validate_claim(opened_by_factory, lambda u: dict(page), {}, ['some other passage of the page'])[
        'confirmed'], 'the excerpt must be the factory text supplied for this claim'
    for note in ('could not open it; this is from a search snippet', 'I know this from general knowledge',
                 'could not verify the date'):
        assert not sources_v2.validate_claim(claim(note), lambda u: dict(page), {}, own)['confirmed'], note


def test_wikipedia_footnote_markers_are_not_words_of_the_sentence():
    page = sources_v2.norm('Captain America Comics #1 - on sale December 20, 1940,[8][9] a year before the attack on '
                           'Pearl Harbor[citation needed] - showed the protagonist punching Adolf Hitler.[a]')
    assert sources_v2.excerpt_on_page('on sale December 20, 1940, a year before the attack on Pearl Harbor', page)[0]
    assert sources_v2.excerpt_on_page('December 20, 1940,[8][9] a year before the attack', page)[0]
    assert not sources_v2.excerpt_on_page('on sale December 21, 1940, a year before the attack', page)[0]

    raw = 'Intro. Captain America Comics #1 - on sale December 20, 1940,[8][9] a year before Pearl Harbor. Next.'
    assert 'a year before Pearl Harbor' in sources_v2.page_context('on sale December 20, 1940, a year before', raw)


def test_without_claude_codex_answers_tool_calls_with_web_search_and_attached_pictures(monkeypatch, tmp_path):
    """Owner, 3 Dec 2026: the factory also runs with only Codex (Claude + Codex recommended)."""
    from studio.pro import ai
    import platform_paths
    import sections.writing.cli as cli
    cmds = []
    monkeypatch.setattr(platform_paths, 'binaries', lambda: {'codex': '/bin/codex'})
    monkeypatch.setattr(ai, 'owner_writers', lambda: (None, None))
    monkeypatch.setattr(cli, 'run_cli', lambda cmd, **kw: cmds.append(list(cmd)) or
                        type('P', (), {'returncode': 0, 'stdout': '{"ok": 1}', 'stderr': ''})())
    assert ai.ask('research it', tools=('WebSearch', 'WebFetch'), tools_required=True) == {'ok': 1}
    assert cmds[-1][:3] == ['/bin/codex', '--search', 'exec'] and cmds[-1][-1] == '-'
    frame = tmp_path / 'f001.jpg'
    frame.write_bytes(b'x')
    ai.ask(f'Look at these frames (Read each file): {frame}, {tmp_path}/missing.jpg', tools=('Read',), tools_required=True)
    assert '--search' not in cmds[-1] and cmds[-1][-3:] == ['-i', str(frame), '-']
    import pytest
    with pytest.raises(RuntimeError, match='with the tools it needs'):
        ai.ask('run a shell', tools=('Bash',), tools_required=True)
