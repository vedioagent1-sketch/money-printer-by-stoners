"""One cheap Claude CLI call that must answer with JSON. Usage is logged (usage.jsonl); a usage limit raises LimitError
(the stage waits for the reset instead of failing). Codex is the fallback writer."""
import json
import os
import re
import subprocess

from .. import legacy
from ..limits import is_limit, raise_if_limit

HAIKU = 'claude-haiku-5-5'
SONNET = 'claude-sonnet-5-5'
OPUS = 'claude-opus-5-5'          # the final review: a different, stronger model than the checks before it


def _json(text):
    m = re.search(r'```(?:json)?\s*(\{.*\}|\[.*\])\s*```', text, re.S) or re.search(r'(\{.*\}|\[.*\])', text, re.S)
    if not m:
        raise ValueError('no JSON in the reply')
    return json.loads(m.group(1))


def calls_today():
    """How many AI calls each host made today (from usage.jsonl), e.g. {'claude': 26, 'codex': 3}."""
    import datetime as dt
    from ..config import load
    today, n = dt.date.today().isoformat(), {'claude': 0, 'codex': 0}
    try:
        f = load().studio_dir / 'usage.jsonl'
        for line in f.read_text(encoding='utf-8', errors='replace').splitlines()[-3000:]:
            if f'"at": "{today}' in line:
                for h in n:
                    if f'"host": "{h}"' in line:
                        n[h] += 1
    except Exception:
        pass
    return n


def owner_writers():
    """(store, order) of the writers chosen in Setup ("Connect your AI"), or (None, None) on an installation that never
    used Setup - which then keeps the original Claude/Codex behaviour exactly."""
    try:
        from sections.platform.paths import add_import_paths
        add_import_paths()
        from ..config import load
        from onboarding import service
        from onboarding.store import Store
        store = Store(load().root)
        return store, service.writing_order(store)
    except Exception:
        return None, None


CODEX_TOOLS = {'WebSearch', 'WebFetch', 'Read'}
CODEX_MAX_IMAGES = 40
_IMAGE = re.compile(r'((?:[A-Z]:[/\\]|/)[^\s,;"\']+\.(?:jpe?g|png|webp))', re.I)


def codex_with_tools(codex, tools, prompt):
    """Codex as a stand-in for Claude on calls that need tools (owner, 3 Dec 2026: the factory also runs without
    Claude): web search with `codex --search`, and the pictures a prompt names attached with `-i` (Codex cannot
    open an image file by itself). Any other tool, or more pictures than it attaches: Codex cannot answer, None."""
    if not codex or not set(tools) <= CODEX_TOOLS:
        return None
    cmd = list(codex)
    if {'WebSearch', 'WebFetch'} & set(tools):
        cmd.insert(1, '--search')                  # a top-level flag: codex --search exec ...
    if 'Read' in tools:
        imgs = [m for m in dict.fromkeys(_IMAGE.findall(prompt)) if os.path.isfile(m)]
        if len(imgs) > CODEX_MAX_IMAGES:           # it would judge a hidden sample (the final review shows every
            return None                            # picture): such a call waits for Claude, never answers half-blind
        at = len(cmd) - 1                          # before the final '-' (prompt on stdin)
        for img in imgs:
            cmd[at:at] = ['-i', img]
            at += 2
    return cmd


def ask(prompt, model=HAIKU, effort='low', tools=(), timeout=15 * 60, prefer=None, tools_required=False):
    try:
        return _ask(prompt, model, effort, tools, timeout, prefer, tools_required)
    finally:
        legacy.CONTEXT.pop('call', None)      # the next, unrelated CLI call must not inherit this call's labels


