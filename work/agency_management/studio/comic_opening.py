"""Plan and screen one opening in a standalone folder, without creating a production job."""
from __future__ import annotations

import argparse
import math
import re
from pathlib import Path
from types import SimpleNamespace

from sections.engine.context import Ctx, Hold
from studio import comic_pilot, stages_comic
from studio.resources import Wait
from studio.scene91.cache import file_lock
from studio.state import read_json, write_json


def prepare(spec):
    """Resolve exact spoken cues and check the request budget before a provider can run."""
    import longform

    budget, shots, cast = spec['budget'], spec['shots'], spec['cast']
    if not (type(budget['images']) is int and type(budget['clips']) is int
            and 5 <= len(shots) <= 8 and len(shots) + bool(cast) <= budget['images'] <= 9
            and 2 <= budget['clips'] <= 3):
        raise ValueError('use five to eight shots, at most nine picture requests and two or three clip requests')
    max_shot = spec.get('max_shot_seconds', comic_pilot.MAX_HOLD_S)
    if type(max_shot) not in (int, float) or not math.isfinite(max_shot) or not 2 <= max_shot <= comic_pilot.MAX_HOLD_S:
        raise ValueError('max_shot_seconds must be between 2 and 5.25')
    text = spec['narration'].strip()
    if not 30 <= len(text.split()) <= 115 or text[-1] not in '.!?':
        raise ValueError('supply only the opening narration, ending with a complete sentence')
    names = {item['name'] for item in cast}
    if len(names) != len(cast) or not all(item['look'].strip() for item in cast):
        raise ValueError('each original character needs a distinct name and a visual description')
    chapter = {'id': 'opening', 'text': text, 'art': [], 'cues': {}, 'action': {}, 'measured_cues': True, 'year_cards': {},
               'max_shot_seconds': max_shot}
    scenes = {}
    for shot in shots:
        key = shot['key']
        if not comic_pilot._KEY.fullmatch(key) or key == 'sheet' or key in scenes:
            raise ValueError('each shot needs a distinct picture key other than sheet')
        if not set(shot['characters']) <= names or not shot['brief'].strip():
            raise ValueError(f'{key}: supply a visual brief and refer only to the original cast')
        chapter['art'].append(key)
        chapter['cues'][key] = shot['cue']
        if shot.get('action'):
            chapter['action'][key] = shot['action']
        if (year := shot.get('year_card')) is not None:
            if not isinstance(year, str) or not re.fullmatch(r'(?:18|19|20)\d{2}', year) or year not in text:
                raise ValueError(f'{key}: the date card must match a year in the narration')
            chapter['year_cards'][key] = year
        scenes[key] = {'prompt': shot['brief'], 'characters': shot['characters']}
    positions = longform.cue_indices(chapter)
    if next(iter(positions.values())) != 0:
        raise ValueError('the first cue must start at the first word')
    script = {'title': spec['title'], 'spoken': spec.get('spoken', {}), 'chapters': [chapter],
              'comic_pilot_version': comic_pilot.VERSION}
    return script, {'cast': cast, 'scenes': scenes}, positions


def run(spec, folder, *, generate=False):
    stages_comic._lib()
    script, plan, positions = prepare(spec)
    folder = folder.resolve()
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        if not (folder / 'opening_request.json').is_file() and any(folder.iterdir()):
            raise ValueError('use a new folder or resume an existing standalone opening')
    with (folder / '.opening.lock').open('a+b') as handle, file_lock(handle, blocking=False):
        request = folder / 'opening_request.json'
        if request.exists() and read_json(request) != spec:
            raise ValueError('the opening request changed; use a separate preview folder')
        if not request.exists():
            write_json(request, spec)
        write_json(folder / 'script.json', script)
        write_json(folder / 'art_plan.json', plan)
        chapter = script['chapters'][0]
        words, duration, _ = comic_pilot._voice(folder, script, chapter)
        end, timeline, actions = comic_pilot._timeline(chapter, words, float(duration), plan['scenes'])
        write_json(folder / 'opening_plan.json', {'duration_s': end, 'word_positions': positions,
                                                  'timeline': timeline, 'action_keys': [item[0] for item in actions]})
        if not generate:
            return folder / 'opening_plan.json'
        isolated = SimpleNamespace(studio_dir=folder / 'reports')
        video = SimpleNamespace(dir=folder, load=lambda: {'mode': 'create_only'})
        ctx = Ctx(isolated, video, {'id': 'opening'})
        return folder / stages_comic.art(ctx, opening_budget=spec['budget'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--generate', action='store_true', help='use the approved picture and action-clip request budgets')
    args = parser.parse_args()
    try:
        print(run(read_json(args.spec), args.folder, generate=args.generate))
    except (ValueError, TypeError, KeyError, OSError, Hold, Wait) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
