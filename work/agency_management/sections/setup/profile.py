"""Versioned creative production profiles (Phase 8.0).

``documentary_v2`` is an **opt-in** profile: a job uses it only when its own JSON says ``"profile": "documentary_v2"``
(a special order or a pilot). It is never inferred from a subject or title, and jobs without it keep their legacy
pipeline, look, motion (the 22 Nov calm-motion rule) and gates unchanged. Every v2 video gets an immutable snapshot
``creative_profile.json`` when the engine creates it; later edits of this file's defaults do not change running jobs
(their pipeline is locked in ``state.json`` as well). The owner decides separately whether a channel default changes.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
from typing import Any

FILE = 'creative_profile.json'
SCHEMA_VERSION = 1
DOCUMENTARY_V2 = 'documentary_v2'
COMIC_STORY_V1 = 'comic_story_v1'

PROFILES: dict[str, dict[str, Any]] = {
    DOCUMENTARY_V2: {
        'profile_revision': 2,                            # 2: graphic budget (creative review of Pilot A, 26 Nov)
        'description': 'Factual documentary Short: verified story, licensed authentic evidence, directed shots, '
                       'material-aware grade, readable captions, verified narration, independent creative review.',
        'topic_kinds': ['factual'],                       # history, science, documentary (provenance.classify)
        'aspect': '9:16', 'width': 1080, 'height': 1920, 'fps': 30,
        'target_seconds': [40, 60],                       # a proposal: the measured voice decides, never padding
        'words_per_minute': {'en': [125, 165], 'de': [125, 165]},
        'narrative': 'idea beats: hook, stakes/context, complication, mechanism, turn, outcome, takeaway (flexible)',
        'motion': 'motivated',                            # evidence hold / reveal / establish / action / payoff
        'first_change_seconds': 2.5,
        'shot_seconds': [1.5, 4.0], 'static_hold_flag_seconds': 5.0,
        'text_card_share_max': 0.15,
        'graphic_share_max': 0.30,                        # original graphics: explain, never replace the evidence
        'grade': 'documentary_neutral',                   # no tint, grain or vignette by default
        'captions': {'glyph_height_share': [0.035, 0.045], 'min_share': 0.03, 'max_lines': 2, 'words': [2, 5],
                     'cps_target': [12, 18], 'cps_flag': 22, 'safe_x': [0.08, 0.82], 'safe_y': [0.12, 0.76]},
        'audio': {'lufs': -14.0, 'true_peak_max': -2.0},
        'source_policy': 'factual',                       # archive-first, licence fail-closed (provenance.py)
        'writing_rubric': {'revision': 1, 'pass': 85, 'weights': {'hook_stakes': 20, 'structure': 20, 'clarity': 20,
                                                                   'specificity': 15, 'spoken': 15, 'payoff': 10}},
        'creative_rubric': {'revision': 1, 'pass': 85, 'min_rating': 3,
                            'weights': {'story': 20, 'visual_storytelling': 25, 'factual_integrity': 15, 'voice': 15,
                                        'editing': 15, 'captions': 5, 'audio': 5}},
        'repair_rounds': 2,
        'capabilities': ['voice.tts', 'captions.aligned', 'pictures.match', 'render.h264'],
        'capabilities_de': ['voice.multilingual'],
        'pipelines': {'youtube': 'youtube_doc_v2', 'tiktok': 'tiktok_doc_v2'},
    },
}

# The comic story style (accepted episodes, Dec 2026): one subject's whole story as a long 16:9 video
# in chapters, every chapter also a vertical Short. Painted original illustration (the owner's ChatGPT), animation
# clips (Codex) or local effects, Kokoro narration at 1.15x. Stages: studio/stages_comic.py; tools: work/comic/lib.
PROFILES[COMIC_STORY_V1] = {
    'profile_revision': 1,
    'description': 'Illustrated story: a subject\'s whole story in chapters as a long video, each chapter also a Short; '
                   'painted original illustration, animation, narrated, red-box captions on Shorts.',
    'topic_kinds': ['illustrated', 'fiction', 'factual'],
    'aspect': '16:9', 'width': 1920, 'height': 1080, 'fps': 30,
    'short': {'aspect': '9:16', 'width': 1080, 'height': 1920},
    'target_seconds': [420, 720],                        # long video; each chapter (Short) 40-75 s
    'chapter_seconds': [40, 75], 'chapters': [8, 12],
    'words_per_minute': {'en': [150, 190]},              # Kokoro at 1.15x
    'pictures_per_video': 40, 'clips_per_video': 15,      # the owner's budget decides (comic_budget.json)
    'shot_seconds': [2.0, 3.6],
    'captions': {'long': 'subtitle file only', 'short': 'word by word, red box on the spoken word'},
    'audio': {'lufs': -14.0, 'true_peak_max': -1.5},
    'source_policy': 'illustrated',                      # pictures are original AI illustration (own work)
    'creative_rubric': {'revision': 1, 'pass': 80, 'min_rating': 3,
                        'weights': {'story': 25, 'visual_storytelling': 25, 'factual_integrity': 15, 'voice': 10,
                                    'editing': 15, 'captions': 5, 'audio': 5}},
    'repair_rounds': 1,
    'capabilities': ['voice.tts', 'captions.aligned', 'render.h264'],
    'pipelines': {'youtube': 'youtube_comic', 'youtube_short': 'youtube_comic_short'},
}


def requested(job: dict[str, Any] | None) -> str | None:
    """The profile a job explicitly asks for, or None (legacy). Unknown names are refused, never guessed."""
    name = (job or {}).get('profile')
    if name in (None, '', 'legacy'):
        return None
    if name not in PROFILES:
        raise ValueError(f'unknown creative profile {name!r} (known: {", ".join(PROFILES)})')
    return str(name)


def pipeline_for(job: dict[str, Any] | None, kind: str) -> str | None:
    """The locked pipeline for a v2 job and engine unit kind ('youtube' / 'tiktok'), else None (legacy choice).
    A profile may name a separate line per format ('youtube_short'); a kind the profile has no line for is None."""
    name = requested(job)
    if not name:
        return None
    lines = PROFILES[name]['pipelines']
    fmt = (job or {}).get('format')
    line = lines.get(f'{kind}_{fmt}') or lines.get(kind)
    return str(line) if line else None


def canonical(data: Any) -> str:
    """Canonical JSON: sorted keys, UTF-8, no NaN/Infinity - the basis of every v2 content hash."""
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def content_hash(data: Any) -> str:
    return hashlib.sha256(canonical(data).encode('utf-8')).hexdigest()


def creative_for(job: dict[str, Any], prefs: dict[str, Any] | None) -> dict[str, Any] | None:
    """The voice + style settings a new video is made with (Phase 8.10): the job's own pinned choice
    ('creative_prefs', e.g. a qualification sample) wins, else the channel's saved choice. None = the original
    behaviour (no saved choice anywhere), so videos made before presets render exactly as before."""
    from . import presets
    chosen = job.get('creative_prefs') if isinstance(job.get('creative_prefs'), dict) else prefs
    if not chosen or not int(chosen.get('version', 1) or 0) and 'creative_prefs' not in job:
        return None
    return presets.resolve(chosen)


def snapshot(job: dict[str, Any], job_id: str, locale: str, prefs: dict[str, Any] | None = None) -> dict[str, Any]:
    """The immutable per-video profile record (schema_version, profile and revision, topic policy, presets)."""
    from sections.pictures import provenance
    name = requested(job)
    if not name:
        raise ValueError('job has no creative profile')
    pol = provenance.policy(job)                   # honest classification; v2 stages hold a non-factual topic
    payload = {**PROFILES[name], 'recipe_id': pol.recipe_id, 'topic_kind': pol.kind, 'source_policy_detail': pol.to_dict(),
               'format': job.get('format') or 'short'}
    creative = creative_for(job, prefs)
    if creative:
        payload['creative'] = creative
    sample = job.get('sample_seconds')
    if sample is not None:            # Phase 8.10 qualification sample: short, owner review only, never published
        if (not isinstance(sample, list) or len(sample) != 2 or not all(isinstance(x, int) and not isinstance(x, bool)
                                                                         for x in sample) or not 10 <= sample[0] <= sample[1] <= 30):
            raise ValueError('sample_seconds must be [min, max] whole seconds between 10 and 30')
        payload.update(target_seconds=sample, qualification_sample=True)
    return {'schema_version': SCHEMA_VERSION, 'profile_id': name, 'profile_revision': PROFILES[name]['profile_revision'],
            'job_id': job_id, 'locale': locale, 'created_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
            'payload_hash': content_hash(payload), 'payload': payload}


def write_snapshot(folder: Path, job: dict[str, Any], locale: str, prefs: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Write creative_profile.json once (never overwritten: the snapshot is immutable for the job)."""
    folder = Path(folder)
    if not requested(job):
        return None
    f = folder / FILE
    if f.is_file():
        data = json.loads(f.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    snap = snapshot(job, folder.name, locale, prefs)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps(snap, indent=1, ensure_ascii=False), encoding='utf-8')
    tmp.replace(f)
    return snap


