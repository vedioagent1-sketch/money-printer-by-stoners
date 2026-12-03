# Getting started

From a fresh computer to your first video in seven steps. Everything after the install happens in your browser, on
the dashboard's **My channel** page. The dashboard, setup and login share the Factory Floor style. The dashboard
defaults to Dark, and you can also select Light or System from the theme menu.

<p align="center"><img src="images/setup-walkthrough.gif" alt="The seven setup steps" width="90%"></p>

---

## 0 · Install

| | Linux | Mac | Windows |
|---|---|---|---|
| **You need first** | `sudo apt install python3 python3-venv ffmpeg build-essential` | `brew install python@3.12 ffmpeg` and `xcode-select --install` | Python 3.11+ from python.org (tick *Add python.exe to PATH*) and the Microsoft Visual C++ Redistributable (x64) |
| **Install** | `./install.sh` | double-click `Install.command` (first time: right-click → Open) | double-click `Install.bat` |

Get the code with `git clone https://github.com/vedioagent1-sketch/money-printer-by-stoners.git` (or GitHub's *Code → Download
ZIP*), then run the installer for your system. It installs the Python packages, downloads the free AI models,
voices and fonts (about 3 GB the first time; on Windows also FFmpeg), prints your **dashboard key** - copy it
somewhere safe - and opens **http://127.0.0.1:8765**. Lost the key? Run the installer with `--new-key`. Running it
again is always safe: finished downloads are kept.

<img src="images/login.png" alt="The login page" width="70%">

Paste the key and log in.

---

## 1 · Scan this computer

The factory checks memory, disk, video tools, voices and AI models, and tells you if anything is missing.

<img src="images/setup-1-scan.png" alt="Step 1: scan this computer" width="90%">

## 2 · Connect your tools

| Tool | What it does | How to connect |
|---|---|---|
| **Claude** | research, scripts, quality reviews (Claude **or** Codex is enough; both recommended) | press *Sign in to Claude*; a Claude login page opens |
| **Codex** | the same jobs - works alone, best together with Claude | press *Sign in to Codex*; uses your ChatGPT plan |
| **BrowserOS** | draws in your ChatGPT, uploads to your YouTube | install BrowserOS, press *Check BrowserOS*; *Open ChatGPT / YouTube in BrowserOS* to sign in there |
| **Your YouTube channel** | where videos go | paste the channel link or ID, press *Connect channel* |

Sign-ins happen on the services' own pages; the factory never sees a password.

<img src="images/setup-2-tools.png" alt="Step 2: connect your tools" width="90%">

## 3 · Your channel

Use the channel you connected, or describe it and press *Set up my channel →*. The factory suggests a series and a posting rhythm.

<img src="images/setup-3-channel.png" alt="Step 3: your channel" width="90%">

## 4 · Choose the style

**Comic story** - one subject's whole story in chapters, original painted illustrations, a moving camera, and a
Short for every chapter. See [the style](../work/comic/PLAYBOOK.md).

<img src="images/setup-4-style.png" alt="Step 4: choose the style" width="90%">

## 5 · How much and when

- **Long videos per week** (2 is a good start) - each makes ~10 Shorts.
- **Shorts per day** and the times they go out.
- **Pictures per video** - about **150** gives a new picture every ~3 seconds, like the reference channels.
- **Before posting** - *wait for my approval* (recommended) or *post automatically after every check*.

<img src="images/setup-5-amounts.png" alt="Step 5: how much and when" width="90%">

## 6 · Your first video

Type a topic - for example *The ENTIRE Story of Doctor Doom* - and press **Make my first video**. The card shows what
is happening, every production step, and buttons to **Stop**, **Continue** or **Make it again from the script**.
For animation-enabled comic stories, the factory checks a 20–30 second opening before drawing the rest. Use
**Open Factory Floor** to follow saved pictures and measured render progress. You can close the page while it works.

<img src="images/setup-6-first-video.png" alt="Step 6: the first video being made" width="90%">

If the quality check holds the video, the card lists exactly what it found and offers the fix (redraw the pictures
it names, or render again). When it passes, watch it right there and press **I watched it, it's good**.

## 7 · Go live

Check the summary and press **Go live**. My channel becomes your channel's home: what is being made, what waits
for you, what was posted. The full dashboard (Live work, Production pipeline, Release center, Repair center,
Platform settings) opens up.

<img src="images/dashboard-overview.png" alt="The full dashboard overview after setup" width="100%">

<img src="images/setup-7-go-live.png" alt="Step 7: review the settings before going live" width="90%">

## Factory Floor

Open **Live work → Factory Floor** to see saved pictures in the scene folder and progress reported by the render worker.

<img src="images/factory-floor.png" alt="Factory Floor showing saved picture thumbnails and reported render progress for an example episode" width="100%">

---

## Everyday controls

| You want to | Where |
|---|---|
| see saved pictures and measured render progress | **Live work → Factory Floor** |
| approve or reject a finished video | **Release center** |
| stop the step that is running | **My channel → Stop now**, or a video's **Repairs** |
| stop all posting at once | the red **Stop all publishing** button (top bar) |
| change budgets, simultaneous ChatGPT pictures, times, or approval | **Platform settings → YouTube** |
| order a one-off video | **Special orders → Comic story** |
| ask a question in plain words | **Assistant → Ask Claude** (needs Claude) |

The picture concurrency setting lives under **Platform settings → YouTube → Simultaneous ChatGPT pictures**.
It defaults to four and accepts one to five. Lower it if your ChatGPT account hits limits. The per-video picture allowance is separate.

<img src="images/platform-settings.png" alt="Platform settings with the simultaneous ChatGPT pictures control under YouTube" width="90%">

## Running it again later

| Linux | Mac | Windows |
|---|---|---|
| `./start.sh` | double-click `Start.command` | double-click `Start.bat` |

It opens the dashboard (starting it if needed). The engine that makes the videos is started from the dashboard:
*Start making it now* on My channel, or Engine & settings. Keep the computer awake while a video is being made.

## Which accounts do I need?

| Account | Needed? | What it does |
|---|---|---|
| **Claude** (Claude Code, signed in) | Claude **or** Codex - **both recommended** | research with web search, scripts, the visual quality review |
| **Codex** (comes with a ChatGPT plan) | Claude **or** Codex - **both recommended** | the same jobs; with both, they share the work and cover each other's usage limits |
| **ChatGPT** in BrowserOS | **required** - free works, **Plus recommended** | draws every picture. A free account has a small daily picture limit: the factory waits and carries on, so a 150-picture video can take days instead of hours |
| **YouTube** in BrowserOS | **required** to post | uploads happen in your signed-in browser |

**Best setup:** Claude + ChatGPT Plus (which also gives you Codex). **Cheapest that still works:** one of Claude or
Codex, plus a free ChatGPT account - slower pictures, same videos.

## Troubleshooting

- **A step says "waiting for free memory"** - another heavy program is running; it continues by itself.
- **Pictures stop with "ChatGPT picture limit"** - the factory waits and resumes; nothing is lost.
- **The dashboard asks something and nothing happens** - questions appear as a box on the page; look for it.
- **Tests:** `cd work/agency_management && ../comic_pipeline/.venv/bin/python -m pytest -q tests`

## After updating the factory

After your existing update process installs the code, reopen the dashboard and start the updated engine. If an engine
is already running, let its active stage finish before restarting it. Pulling a Git checkout updates the files on disk.
The running dashboard and engine load their own Python code at startup. Use **Make it again from the script** after
the updated dashboard and engine are running. It requeues the script and the stages that depend on it.
