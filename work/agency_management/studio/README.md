# studio - the factory as a declared pipeline

The declared engine runs the factory. Section contracts and gates live in `../sections`.

## What changed for the code (nothing changes on YouTube or TikTok)
- **One `state.json` per video** (in its folder): every stage's status, tries, errors, times, retry time, wait reason.
  It replaces `FAILED`, `render.lock`, `.writer_lock`, published.json-as-signal and counting lines in `Factory_Log.jsonl`.
- **`pipeline.json`** declares the stages, what they need (cpu, browser, phone, ai), their outputs, check, tries and timeout.
  - YouTube: `voice -> render -> package -> upload`
  - German TikTok: `translate -> voice -> render -> package -> schedule`
  - Night writer: `write` (tomorrow, from 20:00)
- **One `run_stage` logic** for all of them (`runner.py`), instead of four copies in `render_tick`, `publish_due`,
  `tiktok_tick`, `writer_tick`.
- **Waiting is not failing.** Phone unplugged, browser not running, CPU busy, usage limit: the stage waits and never
  uses up a try. A usage limit ("try again at Nov 20th, 2026 4:25 AM") pauses every AI stage until the reset.
- **Retries pass the last error back in** (the German translator's prompt gets it).
- **Timeouts count only working time**: hours the PC slept are not counted (19 Nov "killed after 60 min").
  A real hang is killed with `kill_tree` (the whole tree, ffmpeg too).
- **Restart-safe**: the worker's pid is in state.json; a restarted runner waits for it instead of starting it twice.
- **Never twice**: upload is skipped if `published.json` exists (the uploader also checks Studio); TikTok if `tiktok.json`
  or posted.json has it. Folders the old factory already finished are taken over, not redone.
- **Reports**: `STATUS.md` in the output root; `reports/<stage>.md` (+ `.log`) in every video folder.
- **Usage log**: every claude/codex call is written to `_studio/usage.jsonl` (host, model, effort, ok, time, limit).
- **Mechanic** (off by default): after the last try one Haiku call writes `reports/mechanic-<stage>.md` with the likely
  cause and fix. It edits nothing.

## Commands (run in `work/agency_management`)
```
python -m studio status  [--config studio/shadow.json]
python -m studio run     [--once] [--config ...]
python -m studio retry S20261120_3
python -m studio order "<topic>" 2 [--no-post]
python -m studio clean   [--yes]      # dry run unless --yes
python -m studio migrate [--write]    # dry run unless --write (owner's OK: writes into live folders)
python -m pytest tests -q
```

## Configs
- `studio.json` - production (not running yet).
- `shadow.json` - works in `outputs/Shadow`, never uploads or posts, never writes the live log, and waits while the
  old factory renders (`foreign_locks`), so it can't slow down live posting.

## Files
| file | job |
|---|---|
| `pipeline.json` | the stages |
| `state.py` | state.json (atomic writes) |
| `pipeline.py` | load/validate pipeline, `next_step()` |
| `runner.py` | the loop: discovery, run_stage logic, timeouts, STATUS.md, retry |
| `workers.py` | worker processes (`python -m studio.step`), results, kill |
| `stages.py` | the steps, each wrapping an old function |
| `legacy.py` | imports the old modules and points their folders/log at the configured root; usage log |
| `limits.py` | LimitError + reset-time parser (Codex and Claude formats) |
| `resources.py` | Wait, phone/browser/cpu/ai checks, "this error means wait" patterns |
| `migrate.py` | old files -> stage statuses |
| `mechanic.py` | optional advice-only repair notes |

## Not done yet (next sessions, each A/B-checked on shadow videos first)
- Switch-over stage by stage (render+QC, then upload, then TikTok, then writer) - needs the owner's OK.
- Dashboard reading state.json / STATUS.md (dashboard.py is live code).
- Quality stages: beat sheet, motion cards, research + fact-check, AI visual QC, SFX, retro lessons.
- Splitting `render` into footage / edit / qc needs a small change in make_video.py (live code).