def load(folder: Path) -> dict[str, Any] | None:
    """The video's profile snapshot, or None for a legacy video. A damaged snapshot raises (fail closed)."""
    f = Path(folder) / FILE
    if not f.is_file():
        return None
    data = json.loads(f.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema_version') != SCHEMA_VERSION or data.get('profile_id') not in PROFILES:
        raise ValueError(f'{FILE} is not a valid profile snapshot')
    if content_hash(data.get('payload')) != data.get('payload_hash'):
        raise ValueError(f'{FILE} was changed after the video was created')
    return data


def doe_fixture_snapshot(job: dict[str, Any], script: str) -> dict[str, Any]:
    """Private fixture contract. Deliberately absent from PROFILES and pipeline_for."""
    if (job.get('profile'), job.get('writer'), job.get('recipe'), job.get('scope')) != (
        'comic_consequences_v1', 'developer_own_edit_v1', 'original_illustration', 'private_fixture'
    ) or not script.strip():
        raise ValueError('DOE requires the isolated profile, writer, recipe, scope and narration')
    base = PROFILES[DOCUMENTARY_V2]
    import copy
    payload = copy.deepcopy({key: base[key] for key in ('aspect', 'width', 'height', 'fps', 'captions', 'audio')})
    payload.update({key: job[key] for key in ('profile', 'writer', 'recipe', 'scope')})
    payload.update(version=1, script_bytes_hash=hashlib.sha256(script.encode('utf-8')).hexdigest(),
                   topic_kind='fiction', beat_modes=['canon', 'analysis', 'hypothetical', 'real_world'],
                   creative_gate={'pass': 85, 'criteria': ['canon clarity', 'hypothetical clarity',
                                  'decision and consequence', 'visual payoff']})
    return {'payload': payload, 'payload_hash': content_hash(payload)}
