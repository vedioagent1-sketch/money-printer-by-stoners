"""Per-platform production and posting (owner, 22 Nov).

Every platform has two separate switches, and every platform other than the main one says how its copy differs:

  make   - produce this platform's version at all (off: nothing is rendered for it, no AI or CPU time spent).
           YouTube makes the MAIN video the others copy: with YouTube off, long videos stop and Shorts are made only
           as the base for the other platforms' copies (never posted on YouTube).
  post   - publish it (off: it is still made and waits in its folder, e.g. to check it first or download it)
  approve - 'each' (default): a video that passes every check also waits until the owner approves that exact
           release (dashboard Approve button or python -m studio release <video> --approve). 'auto': it is posted at
           its time once every check passes; switching to 'auto' needs the owner's explicit confirmation. A choice
           saved in platforms.json is kept; only a platform without one gets the default.
  copy   - how the copy differs from the main (YouTube) Short:
             same      the very same video file; only the caption is the platform's own
             visuals   same words and voice, but different pictures (the main Short's pictures are never reused)
             language  script and voice translated into `lang`; the main Short's checked pictures are reused

Stored in <data root>/platforms.json, written by the dashboard. A missing file means the factory's behaviour from
before this setting existed: YouTube made + posted, TikTok made + posted as a German copy. The older switches
(studio.json "switches", the TikTok_ON pause file) still apply on top: a platform runs only if both allow it.

Copies are Shorts only. A platform gets at most ONE copy of each Short, whatever the setting is changed to later:
an existing copy keeps its folder and mode, so changing the mode can never post the same Short twice.
"""
import json
import os
import re
import tempfile
import threading
from pathlib import Path

_SAVE_LOCK = threading.Lock()

MAIN = 'youtube'
MODES = ('same', 'visuals', 'language')
LANGS = {'de': 'German'}                 # translation is built for German only (tiktok_de.py); more need a translator
APPROVE = ('auto', 'each')
DEFAULTS = {
    'youtube': {'make': True, 'post': True, 'approve': 'each',
                'shorts_per_day': 5, 'short_times': ['09:00', '12:00', '15:00', '18:00', '21:00'],
                'long_per_day': 1, 'long_times': ['19:00'],
                'comic_images': 0, 'comic_clips': 0, 'comic_picture_concurrency': 4},          # comic_story_v1 budget per long video (owner's plan)
    'tiktok': {'make': True, 'post': True, 'approve': 'each', 'copy': 'language', 'lang': 'de',
               'per_day': 3, 'times': ['12:00', '18:00', '21:00']},          # TikTok times are the phone's (German) time
}
# how many may be POSTED per day (owner, 22 Nov: safe caps). YouTube treats many uploads a day as mass-produced content.
POST_CAPS = {'youtube': {'shorts_per_day': 5, 'long_per_day': 1}, 'tiktok': {'per_day': 5}}
TIMES_OF = {'shorts_per_day': 'short_times', 'long_per_day': 'long_times', 'per_day': 'times'}
BUDGET_CAPS = {'comic_images': 200, 'comic_clips': 20}   # 200: a new drawing every ~3 s (reference pace, 3 Dec 2026)    # pictures (ChatGPT) and animation clips (Codex) per comic video


def _budget(name, p, strict):
    if name == 'youtube':
        tabs = p['comic_picture_concurrency']
        if type(tabs) is not int or not 1 <= tabs <= 5:
            if strict:
                raise ValueError('YouTube: simultaneous ChatGPT pictures must be 1-5')
            p['comic_picture_concurrency'] = DEFAULTS[name]['comic_picture_concurrency']
    for key, cap in BUDGET_CAPS.items():
        if key not in p:
            continue
        n = p[key]
        ok = isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= cap
        if strict and not ok:
            raise ValueError(f'{LABELS[name]}: {key.replace("_", " ")} must be 0-{cap}')
        p[key] = n if ok else DEFAULTS[name][key]
    return p


