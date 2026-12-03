"""The onboarding use-cases, in the order the owner meets them. The dashboard API and the CLI both call these and
nothing else, so the behaviour is identical (and tested) whichever front end is used."""
from __future__ import annotations

from typing import Callable

from . import channel as channel_mod, device as device_mod
from .models import Answers, ChannelProfile, DeviceProfile, Recommendation, from_dict, to_dict
from .recommend import recommend
from .store import Store, slug

ANSWER_FIELDS = {'owner_footage': bool, 'priority': str, 'online_tools': bool, 'hours_per_day': float,
                 'existing_channel': bool, 'language': str, 'footage_dir': 'path'}
PRIORITIES = {'quality', 'frequency'}


def scan_device(store: Store, **kw) -> DeviceProfile:
    profile = device_mod.scan(**kw)
    store.save_device(profile)
    return profile


def device(store: Store, rescan: bool = False) -> DeviceProfile:
    return (None if rescan else store.device()) or scan_device(store)


def plan_channel(store: Store, text: str, ask: Callable[[str], dict] | None = None) -> tuple[str, ChannelProfile]:
    profile = channel_mod.propose(text, ask)
    return store.save_channel(profile), profile


def edit_channel(store: Store, key: str, changes: dict) -> ChannelProfile:
    """Apply the owner's edits to a plan. Only known fields are accepted; the result is re-validated."""
    current = store.channel(key)
    if current is None:
        raise KeyError(key)
    merged = {**to_dict(current), **{k: v for k, v in changes.items() if k in to_dict(current) and k not in ('schema', 'niche', 'created_at')}}
    edited = from_dict(ChannelProfile, merged)
    from .recipes import RECIPES
    if any(s.recipe_id and s.recipe_id not in RECIPES for s in edited.series):
        raise channel_mod.PlanError("Unknown production recipe")
    edited.visual_sources = [s for s in edited.visual_sources if s in channel_mod.VISUAL_SOURCES]
    if not edited.promise or not edited.series or not edited.visual_sources:
        raise channel_mod.PlanError('a plan needs a promise, a series and a visual source')
    import channel_rules
    edited.shorts_per_day = max(0, min(channel_rules.MAX_SHORTS, int(edited.shorts_per_day)))
    edited.long_per_week = max(0, min(channel_rules.MAX_LONG_PER_WEEK, int(edited.long_per_week)))
    store.save_channel(edited)
    return edited


def set_answers(store: Store, key: str, raw: dict) -> Answers:
    """Store the owner's answers. Unknown keys are dropped; ``None`` means "recommend it for me"."""
    clean = {}
    for name, kind in ANSWER_FIELDS.items():
        value = raw.get(name)
        if value is None or value == '':
            continue
        if kind is bool:
            clean[name] = value if isinstance(value, bool) else str(value).lower() in ('1', 'true', 'yes')
        elif kind is float:
            clean[name] = max(0.5, min(24.0, float(value)))
        elif kind == 'path':
            from pathlib import Path
            folder = Path(str(value)).expanduser()
            if not folder.is_dir():
                raise channel_mod.PlanError(f'footage folder not found: {folder}')
            clean[name] = str(folder.resolve())
        else:
            clean[name] = str(value)[:20]
    if clean.get('priority') not in (None, *PRIORITIES):
        clean.pop('priority')
    answers = from_dict(Answers, clean)
    store.save_answers(key, answers)
    return answers


def recommend_for(store: Store, key: str) -> Recommendation:
    profile = store.channel(key)
    if profile is None:
        raise KeyError(key)
    rec = recommend(profile, device(store), store.answers(key), store.evidence)
    store.save_recommendation(key, rec)
    return rec


def activate(store: Store, key: str | None) -> dict:
    """Make a plan the one the nightly writer follows (channel_rules.py). ``None`` returns to the original brief."""
    if key is not None and store.channel(key) is None:
        raise KeyError(key)
    store.write_json('active.json', {'key': key, 'legacy': True} if key is None else {'key': key})
    return {'active': key}


def active(store: Store) -> str | None:
    return (store.read_json('active.json') or {}).get('key')


def launch_status(store: Store) -> dict:
    """What still stands between this installation and publishing. Nothing posts until every item is true."""
    import config
    key = active(store)
    pilots = store.pilots(key) if key else []
    launched = store.read_json('launch.json') or {}
    try:
        config.require()
        connected, why = True, f'channel ••••{config.CHANNEL[-4:]} connected'
    except config.NotConnected as exc:
        connected, why = False, str(exc)
    first = store.read_json(f'channels/{key}/first_video.json') if key else None
    if first:
        from .setup_flow import watched_first_binding
        binding = watched_first_binding(store, key)
        watched = binding is not None
    else:
        binding = None
        watched = any(p.get('ok') for p in pilots)
    checks = {'channel_connected': connected, 'plan_chosen': bool(key), 'pilot_watched': watched,
              'launched': launched.get('approved') is True and launched.get('key') == key
                          and (not first or (binding is not None and launched.get('comic_binding') == binding))}
    return {'checks': checks, 'channel': why, 'plan': key, 'launched_at': launched.get('at'),
            'publishing': all(checks.values()), 'comic_binding': binding}


