"""Item 5b - fact tagging. Every claim is labelled FACT / REPORTED / THEORY / OPINION; a FACT must be verified with a
web source before it may be spoken as confirmed or stamped CONFIRMED. Unsupported lines are rewritten (same length).
One Claude Haiku call with web search per video (low effort)."""
import json
import re

from . import ai

PROMPT = """You are the fact-checker of a film/TV/comic "hidden truth" channel. Check this script claim by claim with web
search. Labels: FACT (verified by a reliable source you found), REPORTED (said by a credible outlet/person, not proven),
THEORY (fan theory / interpretation), OPINION. Rules:
- A sentence that states something as certain must be FACT; if you cannot verify it, rewrite just that sentence so it
  is framed honestly ("reportedly", "fans believe", "the theory goes") with about the same number of words.
- Never invent sources. Keep the script's style, *STARS* emphasis and length (+-5 words). Do not add new claims.
- Card stamps: CONFIRMED only for FACT claims; otherwise THEORY (or DEBUNKED if a source disproves it).
Reply with ONLY this JSON:
{"claims": [{"claim": "...", "label": "FACT|REPORTED|THEORY|OPINION", "verified": true, "source": "url or ''", "note": "..."}],
 "script": "<the full script, corrected only where needed>",
 "cards": [{"text": "<same card text>", "stamp": "CONFIRMED|THEORY|DEBUNKED"}],
 "changed": ["<old sentence> -> <new sentence>", ...]}
SCRIPT:
"""


def check(job):
    body = json.dumps({'title': job.get('title'), 'script': job.get('script'), 'cards': job.get('cards') or []}, ensure_ascii=False, indent=1)
    res = ai.ask(PROMPT + body, model=ai.HAIKU, effort='low', tools=('WebSearch', 'WebFetch'))
    n_old, n_new = len(job['script'].split()), len((res.get('script') or '').split())
    if not res.get('script') or abs(n_new - n_old) > max(12, n_old * .15):
        res['script'] = job['script']           # a rewrite that changes the length too much is not accepted
        res.setdefault('changed', []).append('(rewrite rejected: length changed too much - original kept)')
    return res


def report(res):
    mark = {True: 'OK', False: 'NOT VERIFIED'}
    lines = ['# Fact check', '']
    for c in res.get('claims', []):
        lines.append(f"- [{c.get('label')}] {mark.get(c.get('verified'), '?')} - {c.get('claim')}"
                     + (f" ({c['source']})" if c.get('source') else '') + (f" - {c['note']}" if c.get('note') else ''))
    if res.get('changed'):
        lines += ['', '## Lines changed'] + [f'- {c}' for c in res['changed']]
    return '\n'.join(lines) + '\n'


def apply(job, res):
    """New job dict: corrected script; stamps CONFIRMED only for verified facts."""
    j = dict(job)
    j['script'] = res.get('script') or job['script']
    old = job.get('cards') or []
    new = res.get('cards') or []
    if old:
        cards = []
        for k, c in enumerate(old):
            stamp = (new[k].get('stamp') if k < len(new) else c.get('stamp')) or c.get('stamp')
            if c.get('stamp') == 'CONFIRMED' and stamp != 'CONFIRMED':
                stamp = stamp or 'THEORY'
            cards.append({**c, 'stamp': stamp})
        j['cards'] = cards
    j['factcheck'] = {'facts': sum(1 for c in res.get('claims', []) if c.get('label') == 'FACT' and c.get('verified')),
                      'unverified': sum(1 for c in res.get('claims', []) if c.get('label') == 'FACT' and not c.get('verified')),
                      'changed': len([c for c in res.get('changed', []) if '->' in c])}
    return j


MONTHS = re.compile(r'(januar|jänner|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|'
                    r'january|february|march|may|june|july|october|december)\b', re.I)


def sentences(script):
    parts = [x for x in re.split(r'(?<=[.?!])\s+', re.sub(r'\*', '', script or '').strip()) if x]
    out = []
    for x in parts:     # a German date "am 17. April": the ordinal's full stop does not end the sentence
        if out and re.search(r'(?:^|\s)(?:am|vom|zum|bis|ab|seit|den|dem|der|des)\s+\d{1,2}\.$', out[-1], re.I) \
                and MONTHS.match(x):
            out[-1] += ' ' + x
        else:
            out.append(x)
    return out