def _posting(name, p, strict):
    """Clamp (load) or check (save) the posting counts; times always match their count (slots.times_for)."""
    from . import slots
    for key, cap in POST_CAPS.get(name, {}).items():
        n = p[key]
        if strict and (not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= cap):
            raise ValueError(f'{LABELS[name]}: {key.replace("_", " ")} must be 0-{cap}')
        p[key] = max(0, min(cap, int(n))) if isinstance(n, (int, float)) and not isinstance(n, bool) else DEFAULTS[name][key]
        times = p[TIMES_OF[key]]
        try:
            for t in times or []:
                slots.parse_time(t)
        except (ValueError, TypeError, AttributeError):
            if strict:
                raise ValueError(f'{LABELS[name]}: posting times must look like 18:00') from None
            times = []
        p[TIMES_OF[key]] = slots.times_for(p[key], times if isinstance(times, list) else [])
    return p
LABELS = {'youtube': 'YouTube', 'tiktok': 'TikTok'}
# platforms that can receive copies: the pipeline for each copy mode (pipeline.json); language keeps the existing name
PIPELINES = {'tiktok': {'same': 'tiktok_same', 'visuals': 'tiktok_visuals', 'language': 'tiktok_pro'}}
# the old studio.json switch names -> (platform, field)
SWITCHES = {'publish': ('youtube', 'post'), 'tiktok': ('tiktok', 'make'), 'tiktok_post': ('tiktok', 'post')}
SUFFIX = {'same': 'TT', 'visuals': 'TV'}        # language copies are named by their language (_DE, as before)


def path(cfg):
    return Path(cfg.root) / 'platforms.json'


def load(cfg):
    """The settings with every field filled in (defaults for anything missing or invalid)."""
    broken = False
    try:
        raw = json.loads(path(cfg).read_text(encoding='utf-8-sig'))
        if not isinstance(raw, dict):
            raw, broken = {}, True
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError):
        raw, broken = {}, True
    out = {}
    for name, base in DEFAULTS.items():
        got_raw = raw.get(name, {})
        got = got_raw if isinstance(got_raw, dict) else {}
        p = {**base, **{k: v for k, v in got.items() if k in base}}
        # A malformed setting must not silently turn publishing on; in particular bool('false') is True.
        p['make'] = p['make'] is True
        p['post'] = not broken and isinstance(got_raw, dict) and p['post'] is True
        p['approve'] = p['approve'] if p['approve'] in APPROVE else base['approve']
        if 'copy' in base:
            p['copy'] = p['copy'] if p['copy'] in MODES else base['copy']
            p['lang'] = p['lang'] if p['lang'] in LANGS else base['lang']
        out[name] = _budget(name, _posting(name, p, strict=False), strict=False)
    return out


def validate(data):
    """The owner's new settings -> clean settings, or ValueError with a plain reason."""
    if not isinstance(data, dict):
        raise ValueError('settings must be an object')
    out = {}
    for name, base in DEFAULTS.items():
        p = data.get(name, {})
        if not isinstance(p, dict):
            raise ValueError(f'{LABELS[name]}: settings must be an object')
        unknown = set(p) - set(base)
        if unknown:
            raise ValueError(f'{LABELS[name]}: unknown setting {sorted(unknown)[0]}')
        q = {**base, **p}
        if not all(isinstance(q[k], bool) for k in ('make', 'post')):
            raise ValueError(f'{LABELS[name]}: make and post must be on or off')
        if q['approve'] not in APPROVE:
            raise ValueError(f'{LABELS[name]}: approve must be auto or each')
        if 'copy' in base:
            if q['copy'] not in MODES:
                raise ValueError(f'{LABELS[name]}: copy must be one of {", ".join(MODES)}')
            if q['lang'] not in LANGS:
                raise ValueError(f'{LABELS[name]}: language {q["lang"]} is not available yet (have: {", ".join(LANGS)})')
        out[name] = _budget(name, _posting(name, q, strict=True), strict=True)
    unknown = set(data) - set(DEFAULTS)
    if unknown:
        raise ValueError(f'unknown platform {sorted(unknown)[0]}')
    return out


class NeedsConfirmation(ValueError):
    """Turning on automatic posting needs the owner's explicit confirmation."""


