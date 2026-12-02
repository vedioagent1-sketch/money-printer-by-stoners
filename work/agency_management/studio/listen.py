"""Owner listening check for documentary_v2 narration (Phase 8.5): only a person can confirm pronunciation.

The record is bound to the exact take (segment audio hash): a re-take needs a new check. Written by the owner from the
command line (or the dashboard), never by an AI step."""
import datetime as dt
import json
import subprocess
from pathlib import Path

from .state import read_json, write_json


def pending(folder: Path) -> list[dict]:
    from sections.voice import align as aligner
    man = read_json(folder / 'narration_manifest.json') or {}
    res = read_json(folder / 'alignment.json') or {}
    audio = {r['id']: r['audio_sha256'] for r in man.get('segments') or []}
    left = aligner.unresolved(res, read_json(folder / 'voice_listening.json') or {}, audio) if res else {'blocking': [], 'listen': []}
    spans = {r['id']: (r['start'], r['end'], r['display']) for r in man.get('segments') or []}
    out, seen = [], set()
    for f in left['blocking'] + left['listen']:
        key = (f.get('segment'), str(f.get('term') or f.get('expected') or f['kind']).lower())
        if key in seen:
            continue
        seen.add(key)
        seg = str(f.get('segment') or '')
        a, b, text = spans.get(seg, (0, 0, ''))
        out.append({'segment': seg, 'term': f.get('term') or f.get('expected') or f.get('kind'), 'kind': f['kind'],
                    'severity': f['severity'], 'heard_by_asr': f.get('heard', ''), 'from': a, 'to': b, 'text': text})
    return out


def listen(folder: Path, args: list) -> str:
    folder = Path(folder)
    man = read_json(folder / 'narration_manifest.json') or {}
    if not man:
        return 'no narration_manifest.json in ' + str(folder)
    if not args or args == ['--export']:
        items = pending(folder)
        if '--export' in args:
            out = folder / 'reports' / 'listen'
            out.mkdir(parents=True, exist_ok=True)
            for r in man['segments']:
                subprocess.run(['ffmpeg', '-v', 'error', '-i', str(folder / 'narration.wav'), '-ss', str(r['start']),
                                '-to', str(r['end']), '-y', str(out / f"{r['id']}.wav")], check=True)
        lines = [f"{i['segment']} {i['from']:.2f}-{i['to']:.2f}s  [{i['severity']}] {i['term']}"
                 + (f" (ASR heard: {i['heard_by_asr']})" if i['heard_by_asr'] else '') + f"\n    {i['text']}" for i in items]
        return '\n'.join(lines) or 'nothing waiting for a listening check'
    segment, term, verdict = args[0], args[1], args[2]
    if verdict not in ('ok', 'wrong'):
        raise SystemExit('verdict must be ok or wrong')
    seg = next((r for r in man['segments'] if r['id'] == segment), None)
    if not seg:
        raise SystemExit(f'no segment {segment}')
    rec = read_json(folder / 'voice_listening.json') or {'schema_version': 1, 'checks': []}
    rec['checks'] = [c for c in rec['checks'] if not (c['segment'] == segment and c['term'].lower() == term.lower())]
    rec['checks'].append({'segment': segment, 'term': term, 'verdict': verdict, 'audio_sha256': seg['audio_sha256'],
                          'note': args[3] if len(args) > 3 else '', 'by': 'owner',
                          'at': dt.datetime.now().isoformat(timespec='seconds')})
    write_json(folder / 'voice_listening.json', rec)
    if verdict == 'ok':
        from sections.ui.voice_review import _confirm_term
        _confirm_term(man, term, seg['audio_sha256'], rec['checks'][-1]['at'])
    from . import interventions
    interventions.record(folder, 'listening_verdict', f'{segment} {term}: {verdict}', by='owner (command line)')
    return json.dumps(rec['checks'][-1], ensure_ascii=False)
