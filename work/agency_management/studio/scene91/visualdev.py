"""Visual development before directing (Phase 9.2 corrective, reusable for every episode).

Two plain-data records, no extra AI call:

* The ASSET REQUIREMENT MANIFEST (`<production>/asset_requirements.json`), written by the production before
  directing. Every required illustration, environment, prop, diagram or evidence image is classified as
  available | acquirable | procedural | illustration | unsupported. `manifest_status` checks it against the real
  asset inventory and cast props, so a missing picture is known BEFORE the director is called - never silently
  replaced by geometry.
* The VISUAL DEVELOPMENT SPEC: one entry per narrative beat (narration line), written by the director as the first
  part of its single planning answer. It states creative requirements (what the audience must understand and see,
  subject, evidence, character, environment, props, artwork, composition, motion purpose, emotion, transition,
  missing assets) separately from the rendering instructions (the scenes).

`trace` follows each beat through development -> directing plan -> compiled scenes -> rendered evidence and
classifies every requirement PRESERVED | DEGRADED | OMITTED | UNSUPPORTED. Automatic classification covers only
what can be checked mechanically (asset presence, beat coverage, declared missing artwork); the human review adds
judgement and never the other way round. A technical pass is never reported as creative acceptance."""
import json
from pathlib import Path

ASSET_CLASSES = ('available', 'acquirable', 'procedural', 'illustration', 'unsupported')
ASSET_ROLES = ('evidence', 'diagram', 'prop', 'environment', 'illustration', 'character', 'footage', 'other')
BEAT_FIELDS = ('understand', 'see', 'subject', 'evidence', 'character', 'environment', 'props', 'artwork',
               'composition', 'motion_purpose', 'emotion', 'transition', 'missing_assets')
STATUSES = ('PRESERVED', 'DEGRADED', 'OMITTED', 'UNSUPPORTED')


# ------------------------------------------------------------------------------------------- asset manifest
def load_manifest(path):
    data = json.loads(Path(path).read_text())
    problems = manifest_problems(data)
    if problems:
        raise ValueError('asset manifest: ' + '; '.join(problems))
    return data


def manifest_problems(data):
    if not isinstance(data, dict) or not isinstance(data.get('assets'), list):
        return ['expected {"assets": [...]}']
    out, seen = [], set()
    for a in data['assets']:
        rid = a.get('id') if isinstance(a, dict) else None
        if not isinstance(rid, str) or rid in seen:
            out.append(f'asset requirement ids must be distinct strings ({rid!r})')
            continue
        seen.add(rid)
        if a.get('class') not in ASSET_CLASSES:
            out.append(f'{rid}: class must be one of {list(ASSET_CLASSES)}')
        if a.get('role') not in ASSET_ROLES:
            out.append(f'{rid}: role must be one of {list(ASSET_ROLES)}')
        if not isinstance(a.get('need'), str) or not a['need'].strip():
            out.append(f'{rid}: state what the audience needs this picture for')
        if a.get('class') in ('available', 'procedural', 'acquirable') and not (
                a.get('asset') or a.get('prop') or a.get('cast')):
            out.append(f'{rid}: name the asset id, cast or cast prop that fulfils it')
        if a.get('class') == 'procedural' and not a.get('method'):
            out.append(f'{rid}: a procedural asset records the method that generates it')
    return out


def manifest_status(data, records, casts=None):
    """Resolve every requirement against the inventory: 'ready' when the named asset or prop exists, otherwise
    'missing' with the reason. Returns [{id, role, class, need, status, fulfilled_by, beats}]."""
    props = {pid for c in (casts or {}).values() for pid in c['set'].get('props', {})}
    out = []
    for a in data['assets']:
        ref = a.get('asset') or a.get('prop') or a.get('cast')
        if a['class'] in ('illustration', 'unsupported'):
            status, why = 'missing', a.get('reason_detail') or (
                'requires original illustration' if a['class'] == 'illustration' else 'not supported by the factory')
        elif ((a.get('asset') and a['asset'] in records) or (a.get('prop') and a['prop'] in props)
              or (a.get('cast') and a['cast'] in (casts or {}))):
            status, why = 'ready', None
        else:
            status, why = 'missing', f'{a["class"]} but {ref!r} is not in the inventory yet'
        out.append({'id': a['id'], 'role': a['role'], 'class': a['class'], 'need': a['need'], 'status': status,
                    'reason': why, 'fulfilled_by': ref, 'beats': a.get('beats', []),
                    'essential': bool(a.get('essential', True))})
    return out


def blocking(status_rows):
    """Essential requirements that are not ready: directing may proceed only with these disclosed."""
    return [r for r in status_rows if r['essential'] and r['status'] != 'ready']