def launch(store: Store, approve: bool) -> dict:
    """The owner's explicit go (or stop) for publishing. Refused until the channel, plan and a pilot exist."""
    import datetime as _dt
    state = launch_status(store)
    if approve:
        missing = [k for k, v in state['checks'].items() if not v and k != 'launched']
        if missing:
            raise channel_mod.PlanError('Before launch: ' + ', '.join(m.replace('_', ' ') for m in missing))
        store.write_json('launch.json', {'approved': True, 'key': state['plan'], 'at': _dt.datetime.now().isoformat(timespec='seconds'),
                                         **({'comic_binding': state['comic_binding']} if state.get('comic_binding') else {})})
    else:
        store.write_json('launch.json', {'approved': False, 'key': state['plan']})
    return launch_status(store)


def make_pitches(store: Store, key: str, ask: Callable[[str], dict] | None = None, series_name: str = '', **checks) -> list:
    """Pitch three episodes for the recommended format and check each against the real world before any script."""
    from . import pitch as pitch_mod, pilot as pilot_mod
    profile = store.channel(key)
    if profile is None or store.recommendation(key) is None:
        raise KeyError(key)
    rec = recommend_for(store, key)            # fresh: the plan, answers, footage or evidence may have changed since
    clips = len(pilot_mod.owner_clips(store.answers(key)))
    from .recipes import for_series
    series = next((s for s in profile.series if s.name == series_name), None) if series_name else next(iter(profile.series), None)
    if series_name and series is None:
        raise channel_mod.PlanError("Select a series from the current plan")
    recipe_id = for_series(series, profile, rec.start_with) if series else rec.start_with
    pitches = pitch_mod.propose(profile, recipe_id, ask)
    for pitch in pitches:
        pitch.series_name = series.name if series else ""
    checked = pitch_mod.rank([pitch_mod.verify(p, profile.niche, owner_clips=clips, **checks) for p in pitches])
    store.save_pitches(key, checked)
    return checked


def build_pilot(store: Store, key: str, index: int = 0, **kw) -> dict:
    from . import pilot as pilot_mod
    return pilot_mod.build(store, key, index, **kw)


def writer_prefs(store: Store) -> dict:
    from . import writers
    saved = store.read_json('writers.json') or {}
    default = [o.id for o in writers.OPTIONS if o.recommended]          # a new owner starts on the recommended option
    enabled = [w for w in saved.get('enabled', default) if w in writers.BY_ID]
    return {'enabled': enabled, 'api_monthly_limit_usd': float(saved.get('api_monthly_limit_usd') or 0),
            'models': saved.get('models') or {}, 'prices': saved.get('prices') or {},
            'spent_this_month_usd': writers.month_spend(store.root / 'spend.jsonl')}


def set_writer_prefs(store: Store, raw: dict) -> dict:
    """Which writers the factory may use, in order. A pay-per-use option needs a monthly limit above zero."""
    from . import writers
    enabled = [w for w in dict.fromkeys(raw.get('enabled') or []) if w in writers.BY_ID]
    limit = max(0.0, min(500.0, float(raw.get('api_monthly_limit_usd') or 0)))
    paid = [w for w in enabled if writers.BY_ID[w].kind == 'api_key']
    if paid and limit <= 0:
        raise channel_mod.PlanError('Set a monthly spending limit before switching on a pay-per-use key.')
    if not enabled:
        raise channel_mod.PlanError('Switch on at least one AI option - the factory cannot write without one.')
    models = {k: str(v).strip()[:80] for k, v in (raw.get('models') or {}).items() if k in writers.BY_ID and str(v).strip()}
    prices = {}
    for k, v in (raw.get('prices') or {}).items():
        try:
            pair = [max(0.0, float(v[0])), max(0.0, float(v[1]))]
        except (TypeError, ValueError, IndexError):
            continue
        if k in writers.KEY_FIELD and any(pair):
            prices[k] = pair
    for w in paid:
        if not models.get(w) or w not in prices:
            raise channel_mod.PlanError(f'{writers.BY_ID[w].name}: enter the model name and your prices '
                                        '(USD per million input / output tokens, from the provider\'s pricing page).')
    prefs = {'enabled': enabled, 'api_monthly_limit_usd': limit, 'models': models, 'prices': prices}
    store.write_json('writers.json', prefs)
    return writer_prefs(store)


def writing_order(store: Store) -> list[str] | None:
    """The owner's chosen writers in order, or None when Setup was never used (the original installation)."""
    saved = store.read_json('writers.json')
    return writer_prefs(store)['enabled'] if saved else None


__all__ = ['writer_prefs', 'set_writer_prefs','Store', 'slug', 'scan_device', 'device', 'plan_channel', 'edit_channel', 'set_answers', 'recommend_for']
