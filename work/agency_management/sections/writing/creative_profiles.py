"""Channel-aware creative writing profiles (Phase 9.2 P1, owner authorization 1 Dec 2026).

Five distinct profiles, each derived from an owner reference channel that was verified and observed from actual
playback (outputs/phase92-hybrid/PROFESSIONAL_CREATIVE_CAPABILITY_AUDIT.md), plus the existing factual documentary
writer, which stays the default. A profile is selected explicitly (a channel's saved preference or an order
argument); nothing switches automatically.

A profile describes a writer's craft OPTIONS - hook strategies, structures, narrative devices, the narrator's voice,
humour, the visual language the scenes are imagined in, the artwork that language usually needs - never a formula:
no fixed picture rate, no mandatory object per clause, no fixed curiosity-gap length, no compulsory joke or
callback. Facts stay governed by the same claim list and fact check; fictional-lore profiles state canon claims
with the work they come from.

Creative visual intentions are kept apart from what the factory can source or render today: every beat carries a
`visual_intent` (the picture as imagined), `visual` (only what can actually be found as evidence or archive
footage - the picture stage searches with it, so it is left empty rather than filled with an imagined image) and
`artwork_needs` (illustrations, environments, props, diagrams the intent requires). Missing artwork is named, never
reduced to generic shapes."""
from __future__ import annotations

from typing import Any

PROFILE_REVISION = 'p1-creative-profiles-1'

DEVICES = ('metaphor', 'analogy', 'humour', 'contrast', 'character_action', 'recurring_device', 'callback',
           'flash_forward', 'question', 'reveal', 'comparison')
ARTWORK_KINDS = ('character', 'expression', 'pose', 'environment', 'prop', 'visual_metaphor', 'diagram',
                 'evidence_image', 'footage', '3d_model', 'icon', 'map', 'label')

