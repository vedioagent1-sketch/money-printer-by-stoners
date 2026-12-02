---
name: judge-video
description: Judge a comic story video (long or Short) against the reference channels Rover Explains and Born in Lore and the owner's accepted Hulk episode - with measured numbers, not taste. Use before calling any render good, when the owner asks "is it good", after changing the renderer, and when a review score looks wrong.
---

# Judge a video against the reference

Never call a video good from a few still frames or from the factory's own score. Measure it, look at it in motion,
and compare with the reference. The owner has rejected renders that "looked fine" in stills.

## 1. Measure (always first)

```bash
work/comic_pipeline/.venv/bin/python work/comic/lib/judge.py <video.mp4>
```

It reports, from the video itself (local ffmpeg + OpenCV, no AI, no cost):

| number | meaning | reference |
|---|---|---|
| new shot every (typical / slow end) | median and 90th-percentile shot length, every hard cut counted (a wide -> close-up cut of the same picture too) | <= 3.0 s / <= 4.5 s |
| longest hold | the longest stretch without a cut | <= 7 s |
| barely move | shots whose first and last frame are almost the same | <= 10 % |
| **new picture every** | how often a genuinely different drawing appears (reframes of one drawing do not count) | <= 3.0 s |
| **same picture in a row** | cuts in a row back to the same drawing - above 4 reads as "a still bouncing left and right" | <= 4 |

Benchmarks measured 2 Dec 2026:
- Hulk episode (owner-accepted, `outputs/Comic/ep4/episode/renders/hd-v3/episode4-hd-v3-paced.mp4`): shot 1.6 s,
  new picture 2.6 s, run 4, 0 % frozen.
- Doom long video, first factory render (owner: "a still image bouncing slightly left right... bullshit"): shot 2.5 s
  but new picture 10.4 s and 7 shots in a row of one picture. Cut rate alone hides this - always read the picture
  numbers.

## 2. What the reference channels actually do (watched 2 Dec 2026)

- **Rover Explains, "The ENTIRE History Of DOCTOR DOOM"** (2.2M views): flat cartoon, cut-out characters on a set.
  A new set-up about every 3 s, each a different composition (wide set -> two-shot -> close-up). The characters act:
  expression, pose and gesture change from shot to shot. The camera is mostly still; the motion is the characters.
  Text only inside the world (a gravestone "WERNER VON DOOM 1886-1931"). No captions on screen.
- **Born in Lore, "What If You Were Born as Kratos?"** (1.5M views): flat cartoon, same pace (~2.5 s). Wide crowd ->
  close-up -> medium of one moment; the character's arms and pose change every shot. Short comic speech bubbles
  ("DESTROY MY ENEMIES!", "MY LIFE IS YOURS!"). No captions on screen.

So the reference look is: **many different set-ups, characters visibly doing things, every ~3 s.** A slow pan over a
painting is not it, however smooth.

## 3. Look at it in motion

Make a strip of one frame per second for a 15-20 s stretch in three places (start, middle, end) and read them:

```bash
ffmpeg -v error -ss 60 -t 16 -i <video> -vf "fps=1,scale=480:-1,tile=4x4" -frames:v 1 /tmp/strip.jpg
```

Check, and say which frame fails:
- every person whole: no head or face cut by the frame edge (owner rule: never crop faces);
- the picture matches the line spoken over it (right person, right object, right moment);
- consecutive shots look different (new drawing, or wide <-> close), never the same view drifting back and forth;
- motion you can see without comparing frames (owner rule: no subtle motion);
- long video: title and chapter cards only, no word captions, no slam-in words; Shorts: word captions on a red box,
  no yellow;
- one character looks the same in every picture (costume, mask on/off, scars per the story).

## 4. Verdict

Report in plain words to the owner: the numbers next to the reference, the frames that fail and why, and the one
change that would fix the biggest gap. If the gap is the number of drawings (new picture every > 3 s), say so: it is
the owner's picture budget (Platform settings), not something editing can hide.
