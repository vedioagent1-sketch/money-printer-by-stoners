# How it is built

Money Printer is one local app: a **dashboard** you use in the browser, an **engine** that moves every video through
its production line, and **tools** that do the actual work (writing, drawing, voice, rendering, checks). Nothing runs
in the cloud except the accounts you sign in to.

```
                 you (browser)
                      │
        ┌─────────────▼─────────────┐
        │  Dashboard  :8765         │  dashboard.py · dashboard_web/ (HTML + JS, no build step)
        │  My channel · Factory Floor │  every question to you is an in-page dialog (core/ask.js)
        │  Release · Repair · ...   │
        └─────────────┬─────────────┘
                      │ start / pause / stop · orders · approvals · settings
        ┌─────────────▼─────────────┐
        │  Engine  (studio/)        │  runner.py ticks every minute; one state.json per video
        │  production lines in      │  pipeline.json; each stage runs as its own worker process
        │  pipeline.json            │  (studio/step.py) with a time limit and a memory cap
        └──┬──────────┬──────────┬──┘
           │          │          │
   ┌───────▼──┐ ┌─────▼─────┐ ┌──▼──────────────┐
   │ Claude   │ │ BrowserOS │ │ local tools      │
   │ research │ │ ChatGPT   │ │ voice (Kokoro)   │
   │ script   │ │ pictures  │ │ 2.5D motion      │
   │ review   │ │ YouTube   │ │ ffmpeg render    │
   └──────────┘ └───────────┘ │ measured review  │
                              └──────────────────┘
```

## The production line (comic story)

`pipeline.json → youtube_comic`, stages in `studio/stages_comic.py`:

| Stage | Needs | Output |
|---|---|---|
| research | AI (Claude, web) | `evidence.json` - facts, each from 2+ sources |
| script | AI | `script.json` (chapters) + `art_plan.json` (cast + one prompt per picture) |
| art | browser, local render, AI review | Animation-enabled jobs screen the opening before bulk art. Pictures are saved to `art/inbox/` and request receipts to `art/raw/`. Up to four ChatGPT tabs run by default, within the picture allowance. |
| animate | CPU | `art/layers/` - figure cut-outs and inpainted backgrounds |
| voice | CPU | `narration/` - Kokoro voice, word timings |
| render | CPU | `video.mp4` (16:9) and a separate subtitle file. Only chapter titles and short factual labels appear in the image. |
| review | AI | `creative_qc.json`, `review.json`, `reports/edit_measure.json` - pass at 80/100 |
| shorts | CPU, AI | One vertical job per chapter after the long export is reviewed. Each new Short gets its own reviewed export and word-by-word captions. |
| package · upload | browser | release check, then YouTube after your approval |

A stage that fails is retried; a quality hold is not - it waits for you. **Stop** writes a "stopped by the owner"
result and kills the worker tree; nothing restarts it until you choose Retry or Run again.

## Folders

```
work/agency_management/
  dashboard.py            the web server (localhost only), login with your owner key
  dashboard_web/          the dashboard: index.html, css/studio.css (the look), js/pages/*.js
  onboarding/             the seven setup steps (setup_flow.py), your channel profile (store.py)
  studio/                 the engine: runner, pipeline.json, stages, release checks, platform settings
  sections/               the departments: writing, facts, planning, pictures, voice, edit, review,
                          publish, platform, setup, ui, engine - each with its own quality gate (checks.py)
  tests/                  ~1,200 automated tests  (python -m pytest -q tests)
  install_assets.py       downloads the free models, voices and fonts
work/comic/
  PLAYBOOK.md             the comic story style
  lib/                    codex_image.py (pictures) · chatgpt_image.py (pictures while Codex is at its limit) ·
                          motion25d.py (2.5D camera) · longform.py (chapters,
                          narration) · ffrender.py (render) · judge.py (measured review) · gate.py
.claude/skills/judge-video/   how Claude judges a video against the reference channels
```

## Where your things live (never committed)

| What | Where |
|---|---|
| videos, pictures, reports | `outputs/` |
| your channel setup | `outputs/onboarding/` |
| posting, approval, budgets | `outputs/platforms.json` (edit on Platform settings) |
| YouTube channel id, local options | `work/agency_management/config.local.json` |
| dashboard key (only a scrypt verifier) | `work/agency_management/dashboard_owner.json` |
| Python, models, fonts | `work/comic_pipeline/` (made by the installer) |

A second copy on the same computer: set `FACTORY_DATA` (its own data folder) and `DASHBOARD_PORT` (its own port).

## Rules the code keeps

- Pictures only from your ChatGPT chat; each chat is deleted after its picture is saved.
- No paid APIs. Claude and ChatGPT are your own subscriptions.
- Nothing is uploaded except by the engine's upload stage, after the release check and your approval (or your
  automatic mode). The red button stops all publishing at once.
- Every render is measured against the reference pace; heads are never cropped; one ffmpeg may use at most 6 GB.
