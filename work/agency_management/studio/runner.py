"""The production loop. Every tick: find work, advance every video one step, write STATUS.md. Never blocks.

run_stage logic (one place, for every stage of every video):
  switch off -> skipped | retry time not reached -> wait | resource busy/missing -> waiting (no try used)
  -> start worker -> poll -> result:
       ok      -> outputs + check must pass -> done
       wait    -> waiting (no try used)        limit -> waiting until reset (no try used, all AI stages pause)
       skip    -> skipped                      error -> try used; retry after a pause with the error passed in;
                                                        after the last try: mechanic (optional), then failed
  A worker that runs past its timeout is killed (whole process tree). Time the PC spent asleep is not counted.
"""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

from . import legacy, migrate, pipeline as pl, platforms, resources, workers
from .runner_lock import exclusive_runner
from .state import Video, append_jsonl, create, now_iso, read_json, write_json


class Runner:
    def __init__(self, cfg, checks=None, now=None, clock=None, log=print):
        self.cfg = cfg
        self.checks = checks or {}
        self.now = now or dt.datetime.now
        self.clock = clock or time.time
        self.log = log
        self.pipes = pl.load(cfg.pipeline)
        legacy.bind(cfg)

    # ---------------- discovery ----------------
    def _days(self):
        today = self.now().date()
        return [today - dt.timedelta(days=k) for k in range(self.cfg.days_back, -2, -1)]   # yesterday, today, tomorrow

    def discover(self):
        cfg, units = self.cfg, []
        posted = {p.get('id') for p in (read_json(Path(cfg.tiktok_root) / 'posted.json', []) or [])}
        tomorrow = self.now().date() + dt.timedelta(days=1)
        if cfg.on('writer'):
            jobs = cfg.daily / str(tomorrow) / 'jobs'
            have = len(list(jobs.glob('*.json'))) if jobs.exists() else 0
            day_dir = cfg.daily / str(tomorrow) / '_day'
            if day_dir.exists() or (self.now().hour >= cfg.write_hour and have < self._day_count(tomorrow)):
                units.append(create(day_dir, 'day', self.pipes['day'], day=str(tomorrow)))
            # the dashboard's "Write today's videos now" (owner, 22 Nov): today's writing goes through the engine too,
            # so it has a state and shows on the board like the nightly run
            today = self.now().date()
            today_dir = cfg.daily / str(today) / '_day'
            asked = (read_json(cfg.studio_dir / 'write_request.json', {}) or {}).get('day') == str(today)
            if today_dir.exists() or asked:
                units.append(create(today_dir, 'day', self.pipes['day'], day=str(today)))
        later = []
        for d in self._days()[:2]:   # special Shorts of yesterday/today, first: they are time-sensitive
            for job in sorted((cfg.extra / str(d) / 'jobs').glob('*.json')):
                u = self._unit(cfg.extra / str(d) / job.stem, 'youtube', job, extra=True)
                try:
                    post = json.loads(job.read_text(encoding='utf-8-sig')).get('post', True)
                except Exception:
                    post = True
                # owner (21 Nov): a download-only special order never holds up the daily videos
                (units if post else later).append(u)
        tt = []
        # one copy per Short for every platform that makes copies (platforms.py); TikTok is the only one so far
        copies = [(n, p) for n, p in platforms.copies(cfg) if n not in cfg['switches'] or cfg.on(n)]
        for d in self._days():
            jobs = sorted((cfg.daily / str(d) / 'jobs').glob('*.json'), key=lambda p: (not p.stem.startswith('S'), p.name))
            for job in jobs:
                if not platforms.needs_main(cfg, job.stem.startswith('S')):
                    continue                     # YouTube switched off and no other platform needs this video
                units.append(self._unit(cfg.daily / str(d) / job.stem, 'youtube', job))
                if not job.stem.startswith('S') or '_DE' in job.stem or not self._has_copy_line(job):
                    continue
                for name, p in copies:
                    folder = platforms.copy_folder(cfg.tiktok_root, job.stem, p)
                    tt.append(self._unit(folder, name, None, src=str(job), posted=posted, copy=p['copy'],
                                         pipe=platforms.pipeline(name, p)))
        return units + tt + later

    @staticmethod
    def _has_copy_line(job):
        """False for a profile job whose profile makes no platform copies (comic_story_v1: YouTube only)."""
        from sections.setup import profile as creative
        try:
            spec = json.loads(Path(job).read_text(encoding='utf-8-sig'))
            return not creative.requested(spec) or creative.pipeline_for(spec, 'tiktok') is not None
        except (OSError, ValueError):
            return True

    def _day_count(self, day):
        """Jobs the writer owes for `day`: the active channel plan decides (channel_rules.py); 6 on the original channel."""
        from sections.platform.paths import add_import_paths
        add_import_paths()
        import channel_rules
        return channel_rules.day_plan(day.strftime('%Y%m%d'), day, data=self.cfg.root).count

    def _unit(self, folder, kind, job, posted=(), **info):
        v = Video(folder)
        if v.exists():
            return v
        m = self.cfg.get('pipelines') or {}                                      # e.g. youtube -> youtube_pro
        fmt = info.get('format')
        if job is not None and fmt is None:
            fmt = json.loads(Path(job).read_text(encoding='utf-8-sig')).get('format')
        name = info.pop('pipe', None)
        if name == 'tiktok_pro' or name not in self.pipes:      # the language copy keeps the configured TikTok pipeline
            name = None
        pipe = self.pipes[name or m.get(f'{kind}_{fmt}', m.get(kind, kind))]  # youtube_long can differ from Shorts
        # Phase 8: a job that explicitly asks for a versioned creative profile gets that profile's pipeline (its copies
        # too); everything else keeps the configured legacy pipeline. Never inferred from the subject or title.
        from sections.setup import profile as creative
        src_spec = None
        src_path = job if job is not None else info.get('src')
        if src_path and Path(src_path).exists():
            src_spec = json.loads(Path(src_path).read_text(encoding='utf-8-sig'))
        v2 = creative.pipeline_for(src_spec, 'youtube' if kind == 'youtube' else 'tiktok')
        if v2:
            pipe = self.pipes[v2]
        if job is not None:
            spec = json.loads(Path(job).read_text(encoding='utf-8-sig'))
            info.update(job=str(job), format=spec.get('format'), title=spec.get('title', '')[:100])
        else:
            tj = Path(self.cfg.tiktok_root) / 'jobs' / f'{Path(folder).name}.json'
            info.update(format='short', **({'job': str(tj)} if tj.exists() else {}))
        v = create(folder, kind, pipe, **info)
        if v2:   # immutable profile snapshot next to the locked pipeline (creative_profile.json)
            creative.write_snapshot(folder, src_spec, 'en' if kind == 'youtube' else str(src_spec.get('copy_lang') or 'de'),
                                    self._creative_prefs())
            return v
        old = migrate.infer(folder, kind, pipe, posted)      # the old factory may have done part of it already
        if any(s['status'] != 'pending' for s in old.values()):
            v.update(lambda st: st.update(stages=old, note='took over from the old factory'))
        return v

    def _creative_prefs(self):
        """The active channel's saved voice + style choice (Phase 8.10), or None when none is saved."""
        try:
            from onboarding import service
            from onboarding.store import Store
            from sections.setup import presets
            store = Store(self.cfg.root)
            key = service.active(store)
            prefs = presets.current(store.channel_dir(key)) if key else None
        except Exception as e:                      # a broken prefs file must not stop the engine: say so, use none
            self.log(f'! creative preferences unreadable: {type(e).__name__}: {e}')
            return None
        return prefs if prefs and int(prefs.get('version', 0)) > 0 else None

    def existing(self):
        """Videos that already have a state.json (read-only: `status` must not create anything)."""
        found = [p.parent for g in ('Daily/*/_day/state.json', 'Extra/*/*/state.json', 'Daily/*/*/state.json')
                 for p in sorted(self.cfg.root.glob(g))]
        found += sorted(p.parent for p in Path(self.cfg.tiktok_root).glob('*/state.json'))
        return [Video(f) for f in dict.fromkeys(found)]

    # ---------------- one tick ----------------
    def tick(self):
        units = self.discover()
        busy = {}
        for v in units:          # running workers hold their resources first
            st = v.load()
            for s in st['pipeline']:
                if st['stages'].get(s['id'], {}).get('status') == 'running':
                    for r in s.get('needs', []):
                        busy[r] = v.id
        # pass 1: collect finished workers first, so a freed CPU goes to the FIRST waiting video in line, not to whichever
        # video happens to come after the finished one (20 Nov shadow: Short 1 waited 4 h behind later videos)
        running = [v for v in units if any(s.get('status') == 'running' for s in v.load()['stages'].values())]
        for v in running + units:
            try:
                self.advance(v, busy)
            except Exception as e:   # one broken video must not stop the others
                self.log(f'! {v.id}: {type(e).__name__}: {e}')
                append_jsonl(self.cfg.studio_dir / 'runner_errors.jsonl', {'video': v.id, 'error': f'{type(e).__name__}: {e}'[:500]})
        self.board(units)
        return units

    def advance(self, v, busy):
        for _ in range(len(v.load()['pipeline']) + 1):     # inline stages may finish several steps in one tick
            st = v.load()
            kind, stage = pl.next_step(st)
            if kind == 'done':
                if st['status'] != 'done':
                    v.update(lambda s: s.update(status='done', finished=now_iso()))
                return
            if kind == 'failed':
                if st['status'] != 'failed':
                    v.update(lambda s: s.update(status='failed'))
                return
            sid, cur = stage['id'], st['stages'][stage['id']]
            if cur['status'] == 'running':
                if not self.poll(v, stage, busy):
                    return
                continue      # finished: go straight on with this video's next stage (it keeps the CPU it had)
            if not self.cfg.on(stage.get('switch')):
                self._finish(v, stage, 'skipped', note=f"switched off ({stage.get('switch')})")
                continue
            if cur.get('retry_at') and dt.datetime.fromisoformat(cur['retry_at']) > self.now():
                return self._wait(v, stage, cur.get('wait_reason') or f"next try at {cur['retry_at'][11:16]}")
            if (self.cfg.studio_dir / PAUSE_FILE).exists():       # owner's pause: running work finishes, nothing new starts
                return self._wait(v, stage, PAUSED_REASON)
            held = [f'{r} busy ({busy[r]})' for r in stage.get('needs', []) if r in busy]
            reasons = held or [x for x in (resources.check(r, self.cfg, self.checks) for r in stage.get('needs', [])) if x]
            if reasons:
                return self._wait(v, stage, '; '.join(reasons))
            if stage.get('inline'):
                self._handle(v, stage, workers.run_step(self.cfg, v, stage, cur.get('last_error')))
                continue
            pid = workers.start(self.cfg, v, stage, cur.get('last_error'))
            for r in stage.get('needs', []):
                busy[r] = v.id
            if 'cpu' in stage.get('needs', []):      # other runners (the practice run) see this and leave the CPU alone
                (self.cfg.studio_dir / 'cpu_busy.lock').write_text(str(pid))
            t = self.clock()
            v.set_stage(sid, status='running', pid=pid, started=now_iso(), last_tick=t, active_s=0, wait_reason=None, retry_at=None)
            v.update(lambda s: s.update(status='running'))
            self.log(f'> {v.id} {sid} (try {cur.get("attempts", 0) + 1}, pid {pid})')
            return

    def poll(self, v, stage, busy):
        sid = stage['id']
        cur = v.stage(sid)
        t = self.clock()
        gap = t - cur.get('last_tick', t)
        # PC sleep: a gap much longer than a tick is time the PC was asleep, not work (19 Nov: standby "hung" a render)
        active = cur.get('active_s', 0) + min(max(gap, 0), 3 * self.cfg.tick_seconds)
        pid = cur.get('pid')
        res = workers.read_result(v, sid)
        if res is None and workers.finished(pid):
            time.sleep(.3)
            res = workers.read_result(v, sid) or {'error': 'worker stopped without a result (crash, kill or PC restart)'}
        if res is None and active > pl.timeout_s(stage, v.load().get('format')):
            workers.kill(pid)
            res = {'error': f'killed after {active / 60:.0f} min of work (hung)'}
        if res is None:
            v.set_stage(sid, last_tick=t, active_s=round(active, 1))
            for r in stage.get('needs', []):
                busy[r] = v.id
            return False
        workers.PROCS.pop(pid, None)
        lock = self.cfg.studio_dir / 'cpu_busy.lock'
        if 'cpu' in stage.get('needs', []) and lock.exists() and lock.read_text().strip() == str(pid):
            lock.unlink(missing_ok=True)
        v.set_stage(sid, active_s=round(active, 1), pid=None)
        for r in stage.get('needs', []):
            busy.pop(r, None) if busy.get(r) == v.id else None
        self._handle(v, stage, res)
        return True

    # ---------------- results ----------------
    def _handle(self, v, stage, res):
        sid = stage['id']
        if res.get('ok'):
            ok, err = self._check(v, stage)
            if ok:
                return self._finish(v, stage, 'done', note=res.get('note'))
            checks = v.load().get('section_checks', {}) if stage.get('section') else {}
            issues = [problem for gates in checks.values()
                      for problem in gates.get(sid, {}).get('problems', [])]
            if any(problem['severity'] == 'wait' for problem in issues):
                res = {'wait': err}
            else:
                res = {'error': err, 'from_gate': True,
                       'final': any(problem['severity'] == 'hold' for problem in issues)}
        if 'wait' in res:
            return self._wait(v, stage, res['wait'], retry_in=max(1, self.cfg.tick_seconds // 2))
        if 'skip' in res:
            return self._finish(v, stage, 'skipped', note=res['skip'])
        if 'limit' in res:
            until = res.get('limit') or (self.now() + dt.timedelta(minutes=self.cfg.limit_wait_minutes)).isoformat(timespec='minutes')
            write_json(self.cfg.studio_dir / 'limits.json', {'host': res.get('host'), 'until': until, 'error': res.get('error', '')[:300]})
            v.set_stage(sid, status='waiting', retry_at=until, wait_reason=f"{res.get('host')} usage limit until {until[:16].replace('T', ' ')}")
            v.update(lambda s: s.update(status='waiting'))
            self.log(f'~ {v.id} {sid}: usage limit until {until}')
            return
        err = res.get('error') or 'unknown error'
        if stage.get('section') and res.get('final') and not res.get('from_gate') and not res.get('stopped'):
            from sections.base import CheckResult, Problem
            self._record_gate(v, stage, [CheckResult(stage['section'], (
                Problem('hold', err, 'Correct the reported issue before retrying this section.'),))])
        cur = v.stage(sid)
        attempts = cur.get('attempts', 0) + 1
        hist = (cur.get('history') or [])[-5:] + [{'at': now_iso(), 'error': err[:400]}]
        retries = 0 if res.get('final') else stage.get('retries', 0)     # a quality hold is not retried blindly
        if attempts <= retries:
            at = self.now() + dt.timedelta(minutes=self.cfg.retry_backoff_minutes * attempts)
            v.set_stage(sid, status='pending', attempts=attempts, error=err[:2000], last_error=err[:2000], history=hist,
                        retry_at=at.isoformat(timespec='seconds'), wait_reason=f'try {attempts} failed; next try at {at:%H:%M}')
            self.log(f'x {v.id} {sid} try {attempts} failed: {err.splitlines()[0][:160]}')
            return
        if self.cfg.on('mechanic') and not cur.get('mechanic') and not res.get('final'):
            from . import mechanic
            note = mechanic.advise(self.cfg, v, stage, err)
            v.set_stage(sid, status='pending', attempts=attempts, mechanic=True, error=err[:2000], history=hist,
                        last_error=err[:1500] + '\n\nMechanic notes:\n' + note[:800])
            return
        v.set_stage(sid, status='failed', attempts=attempts, error=err[:2000], history=hist, ended=now_iso())
        v.update(lambda s: s.update(status='failed'))
        self._report(v, stage, 'failed', err)
        self.log(f'X {v.id} {sid} FAILED after {attempts} tries: {err.splitlines()[0][:160]}')

    def _record_gate(self, v, stage, results):
        def update(state):
            section_checks = state.setdefault('section_checks', {})
            for result in results:
                section_checks.setdefault(result.section, {})[stage['id']] = result.as_dict()
        v.update(update)

    def _check(self, v, stage):
        from sections.base import CheckContext, CheckResult, Problem, evaluate

        outputs = tuple(stage.get('outputs', ()))
        missing = [name for name in outputs if not (v.dir / name).exists()]
        section = stage.get('section')
        if not section:
            if missing:
                return False, f'missing outputs: {missing}'
            if stage.get('check'):  # Older saved pipelines and custom stages.
                from .stages import Ctx
                return workers.resolve(stage['check'])(Ctx(self.cfg, v, stage))
            return True, ''

        ctx = CheckContext(v.dir, stage['id'], outputs)
        if missing:
            issues = tuple(Problem('error', f'{name} is missing', f'Rerun the {section} step to write {name}.')
                           for name in missing)
            results = [CheckResult(section, issues)]
        else:
            probe_problem = self._probe_media(v.dir) if section == 'edit' and 'video.mp4' in outputs else None
            results = [CheckResult(section, (probe_problem,))] if probe_problem else [evaluate(section, ctx)]
            if section == 'edit' and stage['id'] == 'render' and results[0].ok:
                from sections.review.checks import technical
                results.append(technical(ctx))
        self._record_gate(v, stage, results)
        errors = [f'{result.section}: {problem.what}. {problem.fix_hint}'
                  for result in results for problem in result.problems if problem.severity != 'warning']
        return not errors, ' '.join(errors)

    @staticmethod
    def _probe_media(folder):
        """Worker side of the edit gate: after FFmpeg finished, measure the fresh MP4 and save media_probe.json, which
        the (process-free) edit gate then checks against the file's hash. None when the probe was written."""
        import subprocess
        from sections.base import Problem
        from sections.edit.run import refresh_media_probe

        try:
            refresh_media_probe(folder)            # removes an older render's probe first
        except FileNotFoundError:
            if not (folder / 'video.mp4').is_file():
                return Problem('error', 'The rendered MP4 is missing', 'Render the video again.')
            return Problem('wait', 'FFprobe could not be started',
                           'Install FFmpeg with FFprobe or correct its path in local settings.')
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return Problem('error', f'FFprobe cannot read video.mp4 ({str(exc)[:120]})',
                           'Render a fresh MP4 and verify the encoder completed.')
        return None

    def _wait(self, v, stage, reason, retry_in=None):
        kw = {'status': 'waiting', 'wait_reason': reason[:300]}
        if retry_in:
            kw['retry_at'] = (self.now() + dt.timedelta(seconds=retry_in)).isoformat(timespec='seconds')
        cur = v.stage(stage['id'])
        if cur.get('status') != 'waiting' or cur.get('wait_reason') != kw['wait_reason'] or retry_in:
            v.set_stage(stage['id'], **kw)
        if v.load()['status'] != 'waiting':
            v.update(lambda s: s.update(status='waiting'))

    def _finish(self, v, stage, status, note=None):
        v.set_stage(stage['id'], status=status, note=(note or '')[:500], ended=now_iso(), error=None, retry_at=None, wait_reason=None)
        v.update(lambda s: s.update(status='pending'))
        self._report(v, stage, status, note)
        self.log(f'v {v.id} {stage["id"]} {status}{": " + note[:120] if note else ""}')

    def _report(self, v, stage, status, note):
        cur = v.stage(stage['id'])
        lines = [f"# {v.id} - {stage['id']}", '', f'status: {status}', f"attempts: {cur.get('attempts', 0)}",
                 f"time worked: {cur.get('active_s', 0) / 60:.1f} min", f"needs: {', '.join(stage.get('needs', [])) or '-'}",
                 f"outputs: {', '.join(stage.get('outputs', [])) or '-'}"]
        if note:
            lines += ['', '## ' + ('Error' if status == 'failed' else 'Note'), str(note)[:2000]]
        for h in cur.get('history') or []:
            lines.append(f"- {h['at']}: {h['error'][:200]}")
        if status == 'failed':
            lines += ['', f'Fix the cause, then: `python -m studio retry {v.id}`']
        v.report(stage['id'], '\n'.join(lines) + '\n')

    # ---------------- status board ----------------
    def board(self, units):
        rows = {'failed': [], 'running': [], 'waiting': [], 'pending': [], 'done': []}
        for v in units:
            st = v.load()
            kind, stage = pl.next_step(st)
            line = f"- {v.id}: {pl.summary(st)}"
            if kind == 'failed':
                err = (st['stages'][stage['id']].get('error') or '').splitlines()[:1]
                rows['failed'].append(f"{line}\n  - **{stage['id']}** failed: {err[0][:160] if err else ''} - see {v.dir.name}/reports/{stage['id']}.md, "
                                      f"then `python -m studio retry {v.id}`")
            elif kind == 'done':
                rows['done'].append(line)
            else:
                cur = st['stages'][stage['id']]
                s = cur.get('status')
                if s == 'running':
                    rows['running'].append(f"{line} ({stage['id']} for {cur.get('active_s', 0) / 60:.0f} min)")
                elif s == 'waiting' or cur.get('wait_reason'):
                    rows['waiting'].append(f"{line} ({stage['id']}: {cur.get('wait_reason')})")
                else:
                    rows['pending'].append(line)
        usage = self.usage_today()
        lim = read_json(self.cfg.studio_dir / 'limits.json')
        switches = ', '.join(k + '=' + ('on' if self.cfg.on(k) else 'off') for k in self.cfg['switches'])
        out = [f'# Studio status ({self.now():%Y-%m-%d %H:%M})', '', f'switches: {switches}',
               f'platforms: {platforms.summary(self.cfg)}', '']
        for title, key in (('Failed - needs a look', 'failed'), ('Working now', 'running'), ('Waiting', 'waiting'),
                           ('Queued', 'pending'), ('Finished', 'done')):
            out += [f'## {title} ({len(rows[key])})'] + (rows[key] or ['- nothing']) + ['']
        out += ['## AI calls today'] + ([f'- {k}: {n}' for k, n in sorted(usage.items())] or ['- none'])
        if lim and lim.get('until', '') > self.now().isoformat():
            out.append(f"- usage limit: {lim.get('host')} until {lim['until'][:16]}")
        (self.cfg.root / 'STATUS.md').write_text('\n'.join(out) + '\n', encoding='utf-8')

    def usage_today(self):
        f = self.cfg.studio_dir / 'usage.jsonl'
        today, n = self.now().date().isoformat(), {}
        if f.exists():
            for line in f.read_text(encoding='utf-8').splitlines():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get('at', '').startswith(today):
                    k = f"{r.get('host')} {r.get('model') or ''}".strip()
                    n[k] = n.get(k, 0) + 1
        return n

    # ---------------- loop ----------------
    def loop(self, once=False):
        with exclusive_runner(self.cfg.studio_dir):
            self._run_with_lock(once)

    def _run_with_lock(self, once):
        # Keep the status file for the dashboard and for detecting a running older installation.
        lock = self.cfg.studio_dir / 'runner.lock'
        try:
            previous_pid = lock.read_text().strip()
        except FileNotFoundError:
            previous_pid = ''
        pid = str(os.getpid())
        if previous_pid != pid and resources.pid_alive(previous_pid):
            raise SystemExit(f'another studio runner is active (pid {previous_pid})')
        lock.write_text(pid)
        if sys.platform == 'win32' and not once:   # keep the PC awake while it works (like a video player)
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
        try:
            while True:
                self.tick()
                (self.cfg.studio_dir / HEARTBEAT_FILE).write_text(now_iso())     # the dashboard shows the last tick
                if self.cfg.get('legacy_chores'):
                    from sections.engine.chores import daily_report, dashboard_tick
                    for task in (daily_report, dashboard_tick):
                        try:
                            task(self.cfg)
                        except Exception as e:
                            self.log(f'! {task.__name__}: {e}')
                if once:
                    return
                time.sleep(self.cfg.tick_seconds)
        finally:
            lock.unlink(missing_ok=True)


def retry(cfg, ref):
    """Reset the failed (or waiting) stage of a video so the runner tries it again with fresh tries."""
    found = [p.parent for g in ('Daily/*/*/state.json', 'Extra/*/*/state.json') for p in cfg.root.glob(g)]
    found += [p.parent for p in Path(cfg.tiktok_root).glob('*/state.json')]
    hits = [f for f in found if f.name == ref or f.name == f'_day' and ref == f'day-{f.parent.name}']
    hits = hits or [f for f in found if ref in f.name]
    if len(hits) != 1:
        raise SystemExit(f'"{ref}" matches {len(hits)} videos: {[h.name for h in hits][:8]}')
    v = Video(hits[0])
    reset_for_retry(v)
    from . import interventions
    interventions.record(v.dir, 'retry', 'python -m studio retry', by='operator (command line)')
    return v


POSTING_STAGES = ('upload', 'schedule')
PAUSE_FILE = 'ENGINE_PAUSED'
HEARTBEAT_FILE = 'runner_heartbeat'
PAUSED_REASON = 'engine paused by the owner - running work finishes, nothing new starts'


def stop_running(v, by='owner'):
    """Stop the video's running step now (owner's Stop button): its worker and everything it started are killed and
    the step is recorded as stopped - no automatic retry; the owner decides what runs next (Retry or Run again).
    Returns the stopped stage ids."""
    st = v.load()
    stopped = []
    for sid, cur in (st.get('stages') or {}).items():
        if cur.get('status') == 'running':
            workers.write_result(v, sid, {'error': f'stopped by the {by}', 'final': True, 'stopped': True})
            if cur.get('pid'):
                workers.kill(cur['pid'])
            stopped.append(sid)
    if not stopped:
        raise RepairRefused('nothing of this video is running')
    return stopped


class RepairRefused(RuntimeError):
    """A repair cannot run now (stage running, video posted or its upload outcome unknown, unknown stage)."""


def reset_for_retry(v):
    """The failed or waiting stages get fresh tries (what `python -m studio retry` does). Returns the reset ids."""
    reset = []

    def fn(st):
        for s in st['pipeline']:
            cur = st['stages'][s['id']]
            if cur['status'] in ('failed', 'waiting') or (cur['status'] == 'pending' and cur.get('retry_at')):
                cur.update(status='pending', attempts=0, retry_at=None, wait_reason=None, mechanic=False)
                reset.append(s['id'])
        st['status'] = 'pending'
    v.update(fn)
    return reset


def rerun_from(v, stage_id):
    """Run one finished stage again, and every stage after it (their results depend on it): e.g. 'render' for a fresh
    export with new technical QC, 'review' for a fresh visual review. The new export has a new fingerprint, so every
    approval of the old one stops counting by itself. Refused while a stage runs, and for a video that was posted or
    whose upload outcome is unknown (studio/release.py). Returns the ids that will run again."""
    from . import release
    st = v.load()
    ids = [s['id'] for s in st.get('pipeline', [])]
    if stage_id not in ids or stage_id in POSTING_STAGES:
        raise RepairRefused(f'"{stage_id}" is not a stage of this video that can be run again')
    if any(st['stages'].get(i, {}).get('status') == 'running' for i in ids):
        raise RepairRefused('a stage of this video is running now - wait until it ends')
    rec = release.load(v.dir)
    if (v.dir / 'published.json').exists() or (v.dir / 'tiktok.json').exists() or rec.get('state') in release.SETTLED:
        raise RepairRefused('this video was already posted - it is never sent again (approve a replacement instead)')
    if rec.get('state') == 'unknown':
        raise RepairRefused('the last upload outcome is unknown - reconcile it in the release center first')
    again = ids[ids.index(stage_id):]

    def fn(cur):
        for i in again:
            cur['stages'].setdefault(i, {}).update(status='pending', attempts=0, retry_at=None, wait_reason=None, error=None,
                                    mechanic=False, note=None, ended=None)
        cur['status'] = 'pending'
    v.update(fn)
    return again
