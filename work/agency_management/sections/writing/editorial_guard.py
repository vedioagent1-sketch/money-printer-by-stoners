"""Phase 8.10c editorial intelligence (owner, 27 Nov): deterministic rules around the AI critic and reviser so an
editorial review can never loop. No AI is asked here.

What the 27 Nov qualification samples showed (docs/phase8/EDITORIAL_STAGNATION.md): 59 critic rounds, best score
always the operator draft of round 0, automatic rewrites made 21 of 38 revisions worse, the same script scored 56 and
82 on different models, and clarity stayed at 3 in 56 rounds because the critic asked for more detail than a 20-second
script holds. These rules:

* story complexity is measured against the duration before the critic is asked (claims, sentences, names);
* the job keeps a ledger (editorial_ledger.json) of every editorial run, so a script already judged by the same
  critic revision is not judged again, and the automatic repair rounds of one job are bounded in total;
* a revision only changes the beats the editor quoted; a revision that does not beat the best score so far stops the
  loop (stagnation) and the best candidate - not the last one - is what is kept;
* a criticism that comes back in every round is named (repeated), and the hold says which recovery action fits.
The 85-point bar, the severity rules and the fact checks are unchanged."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

LEDGER = 'editorial_ledger.json'
MAX_REPAIR_ROUNDS_PER_JOB = 3          # automatic critic->rewrite rounds over the whole life of a job
KINDS = ('factual', 'craft', 'preference')
RECOVERY = ('fix_facts', 'targeted_operator_revision', 'simplify_angle', 'new_topic', 'ai_budget')


# ---------------------------------------------------------------- duration-aware story complexity
def limits(seconds: int) -> dict[str, int]:
    """What a video of this length can carry: about one claim and one sentence per 5 s, one named
    person/place/thing per 4 s, and spoken sentences a listener holds in one breath."""
    s = max(10, int(seconds))
    return {'claims': max(3, s // 5), 'sentences': max(3, s // 5), 'names': max(3, s // 4), 'sentence_words': 24}


_NAME_STOP = {'the', 'a', 'an', 'in', 'on', 'of', 'and', 'but', 'with', 'its', 'it', 'this', 'that', 'there', 'when',
              'after', 'before', 'during', 'so', 'then', 'once', 'within', 'his', 'her', 'their', 'he', 'she', 'they',
              'listeners', 'not', 'what', 'who', 'why', 'how'}


def names(script: str) -> list[str]:
    """Distinct proper names (runs of capitalised words that do not start a sentence)."""
    out: list[str] = []
    for sentence in re.split(r'(?<=[.!?])\s+', str(script or '')):
        words = re.findall(r"[\w'’-]+", sentence)
        run: list[str] = []
        for i, w in enumerate(words + ['x']):
            cap = i > 0 and w[:1].isupper() and w.lower() not in _NAME_STOP
            if cap or (run and w.lower() == 'of' and i + 1 < len(words) and words[i + 1][:1].isupper()):
                run.append(re.sub(r"['’]s$", '', w))
            elif run:
                out.append(' '.join(run))
                run = []
    return list(dict.fromkeys(out))


def complexity(pro: dict[str, Any], seconds: int) -> dict[str, Any]:
    """{'flags': [...], 'counts': {...}, 'limits': {...}} - flags say what is too much for this duration."""
    script = str(pro.get('script') or '')
    sentences = [s for s in re.split(r'(?<=[.!?;])\s+', script) if s.strip()]
    claims = [c for c in pro.get('claims') or [] if isinstance(c, dict)]
    counts = {'claims': len(claims), 'sentences': len(sentences), 'names': len(names(script)),
              'sentence_words': max((len(re.findall(r"[\w'’-]+", s)) for s in sentences), default=0)}
    lim = limits(seconds)
    flags = [f'{k}: {counts[k]} (a {seconds}-second video holds {lim[k]})' for k in lim if counts[k] > lim[k]]
    return {'flags': flags, 'counts': counts, 'limits': lim, 'names': names(script)}


# ---------------------------------------------------------------- targeted revision
def _n(text: Any) -> str:
    return re.sub(r'\s+', ' ', re.sub(r"[^\w\s']", ' ', str(text or '').lower().replace('’', "'"))).strip()


def affected_beats(beats: list[dict[str, Any]], critique: dict[str, Any]) -> list[str] | None:
    """Ids of the beats the editor quoted (a defect quote inside the beat, or the beat inside a long quote).
    None = some quote is in no beat and not in the title/hook either: the change cannot be localised."""
    hit: list[str] = []
    for d in critique.get('defects') or []:
        q = _n(d.get('quote'))
        if not q:
            continue
        found = [str(b.get('id')) for b in beats if isinstance(b, dict) and _n(b.get('text'))
                 and (q in _n(b.get('text')) or _n(b.get('text')) in q)]
        if not found and d.get('_in_title_or_hook'):
            continue
        if not found:
            return None
        hit += found
    return list(dict.fromkeys(hit))


def mark_title_quotes(pro: dict[str, Any], critique: dict[str, Any]) -> None:
    for d in critique.get('defects') or []:
        q = _n(d.get('quote'))
        d['_in_title_or_hook'] = bool(q) and (q in _n(pro.get('title')) or q in _n(pro.get('hook_text')))


def untouched_problems(before: list[dict[str, Any]], keep: list[str], revised_script: str) -> list[str]:
    """Every beat the editor did not quote must still be in the revised script word for word."""
    have = f' {_n(revised_script)} '
    return [f'beat {b.get("id")} was not criticised and must stay word for word: "{b.get("text")}"'
            for b in before if isinstance(b, dict) and str(b.get('id')) in keep and f' {_n(b.get("text"))} ' not in have]


# ---------------------------------------------------------------- repeated criticism, stagnation, recovery
def low_dimensions(rounds: list[dict[str, Any]], below: float = 4) -> list[str]:
    """Dimensions rated below 4 in EVERY round: the criticism that keeps coming back."""
    sets = [{d for d, r in (x.get('score') or {}).get('ratings', {}).items() if r < below} for x in rounds if x.get('score')]
    return sorted(set.intersection(*sets)) if sets else []


def best_round(rounds: list[dict[str, Any]]) -> dict[str, Any] | None:
    scored = [r for r in rounds if r.get('score')]
    return max(scored, key=lambda r: (r['score']['total'], -int(r['attempt']))) if scored else None


def severe(r: dict[str, Any] | None, kind: str | None = None) -> list[dict[str, Any]]:
    if not r:
        return []
    return [d for d in (r.get('critique') or {}).get('defects') or []
            if d.get('severity') in ('critical', 'high') and (kind is None or d.get('kind', 'craft') == kind)]


def recovery(rounds: list[dict[str, Any]], cx: dict[str, Any], ledger: dict[str, Any], qualification: bool,
             fact_problems: list[str] | None = None) -> dict[str, Any]:
    """The justified next step once automatic repair stops (never 'try the same again')."""
    best = best_round(rounds)
    total = best['score']['total'] if best else 0
    every = [r for run in ledger.get('runs') or [] for r in run.get('rounds') or []] + rounds
    repeated = low_dimensions(every)
    simplified = sum(1 for run in ledger.get('runs') or [] if (run.get('recovery') or {}).get('action') == 'simplify_angle')
    if fact_problems or severe(best, 'factual'):
        action, why = 'fix_facts', 'a claim is wrong or unsupported: correct it from the sources before any wording work'
    elif simplified >= 2 and total < 80:
        action, why = 'new_topic', (f'the angle was already simplified {simplified} times and still scores {total}: '
                                    'choose a different story with one central, well-evidenced fact')
    elif cx.get('flags') or total < 75:
        action, why = 'simplify_angle', ('the story carries more than this duration holds (' + '; '.join(cx.get('flags') or [])
                                         + ')' if cx.get('flags') else f'best score {total} is far from the bar') + \
            ': keep ONE central fact and its consequence, in plain words'
    else:
        action, why = 'targeted_operator_revision', (f'best score {total} with no severe defect; the criticism that '
                                                     f'keeps coming back is: {", ".join(repeated) or "none"}')
    return {'action': action, 'reason': why, 'best_total': total, 'best_script_hash': best['script_hash'] if best else None,
            'repeated_low_dimensions': repeated, 'complexity': cx,
            'diagnostic_render_available': bool(qualification and best and not severe(best) and not fact_problems)}


# ---------------------------------------------------------------- the job ledger
def load_ledger(folder: Path | None) -> dict[str, Any]:
    if folder is None:
        return {'runs': []}
    try:
        data = json.loads((Path(folder) / LEDGER).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) and isinstance(data.get('runs'), list) else {'runs': []}
    except (OSError, ValueError):
        return {'runs': []}


def save_run(folder: Path | None, run: dict[str, Any]) -> None:
    if folder is None:
        return
    data = load_ledger(folder)
    data['runs'].append({**run, 'at': dt.datetime.now().isoformat(timespec='seconds')})
    f = Path(folder) / LEDGER
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
    tmp.replace(f)


OPERATOR_INPUT = ('qualification input revision', 'operator revision', 'new topic')


def last_operator_input(folder: Path | None) -> str | None:
    """When an operator last supplied a new script or angle (interventions.jsonl): automatic budgets count from there -
    they bound automatic repetition, not a deliberate, recorded operator decision."""
    if folder is None:
        return None
    last = None
    try:
        with open(Path(folder) / 'interventions.jsonl', encoding='utf-8') as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get('kind') in OPERATOR_INPUT and rec.get('at'):
                    last = max(last or '', str(rec['at']))
    except OSError:
        return None
    return last


def repairs_used(ledger: dict[str, Any], since: str | None = None) -> int:
    return sum(int(run.get('repairs') or 0) for run in ledger.get('runs') or []
               if since is None or str(run.get('at') or '') >= since)


def judged(ledger: dict[str, Any], script_hash: str, critic_revision: str) -> dict[str, Any] | None:
    """A round in which the same critic revision already judged this exact script (reused instead of asking again)."""
    for run in reversed(ledger.get('runs') or []):
        if run.get('critic_revision') != critic_revision:
            continue
        for r in run.get('rounds') or []:
            if r.get('script_hash') == script_hash and r.get('critique') and r.get('score'):
                return dict(r)
    return None


# ---------------------------------------------------------------- rejected / required wording (28 Nov)
def wording_problems(candidate: dict[str, Any], rules: dict[str, Any]) -> list[str]:
    """Deterministic guard against reintroducing wording an editor already rejected (Captain America: the automatic
    rewriter kept restoring the literal "Captain America punched Hitler" hook). rules = the job's
    {"rejected_wording": [regex, ...], "required_wording": {"hook_text": ["cover"], ...}}."""
    out: list[str] = []
    text = {k: str(candidate.get(k) or '') for k in ('title', 'hook_text', 'script')}
    for pattern in rules.get('rejected_wording') or []:
        for field, value in text.items():
            if re.search(str(pattern), value, re.I):
                out.append(f'{field} uses wording an editor already rejected ({pattern}) - keep the corrected wording')
    for field, words in (rules.get('required_wording') or {}).items():
        value = text.get(str(field), str(candidate.get(str(field)) or ''))
        for w in words or []:
            if not re.search(r'\b' + re.escape(str(w)) + r'\b', value, re.I):
                out.append(f'{field} must say "{w}" (an editor required it)')
    return out


ATTRIBUTION = re.compile(r'\b(reportedly|recalled|recalls|said|says|according to|later wrote|remembered)\b', re.I)
WORDS_PER_SECOND = 2.1         # Kokoro voice 3, measured on the 27-28 Nov narrations (pauses included)


def precheck(job: dict[str, Any], seconds: int, word_range: tuple[int, int] | None = None) -> dict[str, Any]:
    """Inexpensive deterministic checks before a script is submitted to the AI editor (owner, 28 Nov): word count,
    estimated narration time, sentence length, named entities, claim coverage, required attribution (claims marked
    attribution_required must be attributed in their beat) and previously rejected wording. {'ok': bool, ...}"""
    from . import documentary
    script = str(job.get('script') or '')
    n = documentary.words(script)
    cx = complexity(job, seconds)
    beats = [b for b in job.get('beats') or [] if isinstance(b, dict)]
    claims = {str(c.get('id')): c for c in job.get('claims') or [] if isinstance(c, dict)}
    used = {str(c) for b in beats for c in b.get('claims') or []}
    problems = list(cx['flags'])
    if word_range and not word_range[0] <= n <= word_range[1]:
        problems.append(f'words: {n} (target {word_range[0]}-{word_range[1]})')
    problems += [f'claim {c} is in no beat' for c in sorted(set(claims) - used)]
    problems += [f'beat {b.get("id")} names an unknown claim' for b in beats
                 if any(str(c) not in claims for c in b.get('claims') or [])]
    for b in beats:
        for cid in b.get('claims') or []:
            if (claims.get(str(cid)) or {}).get('attribution_required') and not ATTRIBUTION.search(str(b.get('text') or '')):
                problems.append(f'beat {b.get("id")}: claim {cid} is a reported account - attribute it in the narration')
    problems += wording_problems(job, {k: job.get(k) for k in ('rejected_wording', 'required_wording')})
    return {'ok': not problems, 'problems': problems, 'words': n, 'estimated_seconds': round(n / WORDS_PER_SECOND, 1),
            'counts': cx['counts'], 'limits': cx['limits'], 'names': cx['names']}
