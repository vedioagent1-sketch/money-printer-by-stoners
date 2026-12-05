# Comic story style (`comic_story_v1`)

One subject's whole story, told in chapters, as a 16:9 long video **and** one vertical Short per chapter, like the
reference channels Rover Explains ("The ENTIRE History of ...") and Born in Lore. It runs inside the factory engine:
profile `comic_story_v1`, lines `youtube_comic` and `youtube_comic_short`, stages in
`work/agency_management/studio/stages_comic.py`, tools in `work/comic/lib`.

## How one video is made

| # | Stage | What happens | Tool |
|---|---|---|---|
| 1 | research | facts about the subject, each from 2+ websites; film details excluded | Claude (web search) |
| 2 | script | 8-12 chapters, each a 45-60 s Short with a hook; a picture plan of ~budget/11 pictures per chapter (wide, two-shot, reaction close-up, detail; actions as 2-3 pose pictures in a row) | Claude |
| 3 | art | a character sheet, then every picture through Codex's image tool (the owner's ChatGPT plan); while Codex is at its usage limit, in the owner's ChatGPT chat (BrowserOS), each chat deleted after its picture is saved | `codex_image.py`, `chatgpt_image.py` |
| 4 | animate | depth layers for every picture (figure cut out, room inpainted) - local, no AI calls | `motion25d.py` |
| 5 | voice | Kokoro "Michael", paced 1.15×, word timings | `longform.py` |
| 6 | render | 2.5D camera through each picture, a new framing every ~2.5 s (wide / medium / close, heads never cut); long video without captions + `.srt`; Shorts with red-box word captions | `ffrender.py`, `motion25d.py` |
| 7 | review | measured edit (cuts, new-picture rate, same-picture runs, frozen shots) + a visual review against the style; 80/100 to pass | `judge.py` |
| 8 | shorts / package / upload | one Short per chapter, release check, then upload after the owner's approval (or automatic mode) | engine |

## The rules

- **Pictures:** painted original illustration; never a likeness, costume or logo of an existing character; full
  pictures, faces never cropped. Only from the owner's ChatGPT chat - never Codex.
- **Pace:** a new picture about every 3 s (about 150 for an 8-minute video). Check with
  `python work/comic/lib/judge.py <video.mp4>`.
- **Long video:** title and chapter cards only - no word captions, no slam-in words; subtitles as a separate file.
- **Shorts:** word-by-word captions, the spoken word on a red box, no yellow; the full picture over a blurred copy.
- **Facts:** every fact from 2+ sources; original comics only, no film details; what-ifs clearly signposted.
- **Descriptions:** credit the creators and owners, say the channel is not affiliated, and disclose AI use.

## When something goes wrong

- **ChatGPT refuses a picture:** describe the action without harm to a person; the chapter uses its other pictures.
- **ChatGPT copies every character into a scene:** each scene gets a crop of the character sheet with only its cast.
- **The review holds a video:** My channel shows the reviewer's points and a button that redraws or re-renders.
