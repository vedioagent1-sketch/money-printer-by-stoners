"""Voice quality verdict (Phase 8.9): PASS, REPAIR or HUMAN_REVIEW for one narration, from evidence only.

PASS has two bases, never confused:
* ``owner``: the owner listened to this exact narration (hash-bound) and no item is open.
* ``automated``: strong automated evidence of intelligibility, completeness and pronunciation - recorded as
  "automated, not listened". ASR is a diagnostic. It is used only to look for defects, and to check names whose
  pronunciation the owner has already confirmed for this voice. A name the owner has never confirmed is always
  HUMAN_REVIEW, whatever ASR heard.

REPAIR: a detected speech defect (missing or extra words, cut-off ending, run-on, stutter, wrong number) in a segment
that still has automatic takes left. HUMAN_REVIEW: a genuinely uncertain item - a never-confirmed name, a name ASR
spelled by ear, an unsure word, a defect that automatic takes could not fix, or evidence below the PASS thresholds.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import align as aligner

# automated PASS thresholds (diagnostic ASR on the voice-only narration)
MIN_ACCURACY = 0.95
MIN_COVERAGE = 0.90
WORDS_PER_SECOND = (1.8, 4.5)   # above ~270 wpm is rushed; this voice reads pilot English at 3.0-4.4
MIN_TERM_PROBABILITY = 0.6
NOISE_INSERT_PROBABILITY = 0.3      # one short extra word heard this unsurely is ASR noise, not evidence of a defect
DEFECTS = {'missing', 'substituted', 'inserted', 'repeated', 'incomplete_ending', 'low_coverage', 'abrupt_end', 'duration',
           'dead_air', 'language_mismatch', 'listener_rejected', 'takes_exhausted'}
VERIFIED_FILE = Path(__file__).with_name('lexicons') / 'verified.json'


def load_verified(path: Path | None = None) -> dict[str, Any]:
    path = path or VERIFIED_FILE
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def term_key(lang: str, display: str, spoken: str, voice_model: str) -> str:
    return f'{lang}|{display}|{spoken}|{voice_model}'


def record_verified(lang: str, display: str, spoken: str, voice_model: str, audio_sha256: str, at: str,
                    path: Path | None = None) -> None:
    """The owner confirmed by listening that this voice says `display` correctly with this spoken form. Only the
    dashboard / listen command (an owner verdict) writes here."""
    path = path or VERIFIED_FILE            # read at call time: tests point VERIFIED_FILE at a temporary copy
    data = load_verified(path)
    data[term_key(lang, display, spoken, voice_model)] = {'confirmed_on_audio': audio_sha256, 'at': at, 'by': 'owner'}
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True), encoding='utf-8')


def decide(alignment: dict[str, Any], manifest: dict[str, Any], listening: dict[str, Any], max_takes: int,
           verified: dict[str, Any] | None = None, lexicon: dict[str, Any] | None = None) -> dict[str, Any]:
    verified = load_verified() if verified is None else verified
    lang = str(manifest.get('lang') or '')
    model = str((manifest.get('voice') or {}).get('model') or '')
    segs = {r['id']: r for r in manifest.get('segments') or []}
    audio = {k: r['audio_sha256'] for k, r in segs.items()}
    left = aligner.unresolved(alignment, listening, audio)
    reasons: list[str] = []
    repair: list[str] = []
    human: list[dict[str, Any]] = []

    # 1. detected defects: re-take while takes remain, otherwise a person decides
    defects = left['blocking'] + [{**f, 'segment': sid} for sid, r in segs.items() for f in r.get('flags') or []]
    for f in defects:
        sid = str(f.get('segment') or '')
        row = segs.get(sid) or {}
        takes = int(row.get('takes_tried', row.get('attempts', 1)))
        if sid and takes < max_takes and f.get('kind') != 'takes_exhausted':
            repair.append(sid)
        else:
            human.append({**f, 'why': 'a detected defect that automatic takes did not fix'})
    # 2. uncertain items (ASR can never settle these)
    entries = {e['display']: e for e in (lexicon or {}).get('entries') or []}
    words = alignment.get('asr_words') or []
    for f in left['listen']:
        term = str(f.get('term') or '')
        seg = segs.get(str(f.get('segment')))
        e = entries.get(term) or {}
        key = term_key(lang, term, str(e.get('spoken') or term), model)
        if f.get('kind') == 'needs_listening' and key in verified and seg and _heard(term, e, seg, words):
            continue        # confirmed for this voice before, and this take sounds the same to ASR
        human.append({**f, 'why': ('a name the owner has not confirmed for this voice yet' if key not in verified
                                   else 'confirmed before, but this take did not sound the same to ASR')})
    for f in alignment.get('flags') or []:
        if f.get('kind') == 'asr_uncertain':
            human.append({**f, 'why': 'ASR was unsure about a critical word'})
        elif f.get('kind') == 'inserted' and f.get('severity') == 'medium' and not _noise(f):
            human.append({**f, 'why': 'an extra word may have been spoken'})
        elif f.get('kind') == 'dead_air':
            human.append({**f, 'why': 'a long pause inside a sentence'})
    # 3. evidence thresholds for an automated PASS
    acc = float(alignment.get('accuracy') or 0)
    if acc < MIN_ACCURACY:
        reasons.append(f'ASR accuracy {acc:.1%} is below {MIN_ACCURACY:.0%}')
    for row in alignment.get('segments') or []:
        if float(row.get('coverage') or 0) < MIN_COVERAGE:
            reasons.append(f"{row['id']}: only {float(row['coverage']):.0%} of the words were recognised")
    for sid, r in segs.items():
        n, secs = len(str(r.get('spoken') or '').split()), float(r.get('seconds') or 0)
        if secs > 0 and not WORDS_PER_SECOND[0] <= n / secs <= WORDS_PER_SECOND[1]:
            reasons.append(f'{sid}: {n / secs:.1f} words/s is outside {WORDS_PER_SECOND[0]}-{WORDS_PER_SECOND[1]}')
    owner_ok, owner_why = _owner(manifest, listening)
    evidence = {'accuracy': acc, 'segments': len(segs), 'thresholds': {'accuracy': MIN_ACCURACY, 'coverage': MIN_COVERAGE,
                'words_per_second': list(WORDS_PER_SECOND)}, 'below_threshold': reasons}
    if repair:
        return {'decision': 'REPAIR', 'basis': None, 'segments': sorted(set(repair)), 'human': human, 'evidence': evidence,
                'why': f'{len(set(repair))} segment(s) with a detected defect and automatic takes left'}
    if owner_ok and not left['blocking'] and not left['listen']:
        return {'decision': 'PASS', 'basis': 'owner', 'segments': [], 'human': [], 'evidence': evidence, 'why': owner_why}
    if human or reasons:
        n = len(human) + len(reasons)
        return {'decision': 'HUMAN_REVIEW', 'basis': None, 'segments': sorted({str(h.get('segment')) for h in human}),
                'human': human, 'evidence': evidence, 'why': f'{n} item(s) need a listener (see "human" and "below_threshold")'}
    return {'decision': 'PASS', 'basis': 'automated', 'segments': [], 'human': [], 'evidence': evidence,
            'why': 'automated evidence: no defect, complete sentences, accuracy and pace within thresholds, every critical '
                   'name confirmed before by the owner for this voice - NOT listened to'}


def _noise(f: dict[str, Any]) -> bool:
    heard = str(f.get('heard') or '').split()
    return len(heard) == 1 and float(f.get('probability') or 1) < NOISE_INSERT_PROBABILITY


def _heard(term: str, entry: dict[str, Any], seg: dict[str, Any], words: list[dict[str, Any]]) -> bool:
    """ASR heard the term as expected (its display form or a listed equivalent) inside this segment, confidently."""
    forms = {x.lower() for x in [term, *(entry.get('asr_equivalents') or [])]}
    lo, hi = float(seg.get('start') or 0) - 0.05, float(seg.get('end') or 0) + 0.05
    for w in words:
        text = str(w.get('text') or '').strip(' .,;:!?"\'').lower()
        if lo <= float(w.get('start') or 0) < hi and text in forms and float(w.get('probability') or 0) >= MIN_TERM_PROBABILITY:
            return True
    return False


def _owner(manifest: dict[str, Any], listening: dict[str, Any]) -> tuple[bool, str]:
    whole = [c for c in (listening or {}).get('checks') or [] if c.get('segment') == 'all']
    if not whole:
        return False, 'the owner has not listened to the whole narration'
    last = whole[-1]
    if last.get('audio_sha256') != manifest.get('narration_sha256'):
        return False, 'the listening check belongs to another narration'
    if last.get('verdict') != 'ok':
        return False, 'the owner rejected the narration'
    return True, f"owner listened {last.get('at', '')}"
