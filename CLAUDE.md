# Money Printer by Stoners: notes for Claude

Read automatically by every Claude session in this folder: the dashboard's **Assistant → Ask Claude**, the engine's
AI calls, and interactive sessions.

## The owner

- Runs one YouTube channel, set up on the dashboard's **My channel** page (name and id are stored there, never in code).
- May not be technical: answer in short, plain sentences, without code.
- Decide routine and creative questions yourself. Ask only about spending (the picture budget), rights, public
  release, and things only a person can do (watching, listening, approving).

## How it works

- **Engine:** `work/agency_management/studio`.
  - The stages of each production line are in `pipeline.json`.
  - Each video has one folder, `outputs/Daily/<date>/<ID>/`; its `state.json` records what happened.
  - The owner controls everything on the dashboard (http://127.0.0.1:8765): My channel, Live work, Production
    pipeline, Quality control, Repair center, Release center, Platform settings, Special orders.
- **Comic story style:** profile `comic_story_v1`.
  - Lines `youtube_comic` (long video) and `youtube_comic_short` (one Short per chapter).
  - Stages: `work/agency_management/studio/stages_comic.py`. Tools: `work/comic/lib`. Style: `work/comic/PLAYBOOK.md`.
- **Order a comic video:** Special orders → Comic story, or
  `cd work/agency_management && ../comic_pipeline/.venv/bin/python -m studio order "<topic>" 1 --profile comic_story_v1`.
- **Budgets, posting times and approval:** Platform settings → YouTube (pictures per comic video, Shorts per day,
  "Wait for my approval" or "Automatic after all checks").

## The style

- one subject's whole story in chapters, like the reference channels Rover Explains and Born in Lore;
- a new picture about every 3 s (~150 per long video); measure it with the `judge-video` skill;
- painted original illustration, never a likeness or costume of an existing character; full pictures, faces never cropped;
- motion made locally: a 2.5D camera through each picture and pose sequences (2-3 pictures of one action in a row);
- Kokoro "Michael" voice at 1.15×;
- Shorts: word-by-word captions with the spoken word on a red box, no yellow;
- long videos: no burned-in captions and no slam-in words, a separate .srt subtitle file;
- every fact from 2+ sources, original comics only, no film details.

## Never

- Upload or post yourself. Posting goes only through the engine's upload stage, after the release check and the
  owner's approval (or the owner's automatic mode).
- Change approval, publishing or budget settings for the owner.
- Use paid APIs.
- Make pictures or animation with Codex: pictures come only from the owner's ChatGPT web chat (BrowserOS).
  (Codex may research, write and review: with web search and attached pictures it can replace Claude.)
- Re-upload a video that has `published.json`.

## Lessons

- **ChatGPT pictures:** attach only the cast members a scene shows (crops of the character sheet), or ChatGPT copies
  everyone into every scene. Each chat is deleted after its picture is saved.
- **ChatGPT refusals:** describe violence without harm to a person.
- **Reading pages in BrowserOS:** use `read` or `snapshot`, not page JavaScript.
- **Questions to the owner on the dashboard** are in-page dialogs (`core/ask.js`), never `window.confirm`: some
  browsers answer native pop-ups by themselves.