PROFILES: dict[str, dict[str, Any]] = {
    'lore_second_person': {
        'name': 'Second-person lore life story',
        'reference': {'channel': 'Born in Lore', 'id': 'UCBV6H_ZzQHW8O1h7NoiaW_w',
                      'observed': '"What If You Were Born as Tommy Vercetti?" (3dN6qH2lQ-k)'},
        'scope': 'the life of one character from a game, comic, film or book, told to the viewer as "you", faithful '
                 'to canon; commentary and summary, never long quotation of the original work',
        'facts': 'canon',
        'voice': 'second person ("you"), present tense, conversational and dry; short spoken sentences',
        'hook_options': [('a flash-forward of where this life ends up, then back to the start ("But right now? You\'re '
                         'a baby.")'), 'the single choice that defines the life, posed before its context',
                         'an ordinary detail of the beginning that contrasts with the ending'],
        'structure_options': ['chronological life stages from birth to the defining end',
                              'the stages framed by an object or place from the character\'s world that returns'],
        'devices': ['flash_forward', 'recurring_device', 'contrast', 'humour', 'character_action', 'callback',
                    'question'],
        'humour': 'dry understatement and lists where they fit the life; never at the cost of the story\'s weight',
        'visual_language': 'illustrated scenes of each life stage; the character\'s world shown through rooms, '
                           'objects and other characters; labels and circles on people and documents',
        'artwork': ['character', 'expression', 'pose', 'environment', 'prop', 'label'],
        'closing_options': ['a question that puts the viewer in the character\'s decisive moment',
                            'the life\'s last image answering its first'],
    },
    'lore_history': {
        'name': 'The entire history of a character',
        'reference': {'channel': 'Rover Explains', 'id': '@roverexplainsthings',
                      'observed': '"The ENTIRE History Of DOCTOR DOOM" (ZfffqOOlLAY)'},
        'scope': 'the complete story of a character or figure from comics, games, film or myth, in third person, '
                 'faithful to canon',
        'facts': 'canon',
        'voice': 'third person, a storyteller\'s calm authority with understated wit; plain spoken sentences',
        'hook_options': ['a paradox at the height of the character\'s power (everything, yet still the mask)',
                         'the end state stated plainly, with the reason withheld'],
        'structure_options': ['origin, turning points and the present, each a scene', ('a mystery traced back to its '
                              'cause, then forward')],
        'devices': ['contrast', 'humour', 'character_action', 'callback', 'recurring_device', 'reveal'],
        'humour': 'contrast and deadpan juxtaposition (what something is not), sparingly',
        'visual_language': 'staging lines literally in illustrated settings; new characters introduced with a name '
                           'label; mood through light and colour; an ending that revisits earlier scenes',
        'artwork': ['character', 'expression', 'pose', 'environment', 'prop', 'label', 'visual_metaphor'],
        'closing_options': ['a summary that revisits the key scenes', 'the opening image, now understood'],
    },
    'human_story': {
        'name': 'Human life and science, drawn simply',
        'reference': {'channel': 'Ink Explainer', 'id': '@Inkexplainer96',
                      'observed': '"Your Entire Life as an Ancient Human" (m10wP37tWp4)'},
        'scope': 'human history, behaviour and the science of everyday life, often as "you" living in another time',
        'facts': 'real',
        'voice': 'warm second person; curious, plain and lightly funny',
        'hook_options': ['a counter-intuitive claim about the viewer\'s own life', ('a familiar moment that was once '
                         'a matter of survival')],
        'structure_options': ['life stages in another era', 'a question answered through then-and-now comparisons'],
        'devices': ['metaphor', 'comparison', 'humour', 'character_action', 'recurring_device'],
        'humour': 'gentle situational jokes in the drawings and the narration',
        'visual_language': 'simple hand-drawn people in uncluttered scenes; handwritten cards for numbers and eras; '
                           'side-by-side comparisons; maps with a pin; metaphors drawn as objects',
        'artwork': ['character', 'pose', 'environment', 'prop', 'visual_metaphor', 'map', 'label'],
        'closing_options': ['what the life tells us about the viewer today'],
    },
    'invention_story': {
        'name': 'How people invented it',
        'reference': {'channel': 'Quill Explains', 'id': '@quilldaily',
                      'observed': '"How Did Humans Build GPS?" (Vws7l8n1kgM)'},
        'scope': 'the history of an invention or technology and the people who made it, starting from the viewer\'s '
                 'present-day use of it',
        'facts': 'real',
        'voice': 'friendly, quick second person for the present-day scene, then storytelling third person for the '
                 'history',
        'hook_options': ['a relatable present-day moment where the technology quietly saves the viewer',
                         'a puzzle in everyday use the history will answer'],
        'structure_options': [('present-day scene, then the inventors\' problem, false starts, breakthrough and how it '
                              'reached the viewer'), ('one key mechanism explained through an everyday analogy, then '
                              'its history')],
        'devices': ['analogy', 'humour', 'character_action', 'question', 'callback'],
        'humour': 'light comic exaggeration of the everyday scene; reactions of the people involved',
        'visual_language': 'simple characters in detailed, lit everyday and historical places; an everyday analogy '
                           'before the technical diagram; dates and names handwritten into the scene',
        'artwork': ['character', 'expression', 'environment', 'prop', 'diagram', 'label'],
        'closing_options': ['back to the present-day scene, now understood'],
    },
    'mechanism_teardown': {
        'name': 'How it works, taken apart',
        'reference': {'channel': 'Exploded Works', 'id': '@explodedworks',
                      'observed': '"How a Jet Engine Works (3D Animation)" (2NxIT7mUIiw)'},
        'scope': 'how a machine, device or system works inside, part by part',
        'facts': 'real',
        'voice': 'clear guided tour ("let\'s look inside"); precise numbers spoken plainly',
        'hook_options': ['a physical paradox the machine resolves (why doesn\'t it melt?)', ('one surprising number '
                         'about what happens inside')],
        'structure_options': [('outside, then inside part by part along the path of energy or material, then the '
                              'answer to the opening paradox')],
        'devices': ['question', 'reveal', 'comparison', 'analogy'],
        'humour': 'rarely; clarity first',
        'visual_language': 'the object seen from outside, then x-ray, exploded and cutaway views; labels and '
                           'readouts pinned to the parts; a magnified detail for the key part',
        'artwork': ['3d_model', 'diagram', 'label'],
        'closing_options': ['the opening paradox answered by the part that solves it'],
    },
    'developer_own_edit_v1': {
        'name': 'Developer Own Edit V1 (DOE)',
        'reference': {'channel': 'Comic story (own original identity)', 'id': 'developer_own_edit_v1',
                      'observed': 'flexible influences, not quotas: Rover Explains (cinematic comic illustration, lore, '
                                  'dramatic composition) ~60 %; Born in Lore (immersive storytelling, emotional '
                                  'progression, consequences) ~25 %; Quill Explains and Ink Explainer (visual humour, '
                                  'intelligent comparisons, metaphors, explanations) ~15 %'},
        'scope': 'comic-book characters\' decisions and their consequences: causes and effects, moral conflicts, '
                 'emotional stakes, transformations, effects on other characters and on the fictional world, and the '
                 'payoff; canon-based analysis plus clearly labelled hypothetical scenarios. Not a biography, not a '
                 'Wikipedia-style summary, not slideshow narration',
        'facts': 'canon',
        'hypotheticals': True,
        'voice': 'a storyteller who puts the viewer inside the moment of decision, then steps back to weigh what it '
                 'cost; cinematic, emotionally honest, with flashes of wit; second person where it deepens immersion',
        'hook_options': ['the moment just before the decision, with what is at stake', ('the consequence first, the '
                         'choice that caused it withheld'), 'a small, human choice that changed a whole world'],
        'structure_options': [('decision, immediate consequence, ripple effects on others and the world, the '
                              'character\'s transformation, payoff'), ('two paths: what canon shows happened, then a '
                              'clearly labelled hypothetical of the other choice, then what the difference means')],
        'devices': ['contrast', 'character_action', 'callback', 'reveal', 'comparison', 'metaphor', 'humour',
                    'question'],
        'humour': 'brief wit and smart comparisons that release tension; never undercuts a tragic consequence',
        'visual_language': 'original cinematic comic illustration: dramatic close-ups on faces at the moment of choice, '
                           'illustrated environments with meaningful action, lighting and colour that turn with the '
                           'consequence, compositions that place a decision and its result in one frame; an original '
                           'look, never a copy of a publisher\'s or creator\'s art',
        'artwork': ['character', 'expression', 'pose', 'environment', 'prop', 'visual_metaphor', 'label'],
        'closing_options': ['the transformation the decision caused, tied back to the opening moment',
                            'the lesson the character carries, shown rather than stated'],
    },
}
MODES = ('canon', 'analysis', 'hypothetical')


