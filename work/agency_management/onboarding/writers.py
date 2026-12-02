"""The ways an owner can connect an AI "writer" (scripts, fact-checks, picture reviews), and a live test for each.

Three kinds, shown side by side so a new owner can choose knowingly:

* subscription - Claude Code / Codex CLIs signed in with the owner's own plan. No extra cost; daily usage caps.
* api_key      - Anthropic / OpenAI pay-per-use keys. No daily cap, but every call is billed. Never used unless the
                 owner switches it on, always with a monthly spending limit.
* local        - a free model on this computer through Ollama. No account, no cost, works offline; weaker writing.

Secrets never enter the repository: API keys live in ``secrets.local.json`` next to ``config.local.json`` (both git-
ignored) and the API only ever returns them masked. Preferences (which options are on, the order, the spending cap)
live in the onboarding data folder. Tests are cheap by design: the API-key test lists models (free, nothing billed);
the subscription and local tests ask for a two-letter reply.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from sections.common import write_private_text

AGENCY = Path(__file__).resolve().parents[1]
SECRETS = AGENCY / 'secrets.local.json'
OLLAMA = os.environ.get('OLLAMA_HOST', 'http://127.0.0.1:11434')
PING = 'Reply with exactly the two letters OK and nothing else.'


@dataclass(frozen=True)
class Option:
    id: str
    kind: str                 # subscription | api_key | local
    name: str
    what: str
    cost: str
    quality: str
    limits: str
    setup: str                # one-line how-to
    link: str                 # official page

    @property
    def recommended(self) -> bool:
        """Product rule (owner, 21 Nov): always recommend the subscription option - best quality, no extra cost,
        no surprise bills. Pay-per-use and local models are offered as clearly labelled alternatives."""
        return self.kind == 'subscription'


OPTIONS: tuple[Option, ...] = (
    Option('claude_cli', 'subscription', 'Claude Code (your Claude plan)',
           'The Claude Code app, signed in with your Claude Pro or Max plan.',
           'No extra cost - included in your monthly plan', 'Best writing and fact-checking',
           'Daily usage cap: the factory pauses and resumes when it resets',
           'Install Claude Code, open it once and sign in.', 'https://docs.anthropic.com/en/docs/claude-code/overview'),
    Option('codex_cli', 'subscription', 'Codex (your ChatGPT plan)',
           'The Codex app, signed in with your ChatGPT Plus or Pro plan. Can also draw AI images.',
           'No extra cost - included in your monthly plan', 'Very good writing; can make images',
           'Daily usage cap, shared with image generation',
           'Install Codex, open it once and sign in.', 'https://developers.openai.com/codex'),
    Option('anthropic_api', 'api_key', 'Anthropic API key (pay per use)',
           'A key from the Anthropic Console. The factory calls Claude directly.',
           'Billed per use by Anthropic - roughly cents per video; you set a monthly limit', 'Best writing and fact-checking',
           'Costs real money: only used if you switch it on, never as a silent fallback',
           'Create a key in the Anthropic Console and paste it here.', 'https://console.anthropic.com/settings/keys'),
    Option('openai_api', 'api_key', 'OpenAI API key (pay per use)',
           'A key from the OpenAI platform. The factory calls GPT models directly.',
           'Billed per use by OpenAI - roughly cents per video; you set a monthly limit', 'Very good writing',
           'Costs real money: only used if you switch it on, never as a silent fallback',
           'Create a key on the OpenAI platform and paste it here.', 'https://platform.openai.com/api-keys'),
    Option('ollama', 'local', 'Free local model (Ollama)',
           'An open model running on this computer. No account, no internet needed.',
           'Free, forever', 'Weaker writing and fact-checking; cannot search the web',
           'Slow on computers without a strong graphics card',
           'Install Ollama, then run: ollama pull llama3.2', 'https://ollama.com/download'),
)
BY_ID = {o.id: o for o in OPTIONS}
KEY_FIELD = {'anthropic_api': 'anthropic_api_key', 'openai_api': 'openai_api_key'}


# --------------------------------------------------------------------------------------------------- secrets
def load_secrets(path: Path = SECRETS) -> dict:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_key(option_id: str, key: str, path: Path = SECRETS) -> None:
    field = KEY_FIELD.get(option_id)
    if not field:
        raise ValueError('this option takes no key')
    key = (key or '').strip()
    secrets = load_secrets(path)
    if key:
        if len(key) < 20 or any(c.isspace() for c in key):
            raise ValueError('that does not look like an API key')
        secrets[field] = key
    else:
        secrets.pop(field, None)              # an empty value removes the key
    write_private_text(path, json.dumps(secrets, indent=1))


def mask(key: str | None) -> str:
    return f'••••{key[-4:]}' if key else ''


# ---------------------------------------------------------------------------------------------- detection
def _cli(option_id: str) -> str | None:
    try:
        from platform_paths import binaries
        return binaries().get('claude' if option_id == 'claude_cli' else 'codex')
    except Exception:
        return shutil.which('claude' if option_id == 'claude_cli' else 'codex')


def _http(url: str, headers: dict | None = None, body: dict | None = None, timeout: float = 15) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json', **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b'{}')
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, {}


def ollama_models(http=_http) -> list[str]:
    status, data = http(f'{OLLAMA}/api/tags', timeout=3)
    return [m.get('name', '') for m in data.get('models', [])] if status == 200 else []


def status(secrets: dict | None = None, http=_http) -> list[dict]:
    """What is installed / configured right now (no AI call is made)."""
    secrets = load_secrets() if secrets is None else secrets
    out = []
    for o in OPTIONS:
        row = {'id': o.id, 'kind': o.kind, 'name': o.name, 'what': o.what, 'cost': o.cost, 'quality': o.quality,
               'limits': o.limits, 'setup': o.setup, 'link': o.link, 'recommended': o.recommended}
        if o.kind == 'subscription':
            path = _cli(o.id)
            row.update(ready=bool(path), detail='installed' if path else 'not installed')
        elif o.kind == 'api_key':
            key = secrets.get(KEY_FIELD[o.id])
            row.update(ready=bool(key), detail=f'key saved {mask(key)}' if key else 'no key saved', key=mask(key))
        else:
            models = ollama_models(http)
            running = bool(models) or http(f'{OLLAMA}/api/version', timeout=2)[0] == 200
            row.update(ready=bool(models), models=models,
                       detail=(f'running · {", ".join(models[:3])}' if models else 'running, but no model pulled yet') if running
                       else ('installed, not running' if shutil.which('ollama') else 'not installed'))
        out.append(row)
    return out


# ------------------------------------------------------------------------------------------ writing + spending
class Refused(RuntimeError):
    """This writer may not be used now (not configured, or it would exceed the owner's monthly limit)."""


MAX_OUT = 8000          # output tokens allowed per call - also the worst case used for the pre-call cost check


def month_spend(ledger: Path, now: str | None = None) -> float:
    month = (now or time.strftime('%Y-%m'))[:7]
    total = 0.0
    try:
        for line in ledger.read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            if str(row.get('at', '')).startswith(month):
                total += float(row.get('usd') or 0)
    except FileNotFoundError:
        pass
    return round(total, 4)


def _record(ledger: Path, option: str, model: str, tin: int, tout: int, usd: float) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'option': option, 'model': model,
                            'tokens_in': tin, 'tokens_out': tout, 'usd': round(usd, 6)}) + '\n')


