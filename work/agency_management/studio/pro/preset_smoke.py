"""Phase 8.10b preset qualification: a short smoke test of every voice and every style preset, with times and RAM.
Runs in the factory venv; writes only under the given output folder (test data, never a channel's videos).

    python -m studio.pro.preset_smoke voices <out>              every voice: one short line, heard back by Whisper
    python -m studio.pro.preset_smoke styles <video> <out>      every style: re-render a finished sample in that style

Each voice runs in its own process, so its peak RAM is its own. A voice passes when it loads, speaks the line, and
Whisper hears at least 90 % of the words back. A style passes when render_v2 renders the sample in that single style
and its technical QC is clean; the per-shot style record in timeline_v2.json must name that style."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

LINE = 'On Apollo 13, the crew built a filter from cardboard, plastic bags and tape.'


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def one_voice(preset_id: str, out: Path) -> dict:
    import numpy as np
    import soundfile
    from sections.setup import presets
    from studio.pro import narration_v2 as nv
    p = presets.voice(preset_id)
    vcfg = {k: p[k] for k in ('id', 'engine', 'mode', 'model', 'revision', 'params')}
    t0 = time.time()
    nv.model('en', p['engine'])
    load_s = time.time() - t0
    t1 = time.time()
    y, sr = nv.synth(LINE, 'en', nv.BASE_SEED, vcfg)
    synth_s = time.time() - t1
    y, stats = nv.finish(y, sr)
    wav = out / f'voice_{p["number"]}_{preset_id}.wav'
    soundfile.write(str(wav), y, sr)
    from faster_whisper import WhisperModel
    from sections.common import settings
    asr = WhisperModel(str(settings().get('whisper_model') or ''), device='cpu', compute_type='int8', cpu_threads=4,
                       local_files_only=True)
    segs, _ = asr.transcribe(str(wav), language='en')
    heard = ' '.join(s.text for s in segs)
    want, got = _words(LINE), set(_words(heard.replace('thirteen', '13')))
    recall = sum(1 for w in want if w in got) / len(want)
    seconds = len(y) / sr
    return {'voice': preset_id, 'number': p['number'], 'engine': p['engine'], 'wav': str(wav),
            'seconds': round(seconds, 2), 'load_s': round(load_s, 1), 'synth_s': round(synth_s, 1),
            'realtime': round(synth_s / seconds, 2) if seconds else None, 'heard': heard.strip(),
            'word_recall': round(recall, 3), 'peak_rss_mb': nv.usage()['peak_rss_mb'],
            'ok': bool(seconds > 1 and recall >= .9 and np.isfinite(y).all())}


def voices(out: Path) -> list[dict]:
    from sections.setup import presets
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for v in presets.VOICES:
        t = time.time()
        p = subprocess.run([sys.executable, '-W', 'ignore', '-m', 'studio.pro.preset_smoke', '_voice', v['id'], str(out)],
                           capture_output=True, text=True, timeout=1800)
        last = (p.stdout.strip().splitlines() or [''])[-1]
        try:
            row = json.loads(last)
        except ValueError:
            row = {'voice': v['id'], 'number': v['number'], 'ok': False,
                   'error': (p.stderr or p.stdout).strip().splitlines()[-1:] or ['no output']}
        row['wall_s'] = round(time.time() - t, 1)
        rows.append(row)
        print(json.dumps(row), flush=True)
    (out / 'voices.json').write_text(json.dumps(rows, indent=1), encoding='utf-8')
    return rows


def styles(video: Path, out: Path) -> list[dict]:
    """Copy a rendered sample once per style, pin that single style (same voice) and render it again."""
    from sections.setup import presets, profile
    from studio.pro import render_v2
    snap = json.loads((video / profile.FILE).read_text(encoding='utf-8'))
    creative = (snap.get('payload') or {}).get('creative') or {}
    voice_id = (creative.get('voice') or {}).get('id') or 'kokoro_michael'
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    keep = {'.json', '.wav', '.jsonl'}
    for st in presets.STYLES:
        dst = out / f'style_{st["id"]}'
        if dst.exists():
            shutil.rmtree(dst)
        dst.mkdir(parents=True)
        for f in video.iterdir():                       # inputs only: the render outputs are made fresh
            if f.is_file() and f.suffix in keep and f.name not in ('timeline_v2.json', 'qc.json', 'creative_qc.json',
                                                                   'upload.json', 'state.json', 'performance.json'):
                shutil.copy2(f, dst / f.name)
        for d in ('assets', 'visuals', 'art'):
            if (video / d).is_dir():
                shutil.copytree(video / d, dst / d)
        payload = {**snap['payload'], 'creative': presets.resolve({'voice': voice_id, 'styles': {st['id']: 1.0}})}
        new = {**snap, 'job_id': dst.name, 'payload': payload, 'payload_hash': profile.content_hash(payload),
               'note': 'preset smoke copy (Phase 8.10b) - test data, never published'}
        (dst / profile.FILE).write_text(json.dumps(new, indent=1), encoding='utf-8')
        t = time.time()
        row: dict = {'style': st['id']}
        try:
            render_v2.render(dst)
            tl = json.loads((dst / 'timeline_v2.json').read_text(encoding='utf-8'))
            qc = json.loads((dst / 'qc.json').read_text(encoding='utf-8')) if (dst / 'qc.json').exists() else {}
            per_shot = (tl.get('style') or {}).get('per_shot') or {}
            used = sorted({str(x) for x in per_shot.values()})
            row.update(video=str(dst / 'video.mp4'), styles_used=used, performance=tl.get('performance'),
                       qc_problems=qc.get('fail_reasons') if isinstance(qc, dict) else None,
                       ok=used == [st['id']] and (dst / 'video.mp4').is_file() and qc.get('pass') is True)
        except BaseException as exc:                    # noqa: BLE001 - recorded, the next style still runs
            row.update(ok=False, error=f'{type(exc).__name__}: {str(exc)[:300]}')
        row['wall_s'] = round(time.time() - t, 1)
        rows.append(row)
        print(json.dumps(row), flush=True)
    (out / 'styles.json').write_text(json.dumps(rows, indent=1), encoding='utf-8')
    return rows


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == '_voice':
        print(json.dumps(one_voice(sys.argv[2], Path(sys.argv[3]))))
    elif cmd == 'voices' and len(sys.argv) == 3:
        rows = voices(Path(sys.argv[2]))
        raise SystemExit(0 if all(r.get('ok') for r in rows) else 1)
    elif cmd == 'styles' and len(sys.argv) == 4:
        rows = styles(Path(sys.argv[2]), Path(sys.argv[3]))
        raise SystemExit(0 if all(r.get('ok') for r in rows) else 1)
    else:
        print(__doc__)
        raise SystemExit(2)