def save(cfg, data, confirm_auto=False):
    clean = validate(data)
    before = load(cfg)
    newly_auto = [LABELS[n] for n, p in clean.items() if p['approve'] == 'auto' and before[n]['approve'] != 'auto']
    if newly_auto and confirm_auto is not True:
        raise NeedsConfirmation(f'confirm automatic posting for {", ".join(newly_auto)}: videos that pass every check '
                                'are then posted without asking you')
    f = path(cfg)
    f.parent.mkdir(parents=True, exist_ok=True)
    with _SAVE_LOCK:                     # two saves at once (double click, two tabs) must not collide
        fd, tmp = tempfile.mkstemp(dir=f.parent, prefix='.platforms-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                out.write(json.dumps(clean, indent=1))
            os.replace(tmp, f)           # never a half-written file for the running factory to read
        finally:
            Path(tmp).unlink(missing_ok=True)
    return clean


def allows(cfg, switch):
    """False if the platform setting turns this old-style switch off (anything else: no opinion = True).
    Posting needs making too: a platform that is not made has nothing to post."""
    if switch not in SWITCHES:
        return True
    name, field = SWITCHES[switch]
    p = load(cfg)[name]
    return p[field] and p['make']


def needs_main(cfg, short):
    """Is the main (YouTube) video made? Always when YouTube is on; when it is off, a Short is still made as the base
    of the other platforms' copies (and not posted on YouTube), a long video is not made at all."""
    return load(cfg)[MAIN]['make'] or (short and bool(copies(cfg)))


def copies(cfg):
    """[(platform, settings)] of the platforms whose copies are made."""
    return [(n, p) for n, p in load(cfg).items() if n in PIPELINES and p['make']]


def copy_folder(root, stem, p):
    """The copy's folder for Short `stem`. An existing copy (any mode) is kept: one copy per Short and platform."""
    root = Path(root)
    have = sorted(f.parent for f in root.glob(f'{stem}_*/state.json') if re.fullmatch(rf'{re.escape(stem)}_[A-Z]{{2}}', f.parent.name))
    if have:
        return have[0]
    return root / f'{stem}_{SUFFIX.get(p["copy"]) or p["lang"].upper()}'


def pipeline(name, p):
    return PIPELINES[name][p['copy']]


def summary(cfg):
    """One line for STATUS.md, e.g. 'YouTube make+post; TikTok make+post (language de)'."""
    parts = []
    for n, p in load(cfg).items():
        on = '+'.join(k for k in ('make', 'post') if p[k]) or 'off'
        extra = f" ({p['copy']}{' ' + p['lang'] if p['copy'] == 'language' else ''})" if 'copy' in p and p['make'] else ''
        if p['post'] and p['make']:
            extra += (f", posts {p['shorts_per_day']} Shorts + {p['long_per_day']} long/day" if 'shorts_per_day' in p
                      else f", posts {p['per_day']}/day")
        parts.append(f'{LABELS[n]} {on}{extra}')
    return '; '.join(parts)


# ---------------- captions for same-language copies ----------------
JUNK_TAGS = {'fyp', 'foryou', 'foryoupage', 'viral', 'shorts', 'short', 'youtubeshorts', 'trending'}


def _ascii(t):
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss'), ('Ä', 'ae'), ('Ö', 'oe'), ('Ü', 'ue')):
        t = t.replace(a, b)
    return t


def caption(job):
    """Caption + up to 5 hashtags for a same-language copy, from the main Short's title and tags. The phone types the
    caption, so hashtags are plain ASCII words. Raises if no hashtag can be made (a bare title is never posted)."""
    title = re.sub(r'#\w+', '', job.get('title') or '').strip(' -|')
    tags = []
    for t in list(job.get('tags') or []) + re.findall(r'[A-Za-z]{6,}', title):
        t = re.sub(r'\W', '', _ascii(str(t).lstrip('#')).lower())
        if t and t not in JUNK_TAGS and t not in tags:
            tags.append(t)
    if not title or not tags:
        raise ValueError('no title or hashtags for the caption')
    return f"{title} {' '.join('#' + t for t in tags[:5])}"
