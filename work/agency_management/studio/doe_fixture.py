"""Private R1–R4 review adapter. No registration, scheduling, writes or publishing."""
from pathlib import Path
from typing import Any, Callable

from sections.facts import factcheck_v2, visual_canon
from sections.pictures import provenance
from sections.setup import profile
from sections.writing import editorial_v2


def review(
    job: dict[str, Any], pro: dict[str, Any], critique: dict[str, Any], *,
    reference: factcheck_v2.CanonReference,
    fetch: Callable[[str], dict[str, Any]],
    supports: Callable[[str, str], bool],
    assets: list[tuple[Path, dict[str, Any], str]],
    accepted_script_hash: str,
    checked_real_world: dict[str, Any] | None = None,
    visual: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """`visual` (optional): {'catalog': VisualCatalogEntry, 'records': {claim_id: record}, 'reviews': {claim_id:
    signed approval}, 'trust': ReviewTrust, 'image_fetch': callable, 'page_fetch': callable}. A canon claim with a visual record is certified by
    sections.facts.visual_canon instead of the text-page path; every other claim keeps the existing path unchanged."""
    script = pro.get('script')
    snapshot = profile.doe_fixture_snapshot(job, script if isinstance(script, str) else '')
    payload = snapshot['payload']
    beat_problems = editorial_v2.doe_beat_problems(pro)
    problems = list(beat_problems)
    rubric = {**editorial_v2.RUBRIC_V2, 'pass': payload['creative_gate']['pass']}
    editorial_problems = editorial_v2.validate_critique(critique, rubric)
    problems.extend(editorial_problems)
    scoring = None if editorial_problems else editorial_v2.score(critique, rubric)
    if scoring and (scoring['decision'] != 'PASS' or any(d['kind'] == 'factual' for d in critique['defects'])):
        problems.append('editorial gate did not pass or contains a factual defect')
    if payload['script_bytes_hash'] != accepted_script_hash:
        problems.append('narration differs from the accepted byte fingerprint')
    if not assets:
        problems.append('no admitted illustration records')
    for path, record, admitted_hash in assets:
        if problem := provenance.doe_fixture_asset_problem(path, record, admitted_hash):
            problems.append(f'{path.name}: {problem}')
    pages: dict[str, dict[str, Any]] = {}
    records = (visual or {}).get('records') or {}
    if not beat_problems:
        real = []
        canon_count = 0
        modes = {cid: b.get('mode') for b in pro.get('beats') or [] for cid in b.get('claims') or []}
        for claim in pro['claims']:
            if claim['id'] in records and claim['basis'] != 'canon':
                problems.append(f"{claim['id']}: visual evidence cannot certify a {claim['basis']} claim")
            if claim['basis'] == 'canon':
                canon_count += 1
                if visual and claim['id'] in records:
                    problem = visual_canon.problem(
                        claim, records[claim['id']], script=script if isinstance(script, str) else '',
                        beat_mode=modes.get(claim['id']), catalog=visual['catalog'],
                        image_fetch=visual['image_fetch'], page_fetch=visual['page_fetch'],
                        reviews=visual.get('reviews') or {}, trust=visual['trust'])
                else:
                    problem = factcheck_v2.canon_problem(claim, reference, fetch, supports, cache=pages)
                if problem:
                    problems.append(f"{claim['id']}: {problem}")
            elif claim['basis'] == 'real_world':
                real.append(claim)
        if not canon_count:
            problems.append('no documented canon basis')
        if real:
            checked = checked_real_world or {}
            expected = {c['id']: c.get('text') for c in real}
            actual = {c.get('id'): c.get('claim') for c in checked.get('claims', []) if c.get('label') == 'FACT'}
            if checked.get('script') != script or expected != actual or factcheck_v2.problems(checked):
                problems.append('real-world claims need matching documentary fact checks')
    return {
        'decision': 'HOLD' if problems else 'FIXTURE_PASS',
        'problems': problems,
        'score': scoring,
        'snapshot': snapshot,
        'inputs': {
            'script_hash': editorial_v2.script_digest(script if isinstance(script, str) else ''),
            'claims_hash': editorial_v2.claims_digest(pro.get('claims')),
            'doe_evidence_hash': profile.content_hash({
                'claims': pro.get('claims'), 'beats': pro.get('beats'),
                'assets': [pin for _, _, pin in assets], 'real_world': checked_real_world,
                'critique': critique, 'reference': vars(reference),
                'pages': {url: profile.content_hash([page.get('final_url'), page.get('norm')])
                          for url, page in pages.items()},
                **({'visual': {cid: visual_canon.binding(r) for cid, r in records.items()}} if records else {}),
            }),
        },
    }


def lock_problem(record: dict[str, Any], current: dict[str, Any]) -> str | None:
    """Compare a saved fixture decision against a fresh revalidation of all mandatory gates."""
    if record.get('decision') != 'FIXTURE_PASS' or current.get('decision') != 'FIXTURE_PASS':
        return 'private editorial or mandatory gate failed'
    if not current.get('inputs') or record.get('inputs') != current['inputs'] or (
        record.get('snapshot') != current.get('snapshot')
    ):
        return 'private editorial lock is stale'
    return None