def _ask(prompt, model, effort, tools, timeout, prefer, tools_required):
    """Owner (21 Nov): ALWAYS split the load between the two subscriptions. Each call goes first to the host with fewer
    calls today (Claude or Codex/ChatGPT); the other one is the fallback. prefer='claude'|'codex' forces the order.
    With writers chosen in Setup, only those are used, in the owner's order (subscriptions still load-split); a
    pay-per-use key or the local model is called only when it is switched on there.
    tools_required=True (research, review): only a host that really gets the tools may answer - the Claude CLI with
    --allowedTools, or Codex with web search / attached pictures (codex_with_tools). The key/local writers have no
    tools, so they are never a silent fallback for such a call.
    Each CLI call is logged in usage.jsonl with the requested model, the host order and which fallback was taken."""
    from sections.platform.paths import add_import_paths
    add_import_paths()
    from platform_paths import binaries
    b = binaries()
    from sections.writing.cli import run_cli
    shim = legacy._UsageShim(subprocess)
    claude = [b['claude'], '-p', '--model', model, '--effort', effort, '--output-format', 'text'] + \
             (['--allowedTools', *tools] if tools else []) if b.get('claude') else None
    codex = [b['codex'], 'exec', '--skip-git-repo-check', '--ephemeral', '-s', 'read-only', '-c',
             'model_reasoning_effort="low"', '-'] if b.get('codex') else None
    store, order = owner_writers()
    if order is not None:
        claude = claude if 'claude_cli' in order else None
        codex = codex if 'codex_cli' in order else None
    if prefer is None and codex and claude:
        n = calls_today()
        prefer = 'codex' if n['codex'] < n['claude'] else 'claude'
    if tools and tools_required:
        codex = codex_with_tools(codex, tools, prompt)
        if claude:                                 # both connected (recommended): Claude first for tool calls
            prefer = 'claude'
    cmds = [c for c in ([codex, claude] if prefer == 'codex' else [claude, codex]) if c]
    others = [w for w in (order or []) if w not in ('claude_cli', 'codex_cli')] if not (tools and tools_required) else []
    if os.environ.get('FACTORY_SUBSCRIPTION_ONLY') == '1':
        others = []
    if not cmds and not others:
        raise RuntimeError('No AI host can answer this call' + (' with the tools it needs (' + ', '.join(tools) + ')'
                                                                 if tools_required else ''))
    hosts = [c if isinstance(c, str) else (legacy.ai_call_info(c) or {}).get('host') or str(c[0]) for c in cmds + others]
    errors, refused = [], []
    for i, cmd in enumerate(cmds + others):
        legacy.CONTEXT['call'] = {'requested_model': model, 'order': hosts, 'try': i + 1,
                                  'fallback': (f'{hosts[i - 1]} -> {hosts[i]}: ' + (errors or refused or [''])[-1][:120])
                                  if i else None, 'tools': list(tools), 'tools_required': bool(tools_required)}
        if isinstance(cmd, str):                      # a pay-per-use key or the local model, in the owner's order
            from onboarding import service, writers
            try:
                return _json(writers.generate(cmd, prompt, service.writer_prefs(store), writers.load_secrets(),
                                              store.root / 'spend.jsonl'))
            except writers.Refused as e:               # not configured / over budget: no try spent, not a failure
                refused.append(str(e)[:300])
            except Exception as e:
                errors.append(f'{cmd}: {e}'[:300])
            continue
        try:
            p = run_cli(cmd, runner=shim, input=prompt, capture_output=True, text=True, encoding='utf-8', timeout=timeout, cwd=str(legacy.AGENCY))
        except Exception as e:
            errors.append(str(e)[:200]); continue
        out = (p.stdout or '') + '\n' + (p.stderr or '')
        if p.returncode == 0:
            try:
                return _json(p.stdout)
            except Exception as e:
                errors.append(f'bad JSON: {e}: {p.stdout[-300:]}'); continue
        errors.append(out[-300:])
    text = '\n'.join(errors + refused)
    if errors and all(is_limit(e) for e in errors):   # subscriptions at their cap, the rest refused: wait for the reset
        raise_if_limit('claude/codex', text)
    if not errors and refused:
        raise RuntimeError('No AI writer may be used now: ' + text[-600:])
    raise RuntimeError('AI call failed: ' + text[-600:])
