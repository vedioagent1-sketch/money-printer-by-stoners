"""Every AI option really writes: owner's order, pay-per-use only within the monthly limit, local model for free."""
import json

import pytest

import daily_writer
from onboarding import service, writers
from onboarding.channel import PlanError
from onboarding.store import Store
from studio.pro import ai

KEY = 'sk-ant-api03-' + 'k' * 40
PAID = {'enabled': ['anthropic_api'], 'api_monthly_limit_usd': 1.0, 'models': {'anthropic_api': 'claude-haiku-5-5'},
        'prices': {'anthropic_api': [1.0, 5.0]}}


def anthropic_ok(calls):
    def http(url, headers=None, body=None, timeout=15):
        calls.append((url, body))
        return 200, {'content': [{'type': 'text', 'text': '{"ok": 1}'}], 'usage': {'input_tokens': 1000, 'output_tokens': 2000}}
    return http


def test_paid_writer_needs_model_and_prices(tmp_path):
    with pytest.raises(writers.Refused, match='prices'):
        writers.generate('anthropic_api', 'hi', {'api_monthly_limit_usd': 5}, {'anthropic_api_key': KEY}, tmp_path / 's.jsonl')


def test_paid_call_is_costed_from_the_providers_token_counts(tmp_path):
    calls, ledger = [], tmp_path / 'spend.jsonl'
    out = writers.generate('anthropic_api', 'write', PAID, {'anthropic_api_key': KEY}, ledger, anthropic_ok(calls))
    assert out == '{"ok": 1}' and calls[0][0].endswith('/v1/messages')
    row = json.loads(ledger.read_text().splitlines()[0])
    assert row['usd'] == pytest.approx((1000 * 1.0 + 2000 * 5.0) / 1e6)      # 1000 in, 2000 out at $1 / $5 per million


def test_a_call_that_could_pass_the_limit_is_never_sent(tmp_path):
    ledger = tmp_path / 'spend.jsonl'
    ledger.write_text(json.dumps({'at': '2099-01-01', 'usd': 0}) + '\n')
    tight = {**PAID, 'api_monthly_limit_usd': 0.01}                        # worst case of one call is ~$0.04
    with pytest.raises(writers.Refused, match='monthly limit'):
        writers.generate('anthropic_api', 'write', tight, {'anthropic_api_key': KEY}, ledger,
                         lambda *a, **k: pytest.fail('sent despite the limit'))


def test_local_model_writes_for_free(tmp_path):
    def http(url, headers=None, body=None, timeout=15):
        if url.endswith('/api/tags'):
            return 200, {'models': [{'name': 'llama3.2'}]}
        assert body['model'] == 'llama3.2'
        return 200, {'response': '{"script": "x"}'}
    assert writers.generate('ollama', 'p', {}, {}, tmp_path / 's.jsonl', http) == '{"script": "x"}'
    assert not (tmp_path / 's.jsonl').exists()                             # nothing billed, nothing recorded


def test_paid_option_cannot_be_saved_without_model_and_prices(tmp_path):
    with pytest.raises(PlanError, match='model name and your prices'):
        service.set_writer_prefs(Store(tmp_path), {'enabled': ['anthropic_api'], 'api_monthly_limit_usd': 5})
    prefs = service.set_writer_prefs(Store(tmp_path), PAID)
    assert prefs['prices'] == {'anthropic_api': [1.0, 5.0]} and prefs['spent_this_month_usd'] == 0


def test_original_installation_keeps_its_writers(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_DATA', str(tmp_path))
    default = (('codex', daily_writer.codex_write), ('claude', daily_writer.claude_write))
    assert daily_writer.writer_chain(default) is default                  # Setup never used: nothing changes


def test_nightly_writer_follows_the_owners_order(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_DATA', str(tmp_path))
    service.set_writer_prefs(Store(tmp_path), {'enabled': ['ollama', 'claude_cli']})
    chain = daily_writer.writer_chain((('codex', daily_writer.codex_write),))
    assert [n for n, _ in chain] == ['ollama', 'claude']


def test_ai_steps_use_only_the_chosen_writers(tmp_path, monkeypatch):
    store = Store(tmp_path)
    service.set_writer_prefs(store, {'enabled': ['ollama']})
    monkeypatch.setattr(ai, 'owner_writers', lambda: (store, ['ollama']))
    monkeypatch.setattr(writers, 'generate', lambda w, p, prefs, sec, ledger: '{"picked": "%s"}' % w)
    class NoCLI:                                                          # any subscription call fails the test
        def __init__(self, sp): pass
        def run(self, *a, **k): pytest.fail('a subscription CLI was called')
    monkeypatch.setattr(ai.legacy, '_UsageShim', NoCLI)
    assert ai.ask('plan this') == {'picked': 'ollama'}


def test_refused_writers_alone_explain_instead_of_failing_silently(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr(ai, 'owner_writers', lambda: (store, ['anthropic_api']))
    with pytest.raises(RuntimeError, match='No AI writer may be used now'):
        ai.ask('plan this')
