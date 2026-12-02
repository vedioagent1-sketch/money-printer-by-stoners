"""Connect your AI: detection, live tests (with fake HTTP / CLI), key handling and the spending-limit rule."""
import json
import os

import pytest

from onboarding import service, writers
from onboarding.channel import PlanError
from onboarding.store import Store

KEY = 'sk-ant-api03-' + 'x' * 40


def fake_http(routes):
    """routes: url-substring -> (status, json)."""
    def http(url, headers=None, body=None, timeout=15):
        for part, answer in routes.items():
            if part in url:
                return answer
        return 0, {}
    return http


def test_every_option_explains_cost_quality_limits_and_setup():
    for o in writers.OPTIONS:
        assert o.cost and o.quality and o.limits and o.setup and o.link.startswith('https://')
    assert {o.kind for o in writers.OPTIONS} == {'subscription', 'api_key', 'local'}


def test_status_masks_keys_and_reports_ollama(monkeypatch):
    monkeypatch.setattr(writers, '_cli', lambda oid: None)
    rows = writers.status({'anthropic_api_key': KEY}, fake_http({'/api/tags': (200, {'models': [{'name': 'llama3.2'}]})}))
    by = {r['id']: r for r in rows}
    assert by['anthropic_api']['ready'] and by['anthropic_api']['key'] == '••••' + KEY[-4:]
    assert KEY not in json.dumps(rows)                                   # the raw key never leaves the machine's disk
    assert by['ollama']['ready'] and 'llama3.2' in by['ollama']['detail']
    assert not by['claude_cli']['ready'] and by['claude_cli']['detail'] == 'not installed'


@pytest.mark.parametrize('code,expect', [(200, 'key accepted'), (401, 'key rejected'), (0, 'cannot reach')])
def test_api_key_test_lists_models_only(code, expect):
    calls = []

    def http(url, headers=None, body=None, timeout=15):
        calls.append((url, body))
        return code, {}
    r = writers.test('anthropic_api', {'anthropic_api_key': KEY}, http)
    assert (r['ok'] is (code == 200)) and expect in r['detail']
    assert calls == [('https://api.anthropic.com/v1/models', None)]      # free endpoint, nothing generated or billed


def test_api_test_without_key_makes_no_request():
    r = writers.test('openai_api', {}, fake_http({}))
    assert r == {**r, 'ok': False, 'detail': 'no key saved'}


@pytest.mark.skipif(__import__('os').name != 'nt', reason='uses cmd.exe to fake a failing CLI')
def test_subscription_test_explains_sign_in(monkeypatch):
    monkeypatch.setattr(writers, '_cli', lambda oid: 'claude.exe')
    r = writers.test('claude_cli', {}, run_cli=lambda cmd, timeout: writers._run_cli(['cmd', '/c', 'echo Please log in 1>&2 & exit 1'], 10))
    assert not r['ok'] and 'sign' in r['detail']


def test_subscription_test_passes_on_ok(monkeypatch):
    monkeypatch.setattr(writers, '_cli', lambda oid: 'codex.exe')
    r = writers.test('codex_cli', {}, run_cli=lambda cmd, timeout: (True, 'answered'))
    assert r['ok']


def test_local_model_test_generates_with_first_model():
    http = fake_http({'/api/tags': (200, {'models': [{'name': 'llama3.2'}]}), '/api/generate': (200, {'response': 'OK'})})
    assert writers.test('ollama', {}, http) == {**writers.test('ollama', {}, http), 'ok': True}


def test_keys_are_validated_saved_and_removed(tmp_path):
    path = tmp_path / 'secrets.local.json'
    with pytest.raises(ValueError):
        writers.save_key('anthropic_api', 'short', path)
    with pytest.raises(ValueError):
        writers.save_key('ollama', KEY, path)
    writers.save_key('anthropic_api', KEY, path)
    if os.name == 'posix':
        assert path.stat().st_mode & 0o777 == 0o600
    assert writers.load_secrets(path) == {'anthropic_api_key': KEY}
    writers.save_key('anthropic_api', '', path)
    assert writers.load_secrets(path) == {}


def test_paid_option_needs_a_spending_limit(tmp_path):
    store = Store(tmp_path)
    with pytest.raises(PlanError, match='spending limit'):
        service.set_writer_prefs(store, {'enabled': ['claude_cli', 'anthropic_api'], 'api_monthly_limit_usd': 0})
    prefs = service.set_writer_prefs(store, {'enabled': ['anthropic_api', 'claude_cli', 'bogus'], 'api_monthly_limit_usd': 9999,
                                             'models': {'anthropic_api': 'claude-haiku-5-5'}, 'prices': {'anthropic_api': [1, 5]}})
    assert prefs['enabled'] == ['anthropic_api', 'claude_cli'] and prefs['api_monthly_limit_usd'] == 500.0
    assert service.writer_prefs(store) == prefs


def test_subscription_is_always_the_recommended_default(tmp_path):
    assert {o.id for o in writers.OPTIONS if o.recommended} == {'claude_cli', 'codex_cli'}
    assert service.writer_prefs(Store(tmp_path))['enabled'] == ['claude_cli', 'codex_cli']   # new owner, nothing saved


def test_at_least_one_writer_must_stay_on(tmp_path):
    with pytest.raises(PlanError, match='at least one'):
        service.set_writer_prefs(Store(tmp_path), {'enabled': []})


def test_secrets_file_is_never_committed():
    from pathlib import Path
    ignore = (Path(writers.AGENCY).parents[1] / '.gitignore').read_text(encoding='utf-8')
    assert 'secrets.local.json' in ignore
