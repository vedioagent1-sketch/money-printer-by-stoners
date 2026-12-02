"""Items 1 + 2 - one cheap call per video plans the opening and every sentence's picture.

beats[i] for sentence i: still_query (film still of THAT moment), 3 concrete stock-footage queries, must_show,
must_not_show (what a wrong clip would look like), title_words (1-4 words on screen). Plus hook_text (2-6 words, names
the film) and the music mood."""
import json

from . import ai
from .factcheck import sentences

MOODS = ['tense', 'mystery', 'epic', 'dark', 'sad', 'uplifting']

PROMPT = """You plan the visuals of a vertical YouTube Short / TikTok about films, TV or comics ("hidden truth" channel).
For EACH numbered sentence choose what the viewer sees while it is spoken:
- still_query: an image-search query for a real film/TV/comic still of exactly this moment or character
  (film title + character + scene), e.g. "The Dark Knight Joker police car window scene".
- queries: 3 stock-footage search queries (Pixabay) with CONCRETE, filmable nouns, most specific first
  Use only real subjects or places explicitly described in the line. For a line that interprets evidence, asks a
  question, makes a transition or says what remains unknown, leave both queries empty unless the line actually names
  a specific visual subject. Do not invent a prop or action to stand in for a claim (no magnifying glass or puzzled
  actor to mean uncertainty). The editor can show the line as a clearly labelled commentary or a supported graphic.
- must_show: one short description of the ideal picture (used to score candidates with an image model).
- must_not_show: 2-4 short things a wrong-but-similar clip would show (e.g. for "golden rope": "noodles", "pasta",
  "food"), to reject off-topic matches.
- title_words: 1-4 punchy words from the sentence to show on screen (UPPERCASE not needed).
- graphic (optional, AT MOST 2 per video, only where it truly helps): an animated card we draw ourselves, for a
  sentence built on a year, a big number, a place, or a sequence of dates. One of:
  {"type": "year", "value": 1923, "label": "Frye v. United States"}
  {"type": "counter", "value": 5000000000, "label": "people erased"}
  {"type": "timeline", "events": [[2010, "Iron Man 2"], [2011, "Thor"]]}   (2-5 events, facts from the script only)
  {"type": "map", "place": "New Mexico", "lat": 34.5, "lon": -106.0}       (real coordinates)
  Leave "graphic" out for all other sentences.
THE OPENING (sentence 1) MATTERS MOST (owner rule, 20 Nov): if sentence 1 names a clue, scene, object or contradiction,
the viewer must SEE exactly that thing while hearing the line, large enough to recognise on a phone with the sound off.
So for sentence 1: still_query = the exact scene/object named (film + scene + object, e.g. "Iron Man 2 Thor hammer
crater scene", "The Dark Knight Joker scars story Rachel party scene"); must_show = that exact thing, concretely.
Also:
- hook_text: 2-6 words for the first 2 seconds on screen. It must name the film/series/character and make a bold,
  specific claim (e.g. "The Joker Planned Everything"). No question marks, no hashtags.
- mood: the music mood, one of: MOODS. Avoid these moods (already used today): AVOID.
Reply with ONLY JSON: {"hook_text": "...", "mood": "...", "beats": [{"i": 1, "still_query": "...", "queries": ["...","...","..."],
"must_show": "...", "must_not_show": ["..."], "title_words": "..."}, ...]}  (one beat per sentence, same order)
TITLE: TITLE_
SENTENCES:
"""


def make(job, avoid=()):
    sents = sentences(job['script'])
    prompt = (PROMPT.replace('MOODS', ', '.join(MOODS)).replace('AVOID', ', '.join(avoid) or 'none')
              .replace('TITLE_', job.get('title', '')) + '\n'.join(f'{i + 1}. {s}' for i, s in enumerate(sents)))
    recipe_id = job.get('recipe_id', 'film_commentary')
    graphics_first = recipe_id in ('motion_graphics', 'animated_diagram')
    if recipe_id != 'film_commentary':
        from onboarding.recipes import RECIPES
        recipe = RECIPES[recipe_id]
        prompt = ("Plan one shot for each numbered sentence. Return JSON with hook_text (2-6 words), mood "
                  + str(MOODS) + " and beats, each with still_query, queries, must_show, must_not_show and title_words. "
                  + "Use the actual subject and these picture sources: " + str(recipe.sources) + ". " + recipe.writing
                  + " When the sentence contains a supported number, year, coordinate or sequence, include graphic: "
                  + 'e.g. {"type":"counter","value":3,"label":"missions"} or {"type":"timeline","events":[[1961,"launch"],[1969,"landing"]]}. '
                  + "Use only facts in the sentence. " + ("Use graphics as the main visual. " if graphics_first else "")
                  + "\n" + "\n".join(f"{i+1}. {s}" for i, s in enumerate(sents)))
    res = ai.ask(prompt, model=ai.HAIKU, effort='low')
    beats = res.get('beats') or []
    if len(beats) != len(sents):
        raise RuntimeError(f'plan has {len(beats)} beats for {len(sents)} sentences')
    from .graphics import valid
    n_graphics = 0
    for s, b in zip(sents, beats):
        b['text'] = s
        if isinstance(b.get('title_words'), list):
            b['title_words'] = ' '.join(str(word) for word in b['title_words'])
        if isinstance(b.get('must_show'), list):
            b['must_show'] = '; '.join(str(word) for word in b['must_show'])
        if recipe_id != 'film_commentary' and not b.get('graphic'):
            import re
            year = re.search(r'\b(?:18|19|20)\d{2}\b', s)
            if year:
                b['graphic'] = {'type': 'year', 'value': int(year.group()), 'label': job.get('subject') or 'Date'}
        if b.get('graphic') and (not valid(b['graphic']) or (not graphics_first and n_graphics >= 2)):
            b.pop('graphic')
        n_graphics += bool(b.get('graphic'))
        b['queries'] = [q for q in (b.get('queries') or []) if q][:3]
        if recipe_id != 'film_commentary' and not b['queries']:
            b['queries'] = [s]
        if recipe_id == 'film_commentary':
            b['still_query'] = b.get('still_query') or ''
        b['must_not_show'] = [x for x in (b.get('must_not_show') or []) if x][:4]
    words = (res.get('hook_text') or '').replace('?', '').split()
    if recipe_id != 'film_commentary' and len(words) > 6:
        words = words[:6]
    if not 2 <= len(words) <= 6:
        raise RuntimeError(f'hook_text has {len(words)} words (want 2-6): {res.get("hook_text")!r}')
    if res.get('mood') not in MOODS:
        res['mood'] = next(m for m in MOODS if m not in avoid) if len(set(avoid)) < len(MOODS) else 'mystery'
    return {'hook_text': ' '.join(words), 'mood': res['mood'], 'beats': beats}


def dump(p):
    return json.dumps(p, indent=1, ensure_ascii=False)
