"""Owner listening review in the dashboard (Phase 8.9): play the narration, hear each flagged segment, accept or
reject a word or the whole delivery, or ask for a new take - no terminal. Every verdict is bound to the exact audio
fingerprint of that take (segment hash; the whole-narration verdict to the narration hash): a new take makes old
verdicts stale by itself. Speech recognition output is shown as a diagnostic, never as proof of a wrong word."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from .http import HttpError

OWNER_TAKES = 3
# automatic repairs may spend all of their takes (segments.MAX_ATTEMPTS); the owner keeps a budget of their own on top
# (Apollo DE pilot 27 Nov: a cut-off last sentence had no take left for the owner to ask for)
MAX_TAKES = 3 + OWNER_TAKES
# what a flag means for the owner, in plain words (flags that are about a whole sentence, not one word)
PLAIN = {'low_coverage': 'parts of this sentence were not recognized', 'inserted': 'extra words were heard',
         'repeated': 'a word was heard twice', 'incomplete_ending': 'the sentence may be cut off at the end',
         'dead_air': 'a long silence inside the sentence', 'language_mismatch': 'the language did not sound right',
         'duration': 'the take is much shorter or longer than expected', 'abrupt_end': 'the take may end abruptly',
         'takes_exhausted': 'three automatic takes did not fix it - your ear decides'}


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)


def review(folder: Path, ref: str) -> dict[str, Any]:
    man = _read(folder / 'narration_manifest.json')
    if not man:
        return {'available': False, 'why': 'no narration yet'}
    from sections.voice import align as aligner
    alignment = _read(folder / 'alignment.json')
    listening = _read(folder / 'voice_listening.json')
    audio = {r['id']: r['audio_sha256'] for r in man.get('segments') or []}
    left = aligner.unresolved(alignment, listening, audio) if alignment else {'blocking': [], 'listen': []}
    open_items = left['blocking'] + left['listen']
    checks = listening.get('checks') or []
    segs = []
    for r in man.get('segments') or []:
        sid = r['id']
        mine = [c for c in checks if c.get('segment') == sid]
        flags: dict[str, dict[str, Any]] = {}
        for f in (alignment.get('flags') or []):
            if f.get('segment') != sid or f.get('severity') == 'low':
                continue
            term = str(f.get('term') or f.get('expected') or f.get('kind'))
            row = flags.setdefault(term.lower(), {'term': term, 'kinds': [], 'severity': f['severity'], 'asr_heard': '',
                                                  'label': PLAIN.get(term, term)})
            row['kinds'].append(f['kind'])
            if f.get('heard'):
                row['asr_heard'] = f['heard']
            if f['severity'] == 'critical':
                row['severity'] = 'critical'
        for row in flags.values():
            cur = [c for c in mine if str(c.get('term', '')).lower() == row['term'].lower()]
            last = cur[-1] if cur else None
            row['verdict'] = last.get('verdict') if last and last.get('audio_sha256') == r['audio_sha256'] else None
            row['stale_verdict'] = bool(last and last.get('audio_sha256') != r['audio_sha256'])
            row['open'] = any(str(o.get('term') or o.get('expected') or o.get('kind')).lower() == row['term'].lower()
                              and o.get('segment') == sid for o in open_items)
        regen = [x for x in listening.get('regenerate') or [] if x.get('segment') == sid and x.get('audio_sha256') == r['audio_sha256']]
        segs.append({'id': sid, 'beat_id': r.get('beat_id'), 'text': r.get('display'), 'spoken': r.get('spoken'),
                     'start': r.get('start'), 'end': r.get('end'), 'take': r.get('attempts', 1), 'takes_left': max(0, MAX_TAKES - int(r.get('takes_tried', r.get('attempts', 1)))),
                     'audio_sha256': r['audio_sha256'], 'flags': list(flags.values()), 'regenerate_requested': bool(regen)})
    whole = [c for c in checks if c.get('segment') == 'all']
    last = whole[-1] if whole else None
    return {'available': True, 'job': ref, 'audio_url': f"/api/v2/voice/audio?job={ref}&v={man['narration_sha256'][:12]}",
            'narration_sha256': man['narration_sha256'], 'seconds': man.get('seconds'), 'segments': segs,
            'whole': {'verdict': last.get('verdict') if last and last.get('audio_sha256') == man['narration_sha256'] else None,
                      'stale': bool(last and last.get('audio_sha256') != man['narration_sha256']), 'note': (last or {}).get('note', '')},
            'open_items': len(open_items), 'verdict': _verdict(alignment, man, listening),
            'note': 'Speech recognition is only a hint: "heard" shows what the recognizer wrote, not proof of a wrong word.'}


def _verdict(alignment: dict[str, Any], man: dict[str, Any], listening: dict[str, Any]) -> dict[str, Any]:
    """PASS / REPAIR / HUMAN_REVIEW for the current narration, with the items a listener must judge."""
    if not alignment:
        return {'decision': 'PENDING', 'why': 'not aligned yet', 'human': [], 'below_threshold': []}
    from sections.voice import lexicon, segments, verdict
    v = verdict.decide(alignment, man, listening, segments.MAX_ATTEMPTS, lexicon=lexicon.load(str(man.get('lang') or 'en')))
    return {'decision': v['decision'], 'basis': v['basis'], 'why': v['why'],
            'human': [f"{h.get('segment')}: {h.get('term') or h.get('expected') or PLAIN.get(str(h.get('kind')), h.get('kind'))}"
                      f" - {h.get('why')}" for h in v['human']][:12],
            'below_threshold': v['evidence']['below_threshold'][:8]}


def decide(folder: Path, body: dict[str, Any]) -> dict[str, Any]:
    """{segment, term, verdict ok|wrong, audio_sha256, note} - or segment 'all' for the whole delivery."""
    man = _read(folder / 'narration_manifest.json')
    if not man:
        raise HttpError(409, 'this video has no narration yet')
    seg, term, verdict = str(body.get('segment') or ''), str(body.get('term') or '')[:80], body.get('verdict')
    if verdict not in ('ok', 'wrong'):
        raise HttpError(422, 'verdict must be ok or wrong')
    if seg == 'all':
        current, term = man['narration_sha256'], 'delivery'
    else:
        row = next((r for r in man.get('segments') or [] if r['id'] == seg), None)
        if row is None or not term:
            raise HttpError(422, 'unknown segment or term')
        current = row['audio_sha256']
    if body.get('audio_sha256') != current:
        raise HttpError(409, 'this take changed since you listened - listen again', 'stale_audio')
    path = folder / 'voice_listening.json'
    rec = _read(path) or {'schema_version': 1, 'checks': []}
    rec.setdefault('checks', [])
    rec['checks'] = [c for c in rec['checks'] if not (c.get('segment') == seg and str(c.get('term', '')).lower() == term.lower()
                                                      and c.get('audio_sha256') == current)]
    entry = {'segment': seg, 'term': term, 'verdict': verdict, 'audio_sha256': current, 'note': str(body.get('note') or '')[:300],
             'by': 'owner (dashboard)', 'at': dt.datetime.now().isoformat(timespec='seconds')}
    rec['checks'].append(entry)
    _write(path, rec)
    if verdict == 'ok' and seg != 'all':
        _confirm_term(man, term, current, entry['at'])
    from studio import interventions
    interventions.record(folder, 'listening_verdict', f'{seg} {term}: {verdict}')
    return {'recorded': entry, 'continued': _continue(folder)}


def _confirm_term(man: dict[str, Any], term: str, audio: str, at: str) -> None:
    """A lexicon name the owner heard said correctly is confirmed for this voice and spoken form - later narrations
    with the same name can pass automatically when ASR hears it the same way (sections/voice/verdict.py)."""
    from sections.voice import lexicon, verdict
    lang = str(man.get('lang') or 'en')
    entry = next((e for e in lexicon.load(lang).get('entries') or [] if e['display'].lower() == term.lower()), None)
    if entry is None:
        return
    verdict.record_verified(lang, entry['display'], str(entry.get('spoken') or entry['display']),
                            str((man.get('voice') or {}).get('model') or ''), audio, at)


def regenerate(folder: Path, body: dict[str, Any]) -> dict[str, Any]:
    """Ask for a new take of one segment (bounded); the engine re-runs voice -> align -> render -> review."""
    man = _read(folder / 'narration_manifest.json')
    seg = str(body.get('segment') or '')
    row = next((r for r in man.get('segments') or [] if r['id'] == seg), None)
    if row is None:
        raise HttpError(422, 'unknown segment')
    if body.get('audio_sha256') != row['audio_sha256']:
        raise HttpError(409, 'this take changed since you listened - listen again', 'stale_audio')
    if int(row.get('takes_tried', row.get('attempts', 1))) >= MAX_TAKES:
        raise HttpError(409, f'{seg} already had {MAX_TAKES} takes - change the pronunciation entry instead', 'takes_exhausted')
    from studio import interventions, runner
    from studio.state import Video
    path = folder / 'voice_listening.json'
    rec = _read(path) or {'schema_version': 1, 'checks': []}
    rec.setdefault('regenerate', []).append({'segment': seg, 'audio_sha256': row['audio_sha256'],
                                             'at': dt.datetime.now().isoformat(timespec='seconds'), 'by': 'owner (dashboard)'})
    _write(path, rec)
    try:
        again = runner.rerun_from(Video(folder), 'voice')
    except runner.RepairRefused as exc:
        raise HttpError(409, str(exc), 'not_available') from exc
    interventions.record(folder, 'regenerate_segment', seg)
    return {'requested': seg, 'runs_again': again}


def _continue(folder: Path) -> list[str]:
    """When no pronunciation item is open any more, a video held at align or review continues by itself."""
    from sections.voice import align as aligner
    from studio import runner
    from studio.state import Video
    man = _read(folder / 'narration_manifest.json')
    audio = {r['id']: r['audio_sha256'] for r in man.get('segments') or []}
    left = aligner.unresolved(_read(folder / 'alignment.json'), _read(folder / 'voice_listening.json'), audio)
    st = Video(folder).load()
    status = {s: (st.get('stages', {}).get(s) or {}).get('status') for s in ('align', 'review')}
    from sections.review.creative_v2 import owner_listened
    if status['align'] == 'failed' and not left['blocking']:
        held = ['align']
    elif status['review'] == 'failed' and owner_listened(folder)[0]:
        held = ['review']                     # the creative review can now rate voice and audio
    else:
        return []
    try:
        again: list[str] = runner.rerun_from(Video(folder), held[0])
    except runner.RepairRefused:
        return []
    return again
