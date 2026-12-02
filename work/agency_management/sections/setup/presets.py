"""Creative presets (Phase 8.10): every narration voice and video style the factory can make, kept permanently.

A preset is data, not code: adding a voice or a style later means adding one entry here (with its preview file);
nothing else in the factory has to change. Presets are never deleted - a retired one gets ``"retired": True``.

A channel's choice (``creative_prefs.json``, see ``choose``) names one voice and one or more styles with weights.
``resolve`` turns that choice into the concrete production settings that the writer, the picture research, the
voice, the renderer, the sound mix and the creative review read; ``sections.setup.profile`` stores the resolved
settings in every video's immutable ``creative_profile.json`` so a later change never alters a running video.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import time
from typing import Any

REGISTRY_VERSION = 1
PREFS_FILE = 'creative_prefs.json'
PREFS_SCHEMA = 1

# Measured on the owner's laptop (i5-10210U, CPU only), 27 Nov 2026, same 55-word script:
# outputs/voice_bench_8_10/RESULTS.md. 'realtime' = generation seconds per second of speech.
VOICES: list[dict[str, Any]] = [
    {'id': 'chatterbox_sentences', 'number': 1, 'name': 'Chatterbox · sentence by sentence (old factory method)',
     'engine': 'chatterbox', 'mode': 'sentence', 'languages': ['en', 'de'],
     'model': 'ResembleAI/chatterbox (ChatterboxTTS)', 'revision': 'chatterbox-tts 0.1.3',
     'params': {'exaggeration': 0.5, 'cfg_weight': 0.5, 'temperature': 0.8},
     'preview': 'voices/1_chatterbox_sentence_by_sentence.m4a',
     'measured': {'words_per_second': 3.13, 'realtime': 8.7, 'peak_ram_mb': 6623}},
    {'id': 'chatterbox_paragraph', 'number': 2, 'name': 'Chatterbox · whole paragraph, more expressive',
     'engine': 'chatterbox', 'mode': 'paragraph', 'languages': ['en', 'de'],
     'model': 'ResembleAI/chatterbox (ChatterboxTTS)', 'revision': 'chatterbox-tts 0.1.3',
     'params': {'exaggeration': 0.65, 'cfg_weight': 0.35, 'temperature': 0.8},
     'preview': 'voices/2_chatterbox_paragraph_expressive.m4a',
     'measured': {'words_per_second': 3.35, 'realtime': 8.8, 'peak_ram_mb': 6624}},
    {'id': 'kokoro_michael', 'number': 3, 'name': 'Kokoro v1.0 · male (am_michael)',
     'engine': 'kokoro', 'mode': 'paragraph', 'languages': ['en'],
     'model': 'kokoro-v1.0.onnx + voices-v1.0.bin', 'revision': 'kokoro-onnx 0.4.7',
     'params': {'voice': 'am_michael', 'speed': 0.92, 'lang': 'en-us'},
     'preview': 'voices/3_kokoro_male_michael.m4a',
     'measured': {'words_per_second': 2.28, 'realtime': 0.4, 'peak_ram_mb': 954}},
    {'id': 'kokoro_heart', 'number': 4, 'name': 'Kokoro v1.0 · female (af_heart)',
     'engine': 'kokoro', 'mode': 'paragraph', 'languages': ['en'],
     'model': 'kokoro-v1.0.onnx + voices-v1.0.bin', 'revision': 'kokoro-onnx 0.4.7',
     'params': {'voice': 'af_heart', 'speed': 0.92, 'lang': 'en-us'},
     'preview': 'voices/4_kokoro_female_heart.m4a',
     'measured': {'words_per_second': 2.52, 'realtime': 0.5, 'peak_ram_mb': 917}},
    {'id': 'piper_cori', 'number': 5, 'name': 'Piper · British female (en_GB-cori-high)',
     'engine': 'piper', 'mode': 'paragraph', 'languages': ['en'],
     'model': 'piper/en_GB-cori-high.onnx', 'revision': 'piper-tts 1.8.0',
     'params': {'voice': 'en_GB-cori-high'},
     'preview': 'voices/5_piper_cori_british.m4a',
     'measured': {'words_per_second': 2.95, 'realtime': 0.2, 'peak_ram_mb': 330}},
]

# Beat purposes come from sections.writing.documentary.PURPOSES, shot purposes from sections.planning.director.PURPOSES.
# 'affinity' says how strongly a style suits a moment; the renderer picks, per shot, the style with the highest
# weight x affinity, so a 50/50 hybrid uses each style where it serves the story best.
STYLES: list[dict[str, Any]] = [
    {'id': 'cinematic', 'number': 1, 'name': 'Cinematic', 'preview': 'styles/cinematic.mp4',
     'description': 'High-energy documentary: real moving footage first, titles that slam in, impact flashes, '
                    'film grain, a low drone under the voice.',
     'writing': {'tone': 'vivid and urgent; short concrete sentences; present-tense action verbs',
                 'hook': 'open on the most visual moment and its date'},
     'research': {'prefer': ['moving footage', 'wide establishing shots', 'action moments'],
                  'queries_hint': 'launch, explosion, crowd, wide view, film'},
     'render': {'film': 'band', 'still': 'push', 'impact': True, 'title': 'slam', 'background': 'blur',
                'caption': {'font': 'display', 'highlight': [255, 214, 64], 'plate': False},
                'grain': 0.07, 'vignette': 0.55, 'push': 0.10},
     'sound': {'bed': 'drone_pulse', 'cut': 'whoosh', 'impact': 'boom', 'text': None, 'tension': None},
     'affinity': {'beat': {'hook': .8, 'stakes': .6, 'context': .35, 'complication': .45, 'mechanism': .3,
                           'turn': .75, 'outcome': .7, 'takeaway': .45},
                  'shot': {'establish': .8, 'evidence': .3, 'explain': .3, 'detail': .35, 'comparison': .4,
                           'consequence': .75, 'transition': .6, 'payoff': .75}}},
    {'id': 'explainer', 'number': 2, 'name': 'Explainer', 'preview': 'styles/explainer.mp4',
     'description': 'Clean and friendly: footage in rounded cards, titles that pop, simple diagrams, light music.',
     'writing': {'tone': 'clear and friendly; one idea per sentence; plain words',
                 'hook': 'open with the question the video answers'},
     'research': {'prefer': ['clear single subjects', 'diagrams', 'well-lit photos'],
                  'queries_hint': 'diagram, close-up, labelled'},
     'render': {'film': 'card', 'still': 'card', 'impact': False, 'title': 'pop', 'background': 'flat',
                'caption': {'font': 'display', 'highlight': [64, 196, 255], 'plate': True},
                'grain': 0.0, 'vignette': 0.0, 'push': 0.04},
     'sound': {'bed': 'light', 'cut': 'pop', 'impact': None, 'text': 'pop', 'tension': None},
     'affinity': {'beat': {'hook': .4, 'stakes': .4, 'context': .7, 'complication': .5, 'mechanism': .85,
                           'turn': .4, 'outcome': .5, 'takeaway': .7},
                  'shot': {'establish': .4, 'evidence': .5, 'explain': .9, 'detail': .6, 'comparison': .8,
                           'consequence': .4, 'transition': .5, 'payoff': .5}}},
    {'id': 'investigative', 'number': 3, 'name': 'Investigative', 'preview': 'styles/investigative.mp4',
     'description': 'A case being opened: evidence prints on a desk, exhibit labels, red circles, typewriter text, '
                    'archive feeds on a monitor, a ticking pad and heartbeat tension.',
     'writing': {'tone': 'curious and precise; pose the open question, then lay out the evidence step by step',
                 'hook': 'open the case: what happened, and what did not add up'},
     'research': {'prefer': ['documents', 'evidence photos', 'instruments, clocks and control rooms'],
                  'queries_hint': 'document, report, control room, clock, close-up evidence'},
     'render': {'film': 'monitor', 'still': 'evidence', 'impact': False, 'title': 'typewriter', 'background': 'desk',
                'caption': {'font': 'mono', 'highlight': [214, 40, 40], 'plate': True},
                'grain': 0.05, 'vignette': 0.5, 'push': 0.03},
     'sound': {'bed': 'pad_ticks', 'cut': 'whoosh_soft', 'impact': 'boom_soft', 'text': 'typing', 'tension': 'heartbeat'},
     'affinity': {'beat': {'hook': .55, 'stakes': .5, 'context': .7, 'complication': .75, 'mechanism': .7,
                           'turn': .45, 'outcome': .4, 'takeaway': .6},
                  'shot': {'establish': .35, 'evidence': .85, 'explain': .6, 'detail': .8, 'comparison': .7,
                           'consequence': .4, 'transition': .4, 'payoff': .45}}},
]

DEFAULT_PREFS = {'voice': 'chatterbox_sentences', 'styles': {'cinematic': 1.0}}
# Phase 9.2 P1: the channel-aware writing profiles a channel may choose (defined in sections/writing/creative_profiles.py;
# setup may not import writing, so the ids are listed here and a test keeps the two lists equal)
WRITING_PROFILES = ('lore_second_person', 'lore_history', 'human_story', 'invention_story', 'mechanism_teardown',
                    'developer_own_edit_v1')

# Phase 8.10b: the model files each local voice engine loads (relative to work/comic_pipeline/models) and the
# install_assets.py item that downloads them. Chatterbox loads from its own model cache (requirements + installer).
MODEL_FILES: dict[str, tuple[tuple[str, ...], ...]] = {
    'kokoro': (('kokoro', 'kokoro-v1.0.onnx'), ('kokoro', 'voices-v1.0.bin')),
    'piper': (('piper', 'en_GB-cori-high.onnx'), ('piper', 'en_GB-cori-high.onnx.json'))}
INSTALL_ITEM = {'kokoro': 'voice_kokoro', 'piper': 'voice_piper'}
LANG_NAMES = {'en': 'English', 'de': 'German'}


def models_dir() -> Path:
    return Path(__file__).resolve().parents[3] / 'comic_pipeline' / 'models'


def voice_problems(preset_id: str, languages: list[str] | None = None, data_root: Path | None = None,
                   models: Path | None = None) -> dict[str, list[str]]:
    """Plain reasons a voice cannot be chosen ('errors': save refused) or is incomplete ('warnings')."""
    v = voice(preset_id)
    errors, warnings = [], []
    for lang in languages or []:
        if lang not in v['languages']:
            errors.append(f"{v['name']} speaks only {', '.join(LANG_NAMES.get(x, x) for x in v['languages'])}; "
                          f"this channel also makes {LANG_NAMES.get(lang, lang)} videos - choose a voice that speaks it")
    root = models or models_dir()
    missing = [Path(*parts).name for parts in MODEL_FILES.get(v['engine'], ()) if not root.joinpath(*parts).is_file()]
    if missing:
        errors.append(f"{v['name']}: the voice model is not installed on this computer (missing {missing[0]}) - run "
                      f"\"python install_assets.py --only {INSTALL_ITEM[v['engine']]}\"")
    if data_root is not None and not (preview_root(data_root) / v['preview']).is_file():
        warnings.append(f"{v['name']}: the listening sample is missing ({v['preview']})")
    return {'errors': errors, 'warnings': warnings}


def style_problems(preset_id: str, data_root: Path | None = None) -> dict[str, list[str]]:
    st = style(preset_id)
    warnings = []
    if data_root is not None and not (preview_root(data_root) / st['preview']).is_file():
        warnings.append(f"{st['name']}: the preview video is missing ({st['preview']})")
    return {'errors': [], 'warnings': warnings}


def preview_root(data_root: Path) -> Path:
    """Where the preview files live (outputs/presets/{voices,styles}); data, never in git."""
    return Path(data_root) / 'presets'


def voice(preset_id: str) -> dict[str, Any]:
    found = next((v for v in VOICES if v['id'] == preset_id), None)
    if not found:
        raise ValueError(f'unknown voice preset {preset_id!r}')
    return deepcopy(found)


def style(preset_id: str) -> dict[str, Any]:
    found = next((s for s in STYLES if s['id'] == preset_id), None)
    if not found:
        raise ValueError(f'unknown style preset {preset_id!r}')
    return deepcopy(found)


def catalog(data_root: Path | None = None, languages: list[str] | None = None,
            models: Path | None = None) -> dict[str, Any]:
    """What the dashboard shows: every preset (retired ones included, marked), with its preview path and - when the
    data root / channel languages are given - whether it can be chosen here and why not."""
    voices = [{**deepcopy(v), 'problems': voice_problems(v['id'], languages, data_root, models)} for v in VOICES]
    for v in voices:
        v['available'] = not v['problems']['errors']
    styles = [{**{k: v for k, v in s.items() if k != 'affinity'}, 'problems': style_problems(s['id'], data_root)}
              for s in STYLES]
    return {'registry_version': REGISTRY_VERSION, 'voices': voices, 'styles': styles, 'languages': languages or []}


def normalise(prefs: dict[str, Any]) -> dict[str, Any]:
    """Validate a channel choice; weights are made to sum to 1. Raises ValueError with a plain message."""
    if not isinstance(prefs, dict):
        raise ValueError('preferences must be an object')
    v = prefs.get('voice')
    voice(str(v))                                       # unknown voice -> ValueError
    raw = prefs.get('styles')
    if not isinstance(raw, dict) or not raw:
        raise ValueError('choose at least one video style')
    weights: dict[str, float] = {}
    for sid, w in raw.items():
        style(str(sid))
        if isinstance(w, bool) or not isinstance(w, (int, float)) or not 0 <= float(w) <= 1:
            raise ValueError(f'style weight for {sid} must be between 0 and 1')
        if float(w) > 0:
            weights[str(sid)] = float(w)
    total = sum(weights.values())
    if total <= 0:
        raise ValueError('at least one style needs a weight above 0')
    out: dict[str, Any] = {'voice': str(v), 'styles': {k: round(w / total, 4) for k, w in sorted(weights.items())}}
    wp = prefs.get('writing_profile')            # P1 (Phase 9.2): optional, explicit; absent = documentary writer
    if wp not in (None, ''):
        if wp not in WRITING_PROFILES:
            raise ValueError(f'unknown writing profile {wp!r} (known: {", ".join(WRITING_PROFILES)})')
        out['writing_profile'] = str(wp)
    return out


def choose(channel_dir: Path, prefs: dict[str, Any], note: str = '', languages: list[str] | None = None,
           check_install: bool = False, models: Path | None = None) -> dict[str, Any]:
    """Save a channel's creative choice. Every save is a new version; earlier versions are kept in 'history'.
    A voice that does not speak one of the channel's languages, or (check_install) whose model is not installed,
    is refused with a plain message."""
    clean = normalise(prefs)
    probs = voice_problems(clean['voice'], languages, None, models)['errors']
    if not check_install:
        probs = [p for p in probs if 'not installed' not in p]
    if probs:
        raise ValueError(probs[0])
    f = Path(channel_dir) / PREFS_FILE
    old = json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {}
    history = list(old.get('history') or [])
    if old.get('current'):
        history.append(old['current'])
    current = {**clean, 'version': int((old.get('current') or {}).get('version', 0)) + 1,
               'registry_version': REGISTRY_VERSION, 'saved_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'note': note[:200]}
    data = {'schema_version': PREFS_SCHEMA, 'current': current, 'history': history[-50:]}
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
    tmp.replace(f)
    return current


def current(channel_dir: Path | None) -> dict[str, Any]:
    """The channel's saved choice, or the factory default (the old behaviour) when none is saved."""
    if channel_dir is not None:
        f = Path(channel_dir) / PREFS_FILE
        if f.is_file():
            data = json.loads(f.read_text(encoding='utf-8'))
            if isinstance(data, dict) and isinstance(data.get('current'), dict):
                return dict(data['current'])
    return {**DEFAULT_PREFS, 'version': 0, 'registry_version': REGISTRY_VERSION}


