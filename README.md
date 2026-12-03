<p align="center">
  <img src="docs/images/banner.svg" alt="Money Printer by Stoners" width="100%">
</p>

<p align="center">
  <b>A faceless YouTube studio that runs on your own computer.</b><br>
  You type a topic. It researches, writes, draws, voices, edits and checks a full comic-story video<br>
  and a Short for every chapter - then waits for your OK before anything goes public.
</p>

<p align="center">
  <a href="docs/GUIDE.md"><b>Get started →</b></a> &nbsp;·&nbsp;
  <a href="docs/ARCHITECTURE.md">How it is built</a> &nbsp;·&nbsp;
  <a href="work/comic/PLAYBOOK.md">The style</a>
</p>

---

## What it makes

Two long videos a week in the style of channels like *Rover Explains* and *Born in Lore* - one subject's whole story
told in chapters - and every chapter cut into its own vertical Short. About **150 original illustrations** per video,
a new setup about every three seconds, selected character-action clips when enabled, and a natural narrator.
Long videos use chapter cards and occasional factual labels. Shorts use a vertical layout and word-by-word captions,
and each Short gets its own creative review.

<p align="center"><img src="docs/images/pipeline.svg" alt="How one video is made: topic, research, script, opening screen, pictures and motion, voice, long render and review, Shorts and review, YouTube" width="100%"></p>

## Dashboard

<p align="center"><img src="docs/images/dashboard-overview.png" alt="The dashboard overview in the Factory Floor visual style" width="100%"></p>

### Factory Floor

<p align="center"><img src="docs/images/factory-floor.png" alt="Factory Floor with saved artwork, a scene folder, and render progress reported by the worker" width="100%"></p>

**Live work → Factory Floor** shows saved pictures and the active render. Progress appears when the worker reports it.

## Set up in minutes

```bash
git clone https://github.com/vedioagent1-sketch/money-printer-by-stoners.git
cd money-printer-by-stoners
./install.sh
```

| | Linux | Mac | Windows |
|---|---|---|---|
| **Install** (once) | `./install.sh` | double-click `Install.command` | double-click `Install.bat` |
| **Start** (each time) | `./start.sh` | double-click `Start.command` | double-click `Start.bat` |

The installer sets everything up, shows your **dashboard key** once (keep it) and opens the dashboard. The **My
channel** page then walks you through seven steps - scan, connect your tools, your channel, the style, how much and
when, a first video you watch, go live. The full walkthrough is in **[docs/GUIDE.md](docs/GUIDE.md)**.

## You stay in control

| | |
|---|---|
| **Approve or automatic** | Every video waits for your approval - or, if you choose, posts by itself after passing every check. |
| **A real quality gate** | Each video is measured (cuts, new-picture rate, frozen shots) and reviewed; under 80/100 it is held and shows you why. |
| **Stop anything** | Stop the running step, remake a video from the script, or stop all publishing with one red button. |
| **Your accounts, your machine** | Claude or Codex writes, your ChatGPT draws, BrowserOS posts. No paid APIs, no passwords stored. |

## What you need

- **Linux, macOS or Windows**, Python 3.11+, FFmpeg (Windows: downloaded for you), about 10 GB free disk and 16 GB RAM
- **Claude and/or Codex** - research, scripts and reviews. **One is enough; both is recommended** (they share the work and cover each other's limits)
- **ChatGPT** in **BrowserOS** - every picture is drawn in your own chat. **Free works** (slower: a daily picture limit, the factory waits and continues); **Plus is recommended**
- **A YouTube channel**, signed in inside BrowserOS - uploads happen there

## Folder map

```
install.sh · start.sh        Linux (and Mac in a terminal): install once, then start
Install.command · Start.command   Mac: double-click
Install.bat · Start.bat      Windows: double-click
work/agency_management/     the app: engine (studio/), dashboard (dashboard_web/), setup flow (onboarding/), tests/
work/comic/                 the comic-story style: PLAYBOOK.md and its tools (lib/)
docs/                       this guide, the architecture, images
```

Your videos, settings and keys stay in `outputs/` and `*.local.json` on your computer - they are never committed.

<p align="center"><sub>Money Printer by Stoners · made to be left running</sub></p>
