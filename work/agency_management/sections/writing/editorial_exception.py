"""Owner sign-off for a reviewed script. The export release decision has separate authority."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sections.facts.factcheck_v2 import problems as fact_problems
from sections.setup.profile import content_hash
from . import editorial_v2 as ed


def read(folder: Path, name: str) -> dict[str, Any]:
    if not (folder / name).exists():
        return {}
    value = json.loads((folder / name).read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'invalid {name}')
    return value


def review(folder: Path, *, repairing_stage: str = "") -> dict[str, Any]:
    held = read(folder, 'editorial_held.json')
    if not held:
        return {}
    pro = read(folder, 'pro_job.json')
    script = str(pro.get('script') or '')
    digest = ed.script_digest(script)
    rounds = [r for r in held['rounds'] if r['script_hash'] == digest and r['script'] == script]
    reasons = []
    if not rounds or held['reviewer']['critic_prompt'] != ed.CRITIC_REVISION:
        reasons.append('A current rubric review of this exact script is required.')
    if any(r.get('claims_hash') != ed.claims_digest(pro.get('claims')) or r.get('reused_from_ledger') for r in rounds):
        reasons.append('A fresh review bound to the current evidence is required.')
    findings = [d for r in rounds for d in r['critique']['defects']]
    if any(d['kind'] == 'factual' or d['severity'] in ('critical', 'high') for d in findings):
        reasons.append('Factual, high or critical editorial findings remain.')
    if held.get('fact_problems') or any(r['score']['decision'] != 'REVISE' for r in rounds):
        reasons.append('The editorial or factual verdict is ineligible.')
    facts = read(folder, 'factcheck.json')
    state = read(folder, 'state.json')
    checks = state.get('section_checks', {})
    if (facts.get('script') != script or not pro.get('claims') or facts.get('claims') != pro['claims']
            or facts.get('problems') or fact_problems(facts) or checks.get('facts', {}).get('factcheck', {}).get('ok') is not True):
        reasons.append('The current fact check must pass and match the script and claims.')
    # Render may replace a rejected export. The new export must still pass review.
    permitted = {'editorial', repairing_stage}
    if repairing_stage == 'render':
        permitted.add('review')
    if any(c.get('ok') is not True for stages in checks.values() for stage, c in stages.items() if stage not in permitted):
        reasons.append('Another mandatory section check is unresolved.')
    if any(s.get('status') == 'failed' for stage, s in state.get('stages', {}).items() if stage not in permitted):
        reasons.append('Another production stage has failed.')
    for name, key in [('qc.json', 'pass'), ('creative_qc.json', 'score')]:
        if (folder / name).exists() and not (repairing_stage == 'render'):
            value = read(folder, name).get(key)
            if not (value is True if key == 'pass' else isinstance(value, dict) and value.get('decision') == 'PASS'):
                reasons.append(f'{name} has no passing decision.')
    if repairing_stage != "visuals" and (folder / 'asset_decisions.json').exists():
        from sections.base import CheckContext, evaluate
        if not evaluate('pictures', CheckContext(folder)).ok:
            reasons.append('Picture sourcing or rights check failed.')
    if any(r.get('title') != pro.get('title') or r.get('hook_text') != pro.get('hook_text') for r in rounds):
        reasons.append('The title or hook changed after review.')
    inputs = [pro.get(k) for k in ('id', 'title', 'hook_text', 'script', 'claims')]
    return {'script_hash': digest, 'review_hash': content_hash([inputs, held]), 'findings': findings,
            'requests': [v for r in rounds for v in r['critique'].get('revision_requests', [])],
            'score': rounds[-1]['score']['total'] if rounds else None, 'blocked': reasons}


def authorized(folder: Path, *, repairing_stage: str = "") -> bool:
    decision = read(folder, 'editorial_override.json').get('script_authorization')
    if not isinstance(decision, dict) or decision.get('by') != 'owner (dashboard)' or not decision.get('reason'):
        return False
    current = review(folder, repairing_stage=repairing_stage)
    return bool(current and not current['blocked'] and
                all(decision.get(k) == current[k] for k in ('review_hash', 'script_hash')))