def get(profile_id: str) -> dict[str, Any]:
    if profile_id not in PROFILES:
        raise ValueError(f'unknown creative writing profile {profile_id!r} (known: {", ".join(PROFILES)})')
    return PROFILES[profile_id]


def brief(profile_id: str) -> dict[str, Any]:
    """The profile as the writer sees it (options, not rules)."""
    p = get(profile_id)
    return {'id': profile_id, **{k: v for k, v in p.items() if k != 'reference'},
            'reference_channel': p['reference']['channel'],
            **({'influences': p['reference']['observed']} if p.get('hypotheticals') else {}),
            'note': ('These are craft options drawn from owner reference channels. Use what serves this story; none '
                     'of them is compulsory. Build this channel\'s own original identity; do not imitate any channel\'s '
                     'characters, artwork or sequences.') if p.get('hypotheticals') else
                    ('These are craft options drawn from an owner reference channel. Use what serves this story; none '
                     'of them is compulsory. Do not imitate that channel\'s characters, artwork or sequences.')}


def claim_problems(claims: Any) -> list[str]:
    """Profiles with hypotheticals: every claim says whether it is canon (with the source work it comes from) or a
    labelled hypothetical, so analysis and speculation can never be checked or presented as canon."""
    out = []
    for c in claims if isinstance(claims, list) else []:
        if not isinstance(c, dict):
            continue
        if c.get('basis') not in ('canon', 'hypothetical'):
            out.append(f'{c.get("id")}: "basis" must be "canon" or "hypothetical"')
        elif c['basis'] == 'canon' and not str(c.get('source') or '').strip():
            out.append(f'{c.get("id")}: a canon claim names its source work in "source" (title, issue, year)')
    return out


def beat_problems(beats: list[Any], profile_id: str | None = None) -> list[str]:
    """Shape of the creative fields of each beat (no quotas: devices and artwork may be empty). Profiles with
    hypotheticals also label each beat's mode (canon | analysis | hypothetical)."""
    modes = bool(profile_id and get(profile_id).get('hypotheticals'))
    out = []
    for b in beats:
        if not isinstance(b, dict):
            continue
        bid = b.get('id')
        if not isinstance(b.get('visual_intent'), str) or not b['visual_intent'].strip():
            out.append(f'{bid}: "visual_intent" must describe the picture as imagined')
        if not isinstance(b.get('visual', ''), str):
            out.append(f'{bid}: "visual" is text: only a picture that can actually be found as evidence or footage, '
                       'otherwise ""')
        devices = b.get('devices', [])
        if not isinstance(devices, list) or any(d not in DEVICES for d in devices):
            out.append(f'{bid}: "devices" must be a list drawn from {list(DEVICES)} (empty is fine)')
        needs = b.get('artwork_needs', [])
        if not isinstance(needs, list) or any(not isinstance(n, dict) or n.get('kind') not in ARTWORK_KINDS
                                              or not str(n.get('description') or '').strip() for n in needs):
            out.append(f'{bid}: "artwork_needs" is a list of {{"kind": one of {list(ARTWORK_KINDS)}, '
                       '"description"}} (empty is fine)')
        if not isinstance(b.get('emotion', ''), str):
            out.append(f'{bid}: "emotion" is text')
        if modes and b.get('mode') not in MODES:
            out.append(f'{bid}: "mode" must be one of {list(MODES)}')
    return out
