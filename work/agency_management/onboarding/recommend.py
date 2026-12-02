"""Rank production formats for one channel on one machine, and say why.

The ranking is deterministic and explainable on purpose: every point a format earns is written into its ``reasons``,
so the owner can disagree with a specific reason instead of with an opaque number. Nothing here predicts views - for a
new channel, audience fit is a hypothesis until real viewers respond, and the output says so.
"""
from __future__ import annotations

import dataclasses

from .catalog import FORMATS, Assessment, Evidence, assess
from .models import Answers, ChannelProfile, DeviceProfile, FormatOption, Label, Recommendation

LABEL_POINTS = {Label.WORKS_HERE: 3.0, Label.WORTH_TESTING: 2.0, Label.ONLINE_WITH_LIMITS: 1.0, Label.MISSING: 0.0}
DEFAULT_HOURS = 8.0


def _fit(sources: list[str], serves: tuple[str, ...]) -> tuple[float, str | None]:
    """How well a format turns this channel's material into video. The channel's first source matters most, and a
    format built mainly from that material (its first ``serves`` entry) beats one that only uses it on the side."""
    for rank, source in enumerate(sources):
        if source in serves:
            # main-material bonus outweighs "already produced here" (+1): proof on this machine never beats fit
            return max(0.5, 3.0 - rank) + (1.5 if serves[0] == source else 0.0), source
    return 0.0, None


def _option(a: Assessment, channel: ChannelProfile, answers: Answers) -> FormatOption:
    reasons, limits = [], list(a.format.limits)
    fit, source = _fit(channel.visual_sources, a.format.serves)
    score = fit + LABEL_POINTS[a.label]
    reasons.append(f'Fits the channel’s material ({source.replace("_", " ")})' if source
                   else 'Does not match the material this channel will have')
    reasons.append({Label.WORKS_HERE: 'Already produced on this machine - a sample exists',
                    Label.WORTH_TESTING: 'Everything it needs is installed; not produced here yet',
                    Label.ONLINE_WITH_LIMITS: f'Depends on {a.format.online}',
                    Label.MISSING: 'Needs ' + ', '.join(a.missing)}[a.label])

    hours = answers.hours_per_day or DEFAULT_HOURS
    per_day = int(hours * 60 // a.minutes[1]) if a.minutes[1] else None
    if not source or a.label == Label.MISSING:          # not a candidate: no point scoring speed or style
        return FormatOption(id=a.format.id, name=a.format.name, label=a.label, score=round(score, 2), reasons=reasons,
                            limits=limits, minutes_per_video=a.minutes, per_day_capacity=per_day,
                            evidence=(a.evidence or {}).get('video'))
    if a.format.length != 'long':
        score += 0.25
        reasons.append('A Short proves the format fastest - the cheapest first pilot')
    if per_day is not None:
        if per_day < 1:
            score -= 1.5
            limits.append(f'One video takes longer than the {hours:g} production hours you allowed per day')
        elif per_day < channel.shorts_per_day and a.format.length != 'long':
            score -= 0.75
            limits.append(f'Fits {per_day} per day in {hours:g} h - below the planned {channel.shorts_per_day}')
        else:
            reasons.append(f'Fits about {per_day} per day in {hours:g} production hours')

    fast = a.minutes[1] <= 60
    if answers.priority == 'frequency':
        score += 0.75 if fast else -0.5
        reasons.append('Quick to produce - suits posting often' if fast else 'Slow to produce for a frequency-first plan')
    elif answers.priority == 'quality' and not fast:
        score += 0.5
        reasons.append('Higher production value - suits a quality-first plan')

    return FormatOption(id=a.format.id, name=a.format.name, label=a.label, score=round(score, 2), reasons=reasons,
                        limits=limits, minutes_per_video=a.minutes, per_day_capacity=per_day,
                        evidence=(a.evidence or {}).get('video'))


def _with(answers: Answers, **changes) -> Answers:
    return dataclasses.replace(answers, **changes)


def recommend(channel: ChannelProfile, device: DeviceProfile, answers: Answers, evidence: Evidence) -> Recommendation:
    options = sorted((_option(assess(f, device, answers, evidence), channel, answers) for f in FORMATS),
                     key=lambda o: (o.label != Label.MISSING, o.score), reverse=True)
    usable = [o for o in options if o.label in (Label.WORKS_HERE, Label.WORTH_TESTING) and not o.reasons[0].startswith('Does not')]
    start = usable[0] if usable else options[0]
    if start.label == Label.WORKS_HERE:
        why = f'{start.name}: it suits this channel’s material and this machine has already produced one.'
    elif start.label == Label.WORTH_TESTING:
        why = f'{start.name}: it suits this channel’s material and every tool it needs is installed. Make the pilot to prove it.'
    else:
        why = f'Nothing fits yet. Closest option: {start.name} - it needs {", ".join(r for r in start.reasons if r.startswith("Needs"))}.'

    # The channel's main material needs the owner's recordings, and the owner said there are none: ask for them.
    owner_sources = {'owner_footage', 'screen'}
    if answers.owner_footage is False and channel.visual_sources and channel.visual_sources[0] in owner_sources:
        need = 'screen recordings of the software' if channel.visual_sources[0] == 'screen' else 'recordings of your own work'
        why += (f' This channel is built on {need}, which only you can supply: record a few and choose the folder under '
                f'"Your footage" - until then the factory will not pretend to show what it has not seen.')
    # An unanswered question that would change the result is surfaced instead of silently assumed.
    if answers.owner_footage is None and owner_sources & set(channel.visual_sources[:2]):
        if_yes = recommend(channel, device, _with(answers, owner_footage=True), evidence)   # recursion ends: answered
        if if_yes.start_with != start.id:
            alt = next(o.name for o in if_yes.options if o.id == if_yes.start_with)
            why += (f' This channel is built around the owner’s own recordings: answer “Can you record your own '
                    f'footage?” - if yes, start with {alt} instead.')
    cannot = ['Views or growth: audience fit is a hypothesis until real viewers respond',
              'That every topic has usable pictures - each pitch is checked before its script is written']
    if not device.cuda:
        cannot.append('Local AI-generated video: this machine has no NVIDIA GPU')
    if answers.owner_footage is not True:
        cannot.append('Demonstrations of real work or software: the factory cannot film them for you')
    return Recommendation(niche=channel.niche, start_with=start.id, why=why, options=options, cannot_promise=cannot)