def pick_style(weights: dict[str, float], beat_purpose: str | None, shot_purpose: str | None) -> str:
    """The style a single shot uses: highest weight x affinity for this moment of the story (ties: higher weight)."""
    best, best_score = '', -1.0
    for sid, w in sorted(weights.items(), key=lambda kv: -kv[1]):
        aff = style(sid)['affinity']
        a_beat = aff['beat'].get(str(beat_purpose), .5)
        a_shot = aff['shot'].get(str(shot_purpose), .5)
        score = w * (a_beat + a_shot) / 2
        if score > best_score + 1e-9:
            best, best_score = sid, score
    return best


def resolve(prefs: dict[str, Any]) -> dict[str, Any]:
    """Concrete production settings for one video (stored in its creative_profile.json)."""
    clean = normalise(prefs)
    weights = clean['styles']
    lead = max(weights, key=lambda k: weights[k])
    styles = {sid: style(sid) for sid in weights}
    blend_num = {k: round(sum(weights[s] * float(styles[s]['render'][k]) for s in weights), 4)
                 for k in ('grain', 'vignette', 'push')}
    return {'registry_version': REGISTRY_VERSION, 'prefs_version': int(prefs.get('version', 0) or 0),
            'voice': voice(clean['voice']), 'weights': weights, 'lead_style': lead,
            'styles': {sid: {k: s[k] for k in ('name', 'writing', 'research', 'render', 'sound', 'affinity')}
                       for sid, s in styles.items()},
            'blend': {**blend_num,
                      # one caption look for the whole video (a style switch mid-sentence reads as a mistake)
                      'caption': styles[lead]['render']['caption'],
                      'bed': [styles[s]['sound']['bed'] for s in sorted(weights, key=lambda k: -weights[k])]},
            'writing_profile': clean.get('writing_profile'),
            'writing_brief': ' + '.join(f"{round(weights[s] * 100)}% {styles[s]['name']}: {styles[s]['writing']['tone']}"
                                        for s in sorted(weights, key=lambda k: -weights[k])),
            'research_prefer': [p for s in sorted(weights, key=lambda k: -weights[k]) for p in styles[s]['research']['prefer']]}
