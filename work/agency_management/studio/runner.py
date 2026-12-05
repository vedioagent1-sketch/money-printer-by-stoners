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
import re
import sys
import time
from pathlib import Path

from . import legacy, migrate, pipeline as pl, platforms, resources, workers
from .runner_lock import exclusive_runner
from .state import Video, append_jsonl, create, now_iso, read_json, write_json


class Runner:
    def __init__(self, cfg, checks=None, now=None, clock=None, log=None):
        self.cfg = cfg
        self.checks = checks or {}
        self.now = now or dt.datetime.now
        self.clock = clock or time.time
        self.log = log or self._engine_log
        self._quarantined = {}
        self.pipes = pl.load(cfg.pipeline)
        legacy.bind(cfg)

    def _engine_log(self, line):
        """The engine's own decisions (tries, waits, limits, repairs), printed at once (a file buffer kept them from
        the log) and kept in _studio/engine_events.jsonl with the video id, so the dashboard can show them."""
        print(f'{self.now():%Y-%m-%d %H:%M:%S} {line}', flush=True)
        m = re.match(r'^\S+ ([A-Z]\d{8}_\d+)\b', str(line))
        try:
            with (self.cfg.studio_dir / ENGINE_EVENTS).open('a', encoding='utf-8') as f:
                f.write(json.dumps({'at': self.now().isoformat(timespec='seconds'), 'video': m[1] if m else '',
                                    'text': str(line)[:400]}) + '\n')
        except OSError:
            pass

    # ---------------- discovery ----------------
    def _days(self):
        today = self.now().date()
        return [today - dt.timedelta(days=k) for k in range(self.cfg.days_back, -2, -1)]   # yesterday, today, tomorrow

    def _bad_record(self, path, exc):
        """Leave the original file intact for repair; suppress repeat diagnostics for the same revision."""
        path = Path(path)
        try:
            st = path.stat()
            revision = (st.st_mtime_ns, st.st_size)
        except OSError:
            revision = None
        reason = f'{type(exc).__name__}: {exc}'[:300]
        if self._quarantined.get(path) == (revision, reason):
            return
        if len(self._quarantined) >= 1024:
            self._quarantined.pop(next(iter(self._quarantined)))
        self._quarantined[path] = revision, reason
        ref = path.relative_to(self.cfg.root).as_posix() if path.is_relative_to(self.cfg.root) else path.name
        self.log(f'! ignored record {ref}: {reason}')
        try:
            append_jsonl(self.cfg.studio_dir / 'runner_errors.jsonl',
                         {'record': ref, 'error': reason, 'kind': 'invalid_record'})
        except OSError as err:
            self.log(f'! could not record engine diagnostic: {err}')

    def _record(self, path, expected, *, missing=None):
        try:
            data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            if missing is not None:
                return missing
            raise
        if not isinstance(data, expected):
            raise ValueError(f'expected a {expected.__name__} record')
        return data

    def _state(self, v):
        try:
            st = self._record(v.path, dict)
            pipe = st.get('pipeline')
            stages = st.get('stages')
            if not isinstance(pipe, list) or not isinstance(stages, dict) or 'status' not in st:
                raise ValueError('missing or invalid pipeline, stages or status')
            ids = set()
            for step in pipe:
                if not isinstance(step, dict) or not isinstance(step.get('id'), str):
                    raise ValueError('invalid pipeline stage')
                sid = step['id']
                cur = stages.get(sid)
                if sid in ids or not isinstance(cur, dict) or cur.get('status') not in (
                        'pending', 'running', 'waiting', 'done', 'failed', 'skipped'):
                    raise ValueError('duplicate stage or invalid stage record')
                if not isinstance(step.get('needs', []), list) or any(not isinstance(r, str) for r in step.get('needs', [])):
                    raise ValueError('invalid stage resource list')
                active_s = cur.get('active_s', 0)
                if not isinstance(active_s, (int, float)):
                    raise ValueError('invalid stage duration')
                ids.add(sid)
            if any(sid not in ids and isinstance(cur, dict) and cur.get('status') == 'running'
                   for sid, cur in stages.items()):
                raise ValueError('running stage is missing from the locked pipeline')
            return st
        except (OSError, ValueError) as exc:
            self._bad_record(v.path, exc)
            return None

    def discover(self):
        cfg, units = self.cfg, []
        posted_path = Path(cfg.tiktok_root) / 'posted.json'
        try:
            ledger = self._record(posted_path, list, missing=[])
            if any(not isinstance(p, dict) for p in ledger):
                raise ValueError('invalid publication ledger entry')
            posted = {p['id'] for p in ledger if isinstance(p.get('id'), str)}
        except (OSError, ValueError) as exc:
            self._bad_record(posted_path, exc)
            posted = None                       # fail closed for new copies, not for unrelated work
        tomorrow = self.now().date() + dt.timedelta(days=1)
        if cfg.on('writer'):
            jobs = cfg.daily / str(tomorrow) / 'jobs'
            have = len(list(jobs.glob('*.json'))) if jobs.exists() else 0
            day_dir = cfg.daily / str(tomorrow) / '_day'
            if day_dir.exists() or (self.now().hour >= cfg.write_hour and have < self._day_count(tomorrow)):
                units.append(create(day_dir, 'day', self.pipes['day'], day=str(tomorrow)))
            today = self.now().date()
            today_dir = cfg.daily / str(today) / '_day'
            request = cfg.studio_dir / 'write_request.json'
            try:
                asked = self._record(request, dict, missing={}).get('day') == str(today)
            except (OSError, ValueError) as exc:
                self._bad_record(request, exc)
                asked = False
            if today_dir.exists() or asked:
                units.append(create(today_dir, 'day', self.pipes['day'], day=str(today)))
        later = []
        for d in self._days()[:2]:   # special Shorts of yesterday/today, first: they are time-sensitive
            for job in sorted((cfg.extra / str(d) / 'jobs').glob('*.json')):
                try:
                    spec = self._record(job, dict)
                    unit = self._unit(cfg.extra / str(d) / job.stem, 'youtube', job, spec=spec, extra=True)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    self._bad_record(job, exc)
                    continue
                # A download-only special order never holds up daily videos.
                (units if spec.get('post', True) else later).append(unit)
        tt = []
        copies = ([(n, p) for n, p in platforms.copies(cfg) if n not in cfg['switches'] or cfg.on(n)]
                  if posted is not None else [])
        for d in self._days():
            jobs = sorted((cfg.daily / str(d) / 'jobs').glob('*.json'), key=lambda p: (not p.stem.startswith('S'), p.name))
            for job in jobs:
                if not platforms.needs_main(cfg, job.stem.startswith('S')):
                    continue
                try:
                    spec = self._record(job, dict)
                    units.append(self._unit(cfg.daily / str(d) / job.stem, 'youtube', job, spec=spec))
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    self._bad_record(job, exc)
                    continue
                if not job.stem.startswith('S') or '_DE' in job.stem:
                    continue
                for name, p in copies:
                    folder = platforms.copy_folder(cfg.tiktok_root, job.stem, p)
                    try:
                        if self._has_copy_line(spec):
                            tt.append(self._unit(folder, name, None, spec=spec, src=str(job), posted=posted,
                                                 copy=p['copy'], pipe=platforms.pipeline(name, p)))
                    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                        self._bad_record(job, exc)
        return units + tt + later

    @staticmethod
    def _has_copy_line(spec):
        """False for a profile job whose profile makes no platform copies (comic_story_v1: YouTube only)."""
        from sections.setup import profile as creative
        return not creative.requested(spec) or creative.pipeline_for(spec, 'tiktok') is not None

    def _day_count(self, day):
        """Jobs the writer owes for `day`: the active channel plan decides (channel_rules.py); 6 on the original channel."""
        from sections.platform.paths import add_import_paths
        add_import_paths()
        import channel_rules
        return channel_rules.day_plan(day.strftime('%Y%m%d'), day, data=self.cfg.root).count

    def _unit(self, folder, kind, job, posted=(), spec=None, **info):
        v = Video(folder)
        if v.exists():
            return v
        m = self.cfg.get('pipelines') or {}                                      # e.g. youtube -> youtube_pro
        fmt = info.get('format')
        if job is not None and fmt is None:
            fmt = spec.get('format')
        name = info.pop('pipe', None)
        if name == 'tiktok_pro' or name not in self.pipes:      # the language copy keeps the configured TikTok pipeline
            name = None
        pipe = self.pipes[name or m.get(f'{kind}_{fmt}', m.get(kind, kind))]  # youtube_long can differ from Shorts
        # Phase 8: a job that explicitly asks for a versioned creative profile gets that profile's pipeline (its copies
        # too); everything else keeps the configured legacy pipeline. Never inferred from the subject or title.
        from sections.setup import profile as creative
        src_spec = spec
        v2 = creative.pipeline_for(src_spec, 'youtube' if kind == 'youtube' else 'tiktok')
        if v2:
            pipe = self.pipes[v2]
        if job is not None:
            title = spec.get('title') or ''
            if not isinstance(title, str):
                raise ValueError('invalid job title')
            info.update(job=str(job), format=spec.get('format'), title=title[:100])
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
        eligible = {v.dir: v for v in self.discover()}
        known = {**eligible, **{v.dir: v for v in self.existing()}}
        valid = {d: st for d, v in known.items() if (st := self._state(v)) is not None}
        # A remake requested through My channel stays eligible after its original production date rolls out.
        if platforms.needs_main(self.cfg, False):
            daily = Path(self.cfg.daily)
            eligible.update({d: known[d] for d, st in valid.items()
                             if d.parent.parent == daily and st.get('owner_remake') is True
                             and st.get('kind') == 'youtube' and st.get('format') == 'long'
                             and st.get('status') in ('pending', 'waiting', 'running')})
        busy = {}
        running = {}
        for d, st in valid.items():
            active = [s for s in st['pipeline'] if st['stages'][s['id']]['status'] == 'running']
            if active:
                running[d] = active
                for stage in active:
                    for resource in stage.get('needs', []):
                        busy[resource] = known[d].id
        # Previously started work must still own its resources after midnight, a deleted job, or a disabled switch.
        # Poll those workers, but never use reconciliation to start their next stage.
        for d, stages in running.items():
            if d in eligible:
                continue
            v = known[d]
            try:
                for stage in stages:
                    self.poll(v, stage, busy)
            except Exception as exc:
                self._bad_record(v.path, exc)
        # Preserve priority and same-video handoff for currently eligible videos. Keep any still-running orphan visible.
        units = [v for d, v in eligible.items() if d in valid]
        for v in [v for v in units if v.dir in running] + [v for v in units if v.dir not in running]:
            try:
                self.advance(v, busy)
            except Exception as exc:
                self._bad_record(v.path, exc)
        visible = units + [known[d] for d in running if d not in eligible]
        self.board(visible)
        return visible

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
        if 'rewind' in res:
            return self._rewind(v, stage, res)
        if 'wait' in res:
            return self._wait(v, stage, res['wait'], retry_in=max(1, self.cfg.tick_seconds // 2))
        if 'skip' in res:
            return self._finish(v, stage, 'skipped', note=res['skip'])
        if 'limit' in res:
            until = res.get('limit') or (self.now() + dt.timedelta(minutes=self.cfg.limit_wait_minutes)).isoformat(timespec='minutes')
            if res.get('host') not in STEP_LIMITS:   # a picture limit or rest pauses this step only, never Claude/Codex
                write_json(self.cfg.studio_dir / 'limits.json', {'host': res.get('host'), 'until': until, 'error': res.get('error', '')[:300]})
            v.set_stage(sid, status='waiting', retry_at=until, wait_reason=f"{res.get('host')} usage limit until {until[:16].replace('T', ' ')}")
            v.update(lambda s: s.update(status='waiting'))
            self.log(f'~ {v.id} {sid}: usage limit until {until}')
            return
        err = res.get('error') or 'unknown error'
        # Judge the cause first: a step that needs the internet and failed while the internet is down waits for the
        # connection (no try used, no self-fix); any other failure goes on to retries and the self-fix as before.
        if not res.get('final') and not res.get('stopped') and set(stage.get('needs', [])) & resources.ONLINE_NEEDS:
            offline = self.checks['internet']() if 'internet' in self.checks else resources.check_internet(0)
            if offline:
                self.log(f'~ {v.id} {sid}: failed while offline - waits for the internet: {err.splitlines()[0][:120]}')
                return self._wait(v, stage, f'{offline} (the step stopped on: {err.splitlines()[0][:120]})',
                                  retry_in=max(1, self.cfg.tick_seconds // 2))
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
        if self.cfg.on('self_fix') and not res.get('stopped'):
            from . import selffix
            if selffix.start(self.cfg, v, stage, err):
                until = self.now() + dt.timedelta(minutes=selffix.WAIT_MINUTES)
                v.set_stage(sid, status='waiting', attempts=attempts, error=err[:2000], last_error=err[:2000], history=hist,
                            retry_at=until.isoformat(timespec='seconds'),
                            wait_reason='the factory is fixing its own code (Claude/Codex, tested on a copy first)')
                v.update(lambda s: s.update(status='waiting'))
                self.log(f'~ {v.id} {sid}: failed; self-fix started: {err.splitlines()[0][:160]}')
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

    def _rewind(self, v, stage, res):
        """A step repaired the cause of its own hold: the stages from `rewind` on run again (kept ones stay done),
        recorded as the factory's own repair."""
        from . import interventions
        ids = [s['id'] for s in v.load().get('pipeline', [])]
        to, why = res['rewind'], str(res.get('error') or 'self-repair')
        if to not in ids or ids.index(to) > ids.index(stage['id']):
            return self._handle(v, stage, {'error': f'{why} (cannot run again from "{to}")', 'final': True})
        keep = set(res.get('keep') or []) - {stage['id'], to}
        again = [i for i in ids[ids.index(to):] if i not in keep]

        def fn(cur):
            for i in again:
                cur['stages'].setdefault(i, {}).update(status='pending', attempts=0, retry_at=None, wait_reason=None,
                                                       error=None, mechanic=False, note=None, ended=None, pid=None)
            cur['stages'][stage['id']]['last_error'] = why[:2000]
            cur['status'] = 'pending'
        v.update(fn)
        interventions.record(v.dir, 'self_repair', why.removeprefix('REPAIR: '), by='factory (self-repair)')
        self.log(f'~ {v.id} {stage["id"]}: self-repair, running again from {to}: {why[:160]}')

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
        if cur.get('wait_reason') != kw['wait_reason']:       # a new reason to wait: the dashboard shows it
            self.log(f"~ {v.id} {stage['id']} waits: {kw['wait_reason'][:200]}")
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
            st = self._state(v)
            if st is None:
                continue
            kind, stage = pl.next_step(st)
            line = f"- {v.id}: {pl.summary(st)}"
            if kind == 'failed':
                err = str(st['stages'][stage['id']].get('error') or '').splitlines()[:1]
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
        if isinstance(lim, dict) and isinstance(lim.get('until'), str) and lim['until'] > self.now().isoformat():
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
                if isinstance(r, dict) and isinstance(r.get('at'), str) and r['at'].startswith(today):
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
                try:
                    self.tick()
                except Exception as exc:
                    if once:
                        raise
                    self._bad_record(self.cfg.studio_dir / 'tick', exc)
                else:
                    (self.cfg.studio_dir / HEARTBEAT_FILE).write_text(now_iso())  # last successful tick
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
    hits = [f for f in found if f.name == ref or f.name == '_day' and ref == f'day-{f.parent.name}']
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
STEP_LIMITS = ('chatgpt', 'pictures')   # LimitError hosts that pause only their own step
ENGINE_EVENTS = 'engine_events.jsonl'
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


def rerun_from(v, stage_id, *, owner_remake=False):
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
        if owner_remake:
            cur['owner_remake'] = True
    v.update(fn)
    return again