# ------------------------------------------------------------------------------- visual development spec
def development_problems(dev, line_ids, asset_ids=()):
    """The director's per-beat spec: one entry per narration line, every field present and non-empty (a list for
    props/missing_assets). Asset references must name real requirement or asset ids."""
    if not isinstance(dev, dict):
        return ['development: an object keyed by narration line id']
    out = []
    if set(dev) != set(line_ids):
        out.append(f'development: one entry per narration line {sorted(line_ids)}; got {sorted(dev)}')
    known = set(asset_ids)
    for lid, beat in dev.items():
        if not isinstance(beat, dict):
            out.append(f'development/{lid}: an object with {list(BEAT_FIELDS)}')
            continue
        missing = [f for f in BEAT_FIELDS if f not in beat]
        if missing:
            out.append(f'development/{lid}: missing {missing}')
        for f in BEAT_FIELDS:
            v = beat.get(f)
            if f in ('props', 'missing_assets', 'artwork', 'evidence'):
                if v is not None and not isinstance(v, list):
                    out.append(f'development/{lid}/{f}: a list (empty when none)')
            elif v is not None and (not isinstance(v, str) or not v.strip()):
                out.append(f'development/{lid}/{f}: a non-empty sentence')
        for f in ('artwork', 'evidence'):
            for ref in beat.get(f) or []:
                if known and ref not in known:
                    out.append(f'development/{lid}/{f}: unknown asset, requirement or claim {ref!r}')
    return out


# ------------------------------------------------------------------------------------------- traceability
def _assets_in(compiled):
    used = set()
    for sc in compiled:
        for l in sc['layers']:
            if 'asset' in l:
                used.add(l['asset'])
    return used


def trace(timing, development, plan_scenes, compiled, manifest_rows, rendered=None, claims=()):
    """Per beat: intended experience, approved concept, required assets, director instructions, compiled
    implementation, rendered evidence, and automatic requirement statuses. `rendered`: {scene_id: evidence file}.
    Automatic statuses: OMITTED when a required ready asset never reaches the compiled scenes of its beat;
    UNSUPPORTED when the requirement is illustration/unsupported or declared missing by the director; otherwise
    PENDING-REVIEW (only a human/visual review may call it PRESERVED or DEGRADED). `claims`: claim ids; a cited
    claim is a fact to check on screen, never an asset, so it is always PENDING-REVIEW."""
    claims = set(claims)
    by_req = {r['id']: r for r in manifest_rows}
    by_asset = {r['fulfilled_by']: r for r in manifest_rows if r['fulfilled_by']}
    beats = []
    for line in timing['lines']:
        lid, a, b = line['id'], line['start_frame'], line['end_frame']
        scenes = [s for s in plan_scenes if s['span'][0] < b and a < s['span'][1]]
        comp = [c for c in compiled if c['frames'][0] < b and a < c['frames'][1]]
        used = _assets_in(comp)
        props_used = set()
        for s in scenes:
            props_used |= set(((s.get('performance') or {}).get('direction') or {}).get('props', {}))
            if s.get('performance'):
                props_used.add(s['performance'].get('cast'))
        d = (development or {}).get(lid, {})
        wanted = list(dict.fromkeys([*(d.get('artwork') or []), *(d.get('evidence') or []),
                                     *[r['id'] for r in manifest_rows if lid in r['beats']]]))
        reqs = []
        for ref in wanted:
            row = by_req.get(ref) or by_asset.get(ref)
            target = (row or {}).get('fulfilled_by') or ref
            if ref in claims and not row:
                status, why = 'PENDING-REVIEW', 'cited fact: check it is shown correctly on screen'
            elif row and row['status'] != 'ready':
                status, why = 'UNSUPPORTED', row['reason']
            elif ref in (d.get('missing_assets') or []):
                status, why = 'UNSUPPORTED', 'declared missing by the director'
            elif target in used or target in props_used:
                status, why = 'PENDING-REVIEW', 'present in the compiled scenes'
            else:
                status, why = 'OMITTED', 'required for this beat but absent from its compiled scenes'
            reqs.append({'requirement': ref, 'fulfilled_by': target, 'status': status, 'reason': why})
        for m in d.get('missing_assets') or []:
            if m not in wanted:
                reqs.append({'requirement': m, 'fulfilled_by': None, 'status': 'UNSUPPORTED',
                             'reason': 'declared missing by the director'})
        beats.append({'beat': lid, 'frames': [a, b], 'narration': line['text'],
                      'intended_experience': {k: d.get(k) for k in ('understand', 'see', 'emotion')},
                      'approved_concept': {k: d.get(k) for k in ('subject', 'composition', 'motion_purpose',
                                                                 'transition', 'character', 'environment',
                                                                 'props')},
                      'director_instructions': [{'scene': s['id'], 'span': s['span'], 'intent': s.get('intent')}
                                                for s in scenes],
                      'compiled': [{'scene': c['sceneId'], 'frames': c['frames'],
                                    'layers': [f"{l['id']}:{l['type']}" for l in c['layers']],
                                    'camera': bool(c.get('camera'))} for c in comp],
                      'rendered': [rendered[s['id']] for s in scenes if rendered and s['id'] in rendered],
                      'requirements': reqs})
    return beats
