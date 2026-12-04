"""documentary_v2 narration and alignment (Phase 8.5) - runs in the factory venv (torch, Chatterbox, faster-whisper).

    python -m studio.pro.narration_v2 voice <video folder>     segments -> narration.wav -> alignment -> repair (<=2)
    python -m studio.pro.narration_v2 speak <folder> [--only b02-01,b04-02]
    python -m studio.pro.narration_v2 align <folder>

Segments come from the editorial-locked beats (sections.voice.segments); every segment is cached under a fingerprint
of its spoken text, language, model, voice parameters, seed and pronunciation-rule revisions, so a repair re-renders
only the flagged segments and an unchanged script re-uses every take. Each take is trimmed and levelled the same way
(silence trim with fixed pre-roll / tail, short fades, speech-RMS normalisation) and joined with controlled silence
outside speech. Whisper runs on the voice-only narration; the alignment is keyed by the narration hash so unchanged
audio re-uses it and any audio change invalidates it (and with it the timeline, captions, render and review)."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from sections.voice import align as aligner
from sections.voice import lexicon, segments
from ..state import read_json, write_json
from ..usage import usage

CACHE = Path(os.environ.get('FACTORY_VOICE_CACHE') or Path.home() / '.cache' / 'factory-voice-segments')
BASE_SEED = 1013
VOICES = {
    # documentary delivery: calmer than the Shorts default (.6 / .4), steadier pacing
    'en': {'model': 'ResembleAI/chatterbox (ChatterboxTTS)', 'revision': 'chatterbox-tts 0.1.3',
           'params': {'exaggeration': 0.5, 'cfg_weight': 0.5, 'temperature': 0.8}},
    'de': {'model': 'ResembleAI/chatterbox (ChatterboxMultilingualTTS, de)', 'revision': 'chatterbox-tts 0.1.3',
           'params': {'exaggeration': 0.45, 'cfg_weight': 0.5, 'temperature': 0.8}},
}
WHISPER = {'en': 'whisper_model', 'de': 'whisper_model_multi'}
TARGET_RMS_DB = -20.0
ASR_PAD = 0.5
PRE_ROLL, TAIL = 0.05, 0.09


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- inputs
def voice_config(folder: Path, lang: str) -> dict:
    """The voice this video was created with: the channel's chosen preset, frozen in creative_profile.json
    (Phase 8.10); videos created before presets keep the original Chatterbox sentence method."""
    from sections.setup import profile
    snap = profile.load(folder) or {}
    preset = ((snap.get('payload') or {}).get('creative') or {}).get('voice')
    if not preset:
        return {'engine': 'chatterbox', 'mode': 'sentence', 'id': 'chatterbox_sentences', **VOICES[lang]}
    if lang not in preset.get('languages', []):
        raise SystemExit(f"voice preset {preset['id']} has no {lang} voice - choose a voice for this language")
    return {k: preset[k] for k in ('id', 'engine', 'mode', 'model', 'revision', 'params')}


def unit_for(vcfg: dict) -> str:
    return 'beat' if vcfg.get('mode') == 'paragraph' else 'sentence'


def inputs(folder: Path) -> tuple[str, list[dict], dict]:
    from sections.setup import profile
    snap = profile.load(folder)
    if not snap:
        raise SystemExit('no creative_profile.json: not a documentary_v2 video')
    lang = str(snap.get('locale') or snap['payload'].get('lang') or 'en')
    beats = (read_json(folder / 'beats.json') or {}).get('beats') or []
    if not beats:
        raise SystemExit('no beats.json: run the editorial review first')
    return lang, beats, lexicon.load(lang)


# ---------------------------------------------------------------- one take
_MODEL: dict = {}
# the model files each local engine loads, and the installer item that downloads them (install_assets.py)
from sections.setup.presets import INSTALL_ITEM as ENGINE_INSTALL, MODEL_FILES as ENGINE_FILES  # noqa: E402
ENGINE_PACKAGE = {'kokoro': 'kokoro-onnx', 'piper': 'piper-tts', 'chatterbox': 'chatterbox-tts'}


class VoiceUnavailable(SystemExit):
    """A chosen voice cannot be used on this computer: one plain sentence for the owner, never a traceback."""


def models_dir() -> Path:
    from studio import legacy
    return legacy.PROJECT / 'work' / 'comic_pipeline' / 'models'


def engine_problem(engine: str) -> str | None:
    """Why this engine cannot run here (missing model file / missing package), or None."""
    import importlib.util
    missing = [models_dir().joinpath(*parts) for parts in ENGINE_FILES.get(engine, ())
               if not models_dir().joinpath(*parts).is_file()]
    if missing:
        return (f'the {engine} voice model is not installed (missing {missing[0].name}) - run '
                f'"python install_assets.py --only {ENGINE_INSTALL[engine]}" or choose another voice')
    mod = {'kokoro': 'kokoro_onnx', 'piper': 'piper', 'chatterbox': 'chatterbox'}.get(engine)
    if mod and importlib.util.find_spec(mod) is None:
        return (f'the {engine} voice needs the Python package {ENGINE_PACKAGE[engine]} - run '
                f'"pip install -r requirements.txt" in the factory environment or choose another voice')
    return None


def model(lang: str, engine: str = 'chatterbox'):
    key = f'{engine}:{lang}'
    if key not in _MODEL:
        from studio import legacy
        why = engine_problem(engine) if engine in ENGINE_FILES else None
        if why:
            raise VoiceUnavailable(f'Voice cannot be used: {why}')
        models = models_dir()
        try:
            if engine == 'kokoro':
                from kokoro_onnx import Kokoro
                _MODEL[key] = Kokoro(str(models / 'kokoro' / 'kokoro-v1.0.onnx'), str(models / 'kokoro' / 'voices-v1.0.bin'))
            elif engine == 'piper':
                from piper import PiperVoice
                _MODEL[key] = PiperVoice.load(str(models / 'piper' / 'en_GB-cori-high.onnx'))
            else:
                legacy.add_import_paths()
                import tts_chatterbox
                _MODEL[key] = tts_chatterbox.model() if lang == 'en' else tts_chatterbox.model_mtl()
        except (ImportError, OSError) as exc:          # a broken install: say which voice and what to do
            raise VoiceUnavailable(f'Voice cannot be used: the {engine} voice failed to load ({type(exc).__name__}: '
                                   f'{str(exc)[:160]}) - run install_assets.py again or choose another voice') from exc
    return _MODEL[key]


def synth(text: str, lang: str, seed: int, vcfg: dict | None = None) -> tuple[np.ndarray, int]:
    vcfg = vcfg or {'engine': 'chatterbox', **VOICES[lang]}
    engine, p = vcfg.get('engine', 'chatterbox'), vcfg['params']
    from . import names
    if engine == 'kokoro':                                 # deterministic: a re-take of the same text is identical
        k = model(lang, 'kokoro')
        if names.MARK.search(text):                        # names from the pronunciation list: exact sounds
            ph = names.phonemes(text, lambda t: k.tokenizer.phonemize(t, p['lang']))
            y, sr = k.create(ph, voice=p['voice'], speed=float(p['speed']), lang=p['lang'], is_phonemes=True)
        else:
            y, sr = k.create(text, voice=p['voice'], speed=float(p['speed']), lang=p['lang'])
        return np.asarray(y, np.float32), int(sr)
    text = names.plain(text)
    if engine == 'piper':
        chunks = list(model(lang, 'piper').synthesize(text))
        return np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32), int(chunks[0].sample_rate)
    import torch
    m = model(lang)
    torch.manual_seed(seed)
    np.random.seed(seed % (2 ** 32))
    with torch.inference_mode():
        if lang == 'en':
            wav = m.generate(text, exaggeration=p['exaggeration'], cfg_weight=p['cfg_weight'], temperature=p['temperature'])
        else:
            wav = m.generate(text, language_id=lang, exaggeration=p['exaggeration'], cfg_weight=p['cfg_weight'],
                             temperature=p['temperature'])
    return wav.squeeze(0).numpy().astype(np.float32), int(m.sr)


def finish(x: np.ndarray, sr: int) -> tuple[np.ndarray, dict]:
    """Same treatment for every take: trim silence (relative to the take's peak), fixed pre-roll and tail, short
    fades, speech-RMS normalisation, peak ceiling. Records what was trimmed and whether speech ran to the edge."""
    frame = max(1, int(sr * 0.01))
    n = len(x) // frame
    if n == 0:
        return x, {'head': 0.0, 'tail': 0.0, 'abrupt_end': False, 'gain_db': 0.0}
    env = np.sqrt(np.mean(x[:n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(env / (env.max() + 1e-12) + 1e-12)
    voiced = np.where(db > -40)[0]
    a, b = (int(voiced[0]), int(voiced[-1]) + 1) if len(voiced) else (0, n)
    abrupt = b >= n - 1 and db[-1] > -20                     # speech still loud in the last 10 ms of the take
    s0 = max(0, a * frame - int(PRE_ROLL * sr))
    s1 = min(len(x), b * frame + int(TAIL * sr))
    y = x[s0:s1].copy()
    active = env[a:b]
    rms = float(np.sqrt(np.mean(active[active > env.max() * 0.1] ** 2))) if len(active) else float(np.sqrt(np.mean(y ** 2)))
    gain = 10 ** ((TARGET_RMS_DB - 20 * np.log10(rms + 1e-12)) / 20)
    y *= gain
    peak = float(np.abs(y).max() or 1.0)
    if peak > 0.89:                                           # -1 dBFS ceiling
        y *= 0.89 / peak
    fi, fo = int(0.006 * sr), int(0.025 * sr)
    if len(y) > fi + fo:
        y[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)
        y[-fo:] *= np.linspace(1, 0, fo, dtype=np.float32)
    return y.astype(np.float32), {'head': round(s0 / sr, 3), 'tail': round((len(x) - s1) / sr, 3),
                                  'abrupt_end': bool(abrupt), 'gain_db': round(20 * np.log10(gain), 2)}


def take(seg: dict, lang: str, seed: int, stats: dict, vcfg: dict | None = None) -> tuple[np.ndarray, int, dict]:
    """Cached take for (segment, seed, voice); synthesized and stored when missing."""
    import soundfile
    vcfg = vcfg or {'engine': 'chatterbox', 'mode': 'sentence', **VOICES[lang]}
    fp = segments.fingerprint(seg, lang, vcfg, seed)
    wav, meta = CACHE / f'{fp}.wav', CACHE / f'{fp}.json'
    if wav.exists() and meta.exists():
        y, sr = soundfile.read(str(wav), dtype='float32')
        info = json.loads(meta.read_text(encoding='utf-8'))
        if info.get('audio_sha256') == sha_bytes(y.tobytes()):
            stats['cache_hits'] += 1
            return y, int(sr), {**info, 'cache_hit': True}
    t = time.time()
    raw, sr = synth(seg['spoken'], lang, seed, vcfg)
    secs = time.time() - t
    y, trim = finish(raw, sr)
    stats['synth_seconds'] += secs
    stats['synthesized'] += 1
    info = {'fingerprint': fp, 'seed': seed, 'spoken': seg['spoken'], 'lang': lang, 'voice': vcfg,
            'raw_seconds': round(len(raw) / sr, 3), 'seconds': round(len(y) / sr, 3), 'trim': trim,
            'synth_seconds': round(secs, 2), 'audio_sha256': sha_bytes(y.tobytes()), 'sr': sr}
    CACHE.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(wav), y, sr, subtype='FLOAT')
    meta.write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding='utf-8')
    return y, sr, {**info, 'cache_hit': False}


# ---------------------------------------------------------------- narration
def speak(folder: Path, only: list[str] | None = None, owner: bool = False, pick: dict | None = None) -> dict:
    """Synthesize (or re-use) every segment; `only` = segments to re-take with the next seed (repair). Automatic
    repairs stop at MAX_ATTEMPTS takes per segment: an exhausted segment keeps its current take (it stays flagged
    for the owner's listening) while the other targets are still re-taken. `owner`: the owner asked for these takes
    (dashboard Regenerate) - always a new seed."""
    import soundfile
    t0 = time.time()
    lang, beats, lex = inputs(folder)
    vcfg = voice_config(folder, lang)
    segs = segments.plan(beats, lang, lex, unit_for(vcfg))
    old = {s['id']: s for s in (read_json(folder / 'narration_manifest.json') or {}).get('segments') or []}
    cuts = (read_json(folder / 'voice_cuts.json') or {}).get('cuts') or {}
    stats = {'cache_hits': 0, 'synthesized': 0, 'synth_seconds': 0.0}
    audio, rows = {}, []
    sr = 0
    for s in segs:
        prev = old.get(s['id'])
        same_text = prev and prev.get('spoken') == s['spoken']
        attempts = int(prev.get('attempts', 1)) if same_text else 1
        tried = max(attempts, int(prev.get('takes_tried', attempts))) if same_text else 1
        if pick and s['id'] in pick:                    # go back to an earlier, better take (its audio is cached)
            attempts = int(pick[s['id']])
        exhausted = False
        if only and s['id'] in only:
            if owner or tried < segments.MAX_ATTEMPTS:
                attempts = tried + 1
            else:
                # Apollo DE pilot (27 Nov): one exhausted segment used to stop the whole repair round, so a run-on
                # take in another segment was never re-taken. Keep this take; repair the others.
                exhausted = True
        cap = max(attempts, segments.MAX_ATTEMPTS)
        lo, hi = segments.expected_seconds(s['spoken'], lang)
        while True:
            seed = BASE_SEED + attempts - 1
            y, sr, info = take(s, lang, seed, stats, vcfg)
            if lo <= info['seconds'] <= hi or attempts >= cap or exhausted:
                break
            attempts += 1                                  # run-on / truncated take: next seed, bounded
        flags = []
        if not lo <= info['seconds'] <= hi:
            flags.append({'kind': 'duration', 'seconds': info['seconds'], 'window': [lo, hi], 'severity': 'high'})
        if info['trim']['abrupt_end']:
            flags.append({'kind': 'abrupt_end', 'severity': 'high'})
        if exhausted:
            flags.append({'kind': 'takes_exhausted', 'attempts': attempts, 'severity': 'high'})
        take_sha = info['audio_sha256']
        cut = cuts.get(s['id']) or {}
        if cut.get('take_sha256') == take_sha and 0 < float(cut.get('end') or 0) < len(y) / sr:
            y = cut_tail(y, sr, float(cut['end']))
            info = {**info, 'audio_sha256': sha_bytes(y.tobytes()), 'seconds': round(len(y) / sr, 3)}
            flags = [f for f in flags if f['kind'] != 'duration' or not lo <= info['seconds'] <= hi]
        audio[s['id']] = y
        rows.append({k: v for k, v in s.items() if k != 'pieces'} | {
            'take_sha256': take_sha, 'cut_end': cut.get('end') if cut.get('take_sha256') == take_sha else None,
            'seed': seed, 'attempts': attempts, 'takes_tried': max(tried, attempts), 'fingerprint': info['fingerprint'], 'audio_sha256': info['audio_sha256'],
            'seconds': info['seconds'], 'raw_seconds': info['raw_seconds'], 'trim': info['trim'],
            'cache_hit': info['cache_hit'], 'synth_seconds': info['synth_seconds'], 'flags': flags,
            'reused_unchanged': bool(prev and prev.get('audio_sha256') == info['audio_sha256'])})
    places = segments.layout(segs, {r['id']: r['seconds'] for r in rows}, sr)
    total = places[-1]['offset_samples'] + places[-1]['samples'] + int(TAIL * sr)
    out = np.zeros(total, np.float32)
    for r, p in zip(rows, places):
        y = audio[r['id']]
        out[p['offset_samples']:p['offset_samples'] + len(y)] = y
        r.update(offset_samples=p['offset_samples'], start=p['start'], end=p['end'])
    path = folder / 'narration.wav'
    soundfile.write(str(path), out, sr, subtype='FLOAT')
    manifest = {'schema_version': 1, 'lang': lang, 'voice': vcfg, 'sample_rate': sr,
                'lexicon_revision': lex.get('revision'), 'normalizer_revision': lexicon.NORMALIZER_REVISION,
                'narration_sha256': sha_file(path), 'seconds': round(total / sr, 3), 'segments': rows,
                'listen': sorted({n for r in rows for n in r['listen']}),
                'performance': {**{k: round(v, 2) if isinstance(v, float) else v for k, v in stats.items()},
                                'segments': len(rows), 'repair_only': only or [], 'wall_seconds': round(time.time() - t0, 1),
                                **usage()}}
    write_json(folder / 'narration_manifest.json', manifest)
    return manifest


def align(folder: Path) -> dict:
    t0 = time.time()
    lang, beats, lex = inputs(folder)
    man = read_json(folder / 'narration_manifest.json') or {}
    path = folder / 'narration.wav'
    audio_sha = sha_file(path)
    if man.get('narration_sha256') != audio_sha:
        raise SystemExit('narration.wav does not match narration_manifest.json - synthesize again')
    from sections.common import settings
    model_path = str(settings().get(WHISPER.get(lang, 'whisper_model_multi')) or '')
    key = {'audio_sha256': audio_sha, 'asr_model': Path(model_path).name or model_path, 'lang': lang,
           'aligner_revision': aligner.ALIGNER_REVISION, 'asr_pad': ASR_PAD, 'normalizer_revision': lexicon.NORMALIZER_REVISION,
           'lexicon_revision': lex.get('revision')}
    old = read_json(folder / 'alignment.json') or {}
    if old.get('key') == key:
        old['reused'] = True
        return old
    from faster_whisper import WhisperModel
    import soundfile
    import tempfile
    asr = WhisperModel(model_path, device='cpu', compute_type='int8', cpu_threads=4, local_files_only=True)
    # Whisper drops a word that starts at the very first samples ("On Apollo 13" -> "Apollo 13"): it hears a copy
    # with ASR_PAD seconds of silence in front; the timings are shifted back. The narration itself is unchanged.
    y, sr = soundfile.read(str(path), dtype='float32')
    with tempfile.TemporaryDirectory() as tmp:
        padded = Path(tmp) / 'asr.wav'
        soundfile.write(str(padded), np.concatenate([np.zeros(int(ASR_PAD * sr), np.float32), y]), sr, subtype='FLOAT')
        segs_iter, info = asr.transcribe(str(padded), language=None if lang != 'en' else 'en', word_timestamps=True,
                                         vad_filter=False, condition_on_previous_text=False)
        words = [{'text': w.word, 'start': max(0.0, w.start - ASR_PAD), 'end': max(0.0, w.end - ASR_PAD),
                  'probability': w.probability} for s in segs_iter for w in (s.words or [])]
    segs = segments.plan(beats, lang, lex, unit_for(voice_config(folder, lang)))
    spans = {r['id']: (float(r['start']), float(r['end'])) for r in man['segments']}
    result = aligner.align(segs, words, lang, lex, spans, (info.language, float(info.language_probability)))
    out = {'schema_version': 1, 'key': key, **result, 'asr_words': words,
           'asr_language': [info.language, round(float(info.language_probability), 3)],
           'note': 'ASR accuracy is a diagnostic only; pronunciation of listed terms needs a human listener.',
           'performance': {'wall_seconds': round(time.time() - t0, 1), **usage()}}
    write_json(folder / 'alignment.json', out)
    return out


TAIL_PAD = 0.15


def take_score(result: dict, sid: str) -> tuple:
    """Detected defects of one segment's current take: (critical, high, medium flags, missing coverage)."""
    fl = [f for f in result.get('flags') or [] if f.get('segment') == sid]
    cov = next((float(r.get('coverage') or 0) for r in result.get('segments') or [] if r['id'] == sid), 0.0)
    return (sum(f['severity'] == 'critical' for f in fl), sum(f['severity'] == 'high' for f in fl),
            sum(f['severity'] == 'medium' for f in fl), round(1 - cov, 3))


def cut_tail(y, sr: int, end: float):
    """The take up to `end` seconds with a 40 ms fade-out."""
    y = np.array(y[:int(end * sr)], dtype=np.float32)
    n = min(len(y), int(0.04 * sr))
    if n:
        y[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return y


def run_on_cuts(result: dict, manifest: dict) -> dict:
    """Segments whose take goes on speaking after its last scripted word (Chatterbox babble, Apollo DE d06-02): cut
    the take TAIL_PAD after that word. Only when the last word itself was recognised and ASR heard extra words after
    it inside the same segment - the scripted speech is never shortened."""
    out = {}
    words = result.get('words') or []
    asr = result.get('asr_words') or []
    for r in manifest.get('segments') or []:
        own = [w for w in words if w.get('segment') == r['id']]
        if not own or not own[-1].get('aligned'):
            continue
        last_end = float(own[-1]['end'])
        extra = [w for w in asr if last_end + 0.05 < float(w['start']) < float(r['end'])
                 and str(w.get('text') or '').strip(' .,;:!?-')]
        nxt = [str(x).strip(' .,;:!?"').lower() for x in str(r.get('next') or '').split()]
        heard = [str(w['text']).strip(' .,;:!?"').lower() for w in extra]
        if heard and heard == nxt[:len(heard)]:
            continue                # ASR timed the NEXT segment's first words early ("... Form. Im April"): not a run-on
        if extra:
            end = last_end - float(r['start']) + TAIL_PAD
            if r.get('cut_end') is not None:            # already cut once: cut relative to the original take
                end = min(end, float(r['cut_end']))
            out[r['id']] = {'take_sha256': r.get('take_sha256') or r['audio_sha256'], 'end': round(end, 3),
                            'heard_after': ' '.join(str(w['text']).strip() for w in extra)[:120]}
    return out


def voice(folder: Path) -> dict:
    """Full stage: speak -> align -> repair flagged segments (at most two rounds) -> final full alignment."""
    t0 = time.time()
    # owner asked for a new take of a segment (dashboard "Regenerate"), for the take that is current now
    old_man = read_json(folder / 'narration_manifest.json') or {}
    current = {r['id']: r['audio_sha256'] for r in old_man.get('segments') or []}
    asked = sorted({r['segment'] for r in (read_json(folder / 'voice_listening.json') or {}).get('regenerate') or []
                    if current.get(r.get('segment')) == r.get('audio_sha256')})
    man = speak(folder, only=asked or None, owner=bool(asked))
    first = {'synth_seconds': man['performance']['synth_seconds'], 'wall_seconds': man['performance']['wall_seconds']}
    result = align(folder)
    rounds = []
    for _ in range(3):
        new_cuts = {k: v for k, v in run_on_cuts(result, man).items()
                    if ((read_json(folder / 'voice_cuts.json') or {}).get('cuts') or {}).get(k) != v}
        if new_cuts:                              # cutting a run-on tail is cheaper and safer than a new take
            rec = read_json(folder / 'voice_cuts.json') or {'schema_version': 1, 'cuts': {}}
            rec['cuts'].update(new_cuts)
            write_json(folder / 'voice_cuts.json', rec)
            man = speak(folder)
            result = align(folder)
            rounds.append({'targets': sorted(new_cuts), 'kind': 'cut_run_on_tail', 'cuts': new_cuts,
                           'flags_after': len(aligner.blocking(result))})
            continue
        break
    history: dict = {}                               # segment -> {take number: defect score} (lower is better)

    def remember(res, m):
        for r in m['segments']:
            history.setdefault(r['id'], {})[int(r['attempts'])] = take_score(res, r['id'])
    remember(result, man)
    for _ in range(2):
        spent = {r['id'] for r in man['segments'] if int(r.get('takes_tried', r['attempts'])) >= segments.MAX_ATTEMPTS}
        targets = sorted((set(aligner.repair_targets(result)) | {r['id'] for r in man['segments'] if r['flags']}) - spent)
        if not targets:
            break
        r0 = time.time()
        try:
            man = speak(folder, only=targets)
        except SystemExit as exc:
            rounds.append({'targets': targets, 'stopped': str(exc)})
            break
        result = align(folder)
        remember(result, man)
        rounds.append({'targets': targets, 'wall_seconds': round(time.time() - r0, 1),
                       'synthesized': man['performance']['synthesized'], 'cache_hits': man['performance']['cache_hits'],
                       'flags_after': len(aligner.blocking(result))})
    # keep the best take made, not the last one (27 Nov experiment: German takes vary widely by seed). "Best" means the
    # fewest detected defects - ASR finds defects, it never proves a pronunciation right.
    current = {r['id']: int(r['attempts']) for r in man['segments']}
    pick = {sid: min(h, key=lambda k: (h[k], k)) for sid, h in history.items() if len(h) > 1}
    pick = {sid: k for sid, k in pick.items() if k != current.get(sid) and history[sid][k] < history[sid][current[sid]]}
    if pick:
        man = speak(folder, pick=pick)
        result = align(folder)
        rounds.append({'targets': sorted(pick), 'kind': 'best_take_kept', 'takes': pick,
                       'flags_after': len(aligner.blocking(result))})
    audio = {r['id']: r['audio_sha256'] for r in man['segments']}
    left = aligner.unresolved(result, read_json(folder / 'voice_listening.json') or {}, audio)
    status = {'blocking': left['blocking'] + [f | {'segment': r['id']} for r in man['segments'] for f in r['flags']],
              'listen': sorted({str(f.get('term') or f.get('expected')) for f in left['listen']}), 'accuracy': result['accuracy'], 'repair_rounds': rounds,
              'first_pass': first, 'wall_seconds': round(time.time() - t0, 1), **usage()}
    from sections.voice import verdict as vv
    v = vv.decide(result, man, read_json(folder / 'voice_listening.json') or {}, segments.MAX_ATTEMPTS,
                  lexicon=lexicon.load(man['lang']))
    status['verdict'] = {k: v[k] for k in ('decision', 'basis', 'why', 'segments', 'evidence')} | {
        'human': [{k: h.get(k) for k in ('kind', 'segment', 'term', 'expected', 'heard', 'why')} for h in v['human']]}
    write_json(folder / 'voice_report.json', status)
    return status


if __name__ == '__main__':
    cmd, where = sys.argv[1], Path(sys.argv[2])
    only = sys.argv[sys.argv.index('--only') + 1].split(',') if '--only' in sys.argv else None
    res = {'voice': lambda: voice(where), 'speak': lambda: speak(where, only), 'align': lambda: align(where)}[cmd]()
    print(json.dumps({k: res.get(k) for k in ('accuracy', 'seconds', 'listen', 'blocking', 'performance', 'repair_rounds')
                      if k in res}, ensure_ascii=False, default=str)[:3000])
