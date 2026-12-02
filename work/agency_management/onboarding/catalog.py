"""The production formats this factory knows, what each one needs, and how to label it for a given machine.

A format is labelled from three inputs only - its requirements, the device profile, and the evidence registry - so
every label can be explained: "Works here" always points at the finished sample that earned it.

Times are *measured* production minutes on the reference machine (Intel i5-10210U, 4 cores / 8 threads, 24 GB RAM,
integrated graphics, no NVIDIA GPU) from the factory's own run logs, not estimates. ``speed`` rescales them for a
machine with more or fewer CPU threads (rendering is CPU bound); this is a first-order guide until a benchmark runs.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .models import Answers, DeviceProfile, Label, now_iso

REFERENCE_THREADS = 8


@dataclass(frozen=True)
class Format:
    id: str
    name: str
    summary: str
    length: str                                     # short | long | both
    minutes: tuple[int, int]                        # measured on the reference machine
    serves: tuple[str, ...]                         # visual sources this format turns into video
    needs: tuple[str, ...] = ()                     # device checks that must all pass
    needs_owner: str = ''                           # material only the owner can supply ('' = none)
    online: str = ''                                # hosted service it depends on ('' = fully local)
    needs_cuda: bool = False
    strengths: tuple[str, ...] = ()
    limits: tuple[str, ...] = ()


CORE = ('ffmpeg', 'pkg:PIL', 'font')
VOICE = ('pkg:chatterbox',)
CAPTIONS = ('pkg:faster_whisper', 'whisper_model')

FORMATS: tuple[Format, ...] = (
    Format('archive_short', 'Narrated archive Short',
           'Real photographs and documents, a clear voice, word-timed captions and slow camera moves.',
           'short', (25, 45), ('archive', 'diagram'), CORE + VOICE + CAPTIONS,
           strengths=('Every picture is real evidence the viewer can inspect', 'Fast and repeatable on a laptop'),
           limits=('Only as strong as the archive: a topic with no surviving pictures cannot be shown',)),
    Format('pro_explainer_short', 'Shot-planned explainer Short',
           'A picture chosen for every sentence, 2.5D photo moves, punch-word titles and an AI review of the cut.',
           'short', (120, 160), ('archive', 'stock', 'film', 'diagram'), CORE + VOICE + CAPTIONS + ('pkg:torch', 'pkg:transformers', 'pkg:cv2'),
           strengths=('Each sentence gets its own matching shot', 'Highest retention format the factory has shipped'),
           limits=('About 2-3 hours per Short on this class of machine', 'Uses AI calls for planning and review')),
    Format('documentary_long', 'Mini-documentary (long video)',
           'A 5-8 minute story with chapters, evidence shots and a closing callback.',
           'long', (300, 420), ('archive', 'stock', 'film'), CORE + VOICE + CAPTIONS + ('pkg:torch', 'pkg:transformers'),
           strengths=('Builds watch time and loyal viewers', 'Room for real explanation'),
           limits=('Needs enough distinct material for 60+ shots', 'Occupies the machine for most of a day')),
    Format('motion_graphics', 'Motion-graphics explainer',
           'Timelines, maps with pins, counters, charts and labelled diagrams drawn by the factory itself.',
           'both', (30, 60), ('diagram', 'archive'), CORE + VOICE + CAPTIONS,
           strengths=('100% original visuals: no rights questions', 'Works when no photographs exist'),
           limits=('Abstract: best mixed with real pictures, weak on its own for emotional stories',)),
    Format('animated_diagram', 'Animated diagram (Manim)',
           'Precise animated diagrams - orbits, mechanisms, numbers that move - rendered from code.',
           'both', (15, 40), ('diagram',), CORE + ('tool:manim',),
           strengths=('Explains how something works, step by step', 'Original and copyright-free'),
           limits=('Each scene type has to be designed once before it can repeat',)),
    Format('film_commentary', 'Film and series commentary',
           'Short clips and stills from films or trailers with commentary, facts and a clear opinion.',
           'both', (120, 160), ('film',), CORE + VOICE + CAPTIONS + ('pkg:torch', 'pkg:transformers'),
           strengths=('Large existing audiences search for these titles',),
           limits=('Relies on fair use for third-party clips: a claim can block or demonetise a video',
                   'Commentary must add real analysis, not just narrate the scene')),
    Format('owner_demo', 'Demonstration built on your footage',
           'Your own recordings of the process, cut tight, with captions, callouts and a narrated explanation.',
           'both', (30, 70), ('owner_footage',), CORE + VOICE + CAPTIONS, needs_owner='your own recordings of the work',
           strengths=('Shows real skill nobody else can copy', 'No rights risk'),
           limits=('Depends on you recording the work: the factory cannot film it',)),
    Format('screen_tutorial', 'Screen tutorial',
           'Step-by-step software lessons edited from screen recordings, with zooms and captions.',
           'both', (30, 70), ('screen',), CORE + VOICE + CAPTIONS, needs_owner='screen recordings of the software',
           strengths=('Answers exact search questions people type',),
           limits=('The factory cannot demonstrate software it has not seen: it needs your recording',)),
    Format('ai_image_story', 'Illustrated story (AI images)',
           'Scenes painted by an image model where no photograph exists, clearly labelled as illustration.',
           'both', (60, 120), ('ai_image',), CORE + VOICE + CAPTIONS + ('cli:codex',), online='ChatGPT image generation (plan quota)',
           strengths=('Shows scenes no camera recorded',),
           limits=('Shares the subscription quota with script writing', 'Must be labelled as AI illustration, never as evidence')),
    Format('comic_story', 'Comic story (long video + Shorts)',
           "One subject's whole story in chapters, painted as original comic illustration with animation clips; every "
           'chapter is also posted as its own Short (the comic story style).',
           'long', (90, 180), ('ai_image',), CORE + CAPTIONS + ('cli:codex',),
           online='ChatGPT image generation in BrowserOS + Codex animation (plan quotas)',
           strengths=('One long video a few times a week gives about 10 Shorts each', 'Shows scenes no camera recorded'),
           limits=('Pictures and clips use the ChatGPT plan quota (budget in Platform settings)',
                   'Retells existing stories: check the rights before monetizing')),
    Format('ai_video', 'AI-generated video sequences',
           'Short cinematic shots generated by a video model.',
           'both', (240, 600), ('ai_image',), CORE, needs_cuda=True,
           strengths=('Cinematic motion without footage',),
           limits=('Local models need an NVIDIA GPU with plenty of video memory',
                   'Hosted generators are paid or heavily queued')),
)

BY_ID = {f.id: f for f in FORMATS}


# ------------------------------------------------------------------------------------------------ evidence registry
@dataclass
class Evidence:
    """Finished samples that prove a format on this installation. Stored as JSON next to the onboarding records."""

    path: Path
    samples: dict[str, list[dict]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> 'Evidence':
        data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        return cls(path, data.get('samples', {}))

    def add(self, format_id: str, video: str, minutes: float, note: str = '') -> None:
        if format_id not in BY_ID:
            raise KeyError(f'unknown format {format_id!r}')
        self.samples.setdefault(format_id, []).append({'video': str(video), 'minutes': round(minutes, 1), 'note': note, 'made_at': now_iso()})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({'samples': self.samples}, indent=1, ensure_ascii=False), encoding='utf-8')

    def best(self, format_id: str) -> dict | None:
        """Newest sample whose video still exists (a deleted file no longer proves anything)."""
        alive = [s for s in self.samples.get(format_id, []) if Path(s['video']).exists()]
        return alive[-1] if alive else None


# ------------------------------------------------------------------------------------------------------ labelling
@dataclass
class Assessment:
    format: Format
    label: Label
    missing: list[str]
    evidence: dict | None
    minutes: tuple[int, int]


def speed_factor(device: DeviceProfile) -> float:
    threads = device.threads or REFERENCE_THREADS
    return min(2.0, max(0.4, REFERENCE_THREADS / threads))


def assess(fmt: Format, device: DeviceProfile, answers: Answers, evidence: Evidence) -> Assessment:
    missing = [(device.check(c).name if device.check(c) else c) for c in fmt.needs if not device.has(c)]
    if fmt.needs_cuda and not device.cuda:
        missing.append('an NVIDIA GPU (CUDA)')
    if fmt.needs_owner and answers.owner_footage is not True:
        missing.append(fmt.needs_owner)
    factor = speed_factor(device)
    minutes = (round(fmt.minutes[0] * factor), round(fmt.minutes[1] * factor))
    proof = evidence.best(fmt.id)
    if missing:
        label = Label.MISSING
    elif fmt.online:
        label = Label.ONLINE_WITH_LIMITS if answers.online_tools is not False else Label.MISSING
        if answers.online_tools is False:
            missing.append(f'permission to use {fmt.online}')
    elif proof:
        label = Label.WORKS_HERE
    else:
        label = Label.WORTH_TESTING
    return Assessment(fmt, label, missing, proof, minutes)