def _cost(prices: list, tin: int, tout: int) -> float:
    return (tin * float(prices[0]) + tout * float(prices[1])) / 1e6


def generate(option_id: str, prompt: str, prefs: dict, secrets: dict, ledger: Path, http=_http) -> str:
    """Write with a pay-per-use key or the local model. Paid calls need a key, a model, the owner's prices (USD per
    million input/output tokens, from the provider's pricing page) and room under the monthly limit - checked BEFORE
    the call against its worst case, recorded AFTER it from the provider's own token counts."""
    o = BY_ID[option_id]
    model = (prefs.get('models') or {}).get(option_id, '')
    if o.kind == 'local':
        models = ollama_models(http)
        model = model if model in models else (models[0] if models else '')
        if not model:
            raise Refused('Ollama is not running or has no model')
        code, data = http(f'{OLLAMA}/api/generate', body={'model': model, 'prompt': prompt, 'stream': False}, timeout=30 * 60)
        if code != 200:
            raise RuntimeError(f'Ollama answered {code}')
        return str(data.get('response', ''))
    key, prices = secrets.get(KEY_FIELD[option_id]), (prefs.get('prices') or {}).get(option_id)
    if not key or not model or not prices or len(prices) != 2:
        raise Refused(f'{o.name}: needs a key, a model name and your prices before it may be used')
    limit = float(prefs.get('api_monthly_limit_usd') or 0)
    worst = _cost(prices, len(prompt) // 3, MAX_OUT)
    if month_spend(ledger) + worst > limit:
        raise Refused(f'{o.name}: this call could pass your monthly limit of ${limit:g} - not sent')
    if option_id == 'anthropic_api':
        code, data = http('https://api.anthropic.com/v1/messages', {'x-api-key': key, 'anthropic-version': '2023-06-01'},
                          {'model': model, 'max_tokens': MAX_OUT, 'messages': [{'role': 'user', 'content': prompt}]}, timeout=15 * 60)
        text = ''.join(b.get('text', '') for b in data.get('content') or [] if b.get('type') == 'text')
        tin, tout = (data.get('usage') or {}).get('input_tokens', 0), (data.get('usage') or {}).get('output_tokens', 0)
    else:
        code, data = http('https://api.openai.com/v1/chat/completions', {'Authorization': f'Bearer {key}'},
                          {'model': model, 'max_completion_tokens': MAX_OUT, 'messages': [{'role': 'user', 'content': prompt}]},
                          timeout=15 * 60)
        text = ((data.get('choices') or [{}])[0].get('message') or {}).get('content') or ''
        tin, tout = (data.get('usage') or {}).get('prompt_tokens', 0), (data.get('usage') or {}).get('completion_tokens', 0)
    if code != 200:
        raise RuntimeError(f'{o.name} answered {code}: {str(data)[:200]}')
    _record(ledger, option_id, model, int(tin), int(tout), _cost(prices, int(tin), int(tout)))
    return text


# ----------------------------------------------------------------------------------------------------- tests
def _run_cli(cmd: list[str], timeout: float) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, input=PING, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        return False, f'no answer within {timeout:.0f} s'
    except OSError as e:
        return False, str(e)[:200]
    text = (p.stdout or '').strip()
    if p.returncode == 0 and 'OK' in text.upper()[-40:]:
        return True, 'answered'
    err = (p.stderr or p.stdout or '').strip().splitlines()
    hint = err[-1][:200] if err else f'exit code {p.returncode}'
    if any(w in hint.lower() for w in ('login', 'log in', 'sign in', 'auth', 'unauthorized')):
        hint = 'not signed in - open the app once and sign in'
    return False, hint


def test(option_id: str, secrets: dict | None = None, http=_http, run_cli: Callable = _run_cli) -> dict:
    """Live connection test. Returns {"ok": bool, "detail": str, "seconds": float}."""
    if option_id not in BY_ID:
        raise KeyError(option_id)
    secrets = load_secrets() if secrets is None else secrets
    t0 = time.time()
    if option_id in ('claude_cli', 'codex_cli'):
        exe = _cli(option_id)
        if not exe:
            ok, detail = False, 'not installed'
        elif option_id == 'claude_cli':
            ok, detail = run_cli([exe, '-p', '--model', 'claude-haiku-5-5', '--output-format', 'text'], 120)
        else:
            ok, detail = run_cli([exe, 'exec', '--skip-git-repo-check', '--ephemeral', '-s', 'read-only',
                                  '-c', 'model_reasoning_effort="low"', '-'], 180)
    elif option_id in KEY_FIELD:
        key = secrets.get(KEY_FIELD[option_id])
        if not key:
            ok, detail = False, 'no key saved'
        else:
            # Listing models proves the key is valid and costs nothing (no tokens are generated).
            if option_id == 'anthropic_api':
                code, data = http('https://api.anthropic.com/v1/models', {'x-api-key': key, 'anthropic-version': '2023-06-01'})
            else:
                code, data = http('https://api.openai.com/v1/models', {'Authorization': f'Bearer {key}'})
            ok = code == 200
            detail = ('key accepted' if ok else 'key rejected - check it was copied completely' if code in (401, 403)
                      else 'cannot reach the provider - check the internet connection' if code == 0 else f'provider answered {code}')
    else:
        models = ollama_models(http)
        if not models:
            ok, detail = False, 'Ollama is not running or has no model - run: ollama pull llama3.2'
        else:
            code, data = http(f'{OLLAMA}/api/generate', body={'model': models[0], 'prompt': PING, 'stream': False}, timeout=180)
            ok = code == 200 and 'OK' in str(data.get('response', '')).upper()
            detail = f'{models[0]} answered' if ok else f'{models[0]} did not answer correctly'
    return {'ok': ok, 'detail': detail, 'seconds': round(time.time() - t0, 1)}
