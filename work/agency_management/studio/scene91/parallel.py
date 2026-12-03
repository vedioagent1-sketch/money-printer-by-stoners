"""Opt-in parallel window rendering in ONE supervised aggregate scope (Phase 9 performance, 30 Nov 2026).

Nothing selects this by default. run.render() / render_sequence() and the SAFE / RESTRICTED profiles are unchanged.
render_batch() is used only when a caller passes a ParallelProfile (profiles.MAXIMUM_ADAPTIVE_LAB).

* One cgroup scope for the whole batch (CPU quota, memory.max, zero swap, TasksMax): the workers can never exceed
  the batch budget together. Thermal and emergency control (adaptive.AdaptivePolicy: 92 C stop, sustained heat,
  telemetry loss) and cancellation act on the whole scope.
* Inside it, a bounded pool runs the existing compositor once per window. Adaptive concurrency: a new window is
  admitted only while the scope's current CPU quota allows another worker (quota // 100) and memory headroom covers
  one more window; in-flight windows are never stopped for pacing. When resources recover, admission recovers.
* Every window is verified (decodes, exact frame count and geometry) and published atomically through the existing
  Cache with its own rights re-check, exactly like run._render. Published windows survive a later failure or
  cancellation; a rerun renders only what is missing. Assembly stays in plan order (episode.assemble).
* Content-aware encoding: the caller labels each scene's material; the profile maps material to an encoder. The
  encoder is part of the cache identity (encoders.cache_identity), so x264 and VAAPI results never share a cache key.
"""
from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import containment, encoders
from .adaptive import AdaptivePolicy
from .assets import verify as verify_assets
from .cache import Cache, digest, key_for
from .cinematic import PROFILE as CINEMATIC
from .cinematic import validate as validate_cinematic
from .schema import validate
from .supervisor import Emergency, EmergencyMonitor, Limits, supervise

DONE = 'batch-done.json'
VERIFIED = 'verified.json'
HOLD = 'admission-hold'                         # present: the controller suspends admission of new windows
SCRATCH_LIST = 'scratch.list'                   # every tmpfs scratch folder the worker created, registered first


def _remove_registered_scratch(listing, root):
    """Remove exactly the scratch folders this batch's worker registered (a killed worker never reaches its own
    cleanup; the parent survives the kill). Only direct children of the scratch root named scene91-* are touched."""
    try:
        paths = Path(listing).read_text().split()
    except OSError:
        return
    root = Path(root).resolve()
    for p in map(Path, paths):
        if p.parent.resolve() == root and p.name.startswith('scene91-'):
            shutil.rmtree(p, ignore_errors=True)


def _emergency(profile):
    if profile.controller == 'hma':
        from . import hma
        return hma.emergency_config(profile)
    return Emergency(hz=profile.emergency_hz, ceiling=profile.ceiling)
RESULTS = 'batch-results.jsonl'


@dataclass(frozen=True)
class ParallelProfile:
    name: str
    workers: int
    budget: containment.Budget
    max_quota: int
    initial_quota: int
    window_memory: int                      # bytes one window needs (measured: ~330-460 MiB at delivery)
    host_reserve: int = 6 * 1024**3
    ceiling: int = 92
    encoders: tuple = (('footage', 'x264'), ('character', 'x264'))
    vaapi_env: tuple = ()                   # (name, value) pairs for the Intel media driver; empty = VAAPI unavailable
    timeout_s: int = 1800
    cpus: tuple = ()                        # logical CPUs the whole batch may run on; empty = unrestricted
    emergency_hz: int = 0                   # >0: independent fast emergency monitor (fresh sensor) at this rate
    controller: str = 'adaptive'            # 'adaptive' (AdaptivePolicy) or 'hma' (hma.HardwareManagedPolicy)
    stagger_s: float = 0.0                  # minimum spacing between window starts (start-up power spikes)
    guard: object = None                    # HMA: callable checked every second; a problem string stops the job

    def encoder_for(self, material):
        return dict(self.encoders).get(material, 'x264')     # unknown material: the safe default


def _host_available():
    try:
        info = Path('/proc/meminfo').read_text()
    except OSError:
        return 0  # No verified memory reserve; admission must fail closed.
    for line in info.splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) * 1024
    return 0


def plan(scene_files, mode, workspace, profile, materials=None, memo=None):
    """Validate every window and decide its encoder and cache key (no rendering)."""
    from .run import engine_id
    workspace = Path(workspace).resolve()
    store = workspace / 'assets'
    engine = engine_id()
    jobs = []
    for path in map(Path, scene_files):
        if path.stat().st_size > 128_000:
            raise ValueError(f'{path.name}: serialized scene exceeds size budget')
        scene = json.loads(path.read_bytes())
        cinematic = scene.get('profile') == CINEMATIC
        if cinematic:
            validate_cinematic(scene, verify_assets(store, scene['rights']['assets'], memo))
        else:
            validate(scene)
        encoder = profile.encoder_for((materials or {}).get(str(path), 'unknown'))
        if encoder == 'vaapi' and not profile.vaapi_env:
            raise ValueError(f'{path.name}: VAAPI requested but the profile has no qualified driver environment')
        span = scene.get('window', scene['frames'])
        jobs.append({'file': str(path), 'scene': scene, 'cinematic': cinematic, 'encoder': encoder,
                     'frames': span[1] - span[0],
                     'key': key_for(scene, mode, [*engine, *encoders.cache_identity(encoder)])})
    return jobs


def render_batch(scene_files, mode, workspace, profile, materials=None, encode=supervise, policy_factory=None,
                 extra=None, evidence=None):
    """Render all windows; returns {'complete', 'stopped', 'windows': [...]} in input order. Optional: `extra` is called
    once per supervisor sample (telemetry persisted by the caller); `evidence` is a folder that receives the batch
    manifest and per-window results as they happen, so an interruption keeps them."""
    from .run import (
        ACTIVE,
        FAULT,
        SCRATCH_ROOT,
        _write_active,
        exclusive,
        free_space_problem,
        recover,
    )
    workspace = Path(workspace).resolve()
    if mode not in ('preview', 'delivery'):
        raise ValueError('unknown mode')
    if not workspace.is_dir() or not (workspace / '.scene91-isolated').is_file():
        raise ValueError('workspace must be an explicitly marked isolated directory')
    if profile.cpus and not set(profile.cpus) <= os.sched_getaffinity(0):
        raise ValueError('profile CPU set is not available to this process')
    store = workspace / 'assets'
    cache = Cache(workspace / 'cache')
    memo: dict = {}                                 # asset bytes hashed once per batch (single-core bursts)
    with exclusive(), cache.lock('worker'):
        jobs = plan(scene_files, mode, workspace, profile, materials, memo)
        width, height = (1080, 1920) if mode == 'delivery' else (540, 960)

        def rights_for(job):
            def rights():
                current = json.loads(Path(job['file']).read_bytes())
                if job['cinematic']:
                    validate_cinematic(current, verify_assets(store, current['rights']['assets'], memo))
                else:
                    validate(current)
                if current != job['scene']:
                    raise ValueError('scene inputs changed')
            return rights

        def verify_for(job, record=None):
            # Every clip is decoded and checked INSIDE the batch scope (worker: ffprobe, frames and geometry) and the
            # result is bound to the clip's SHA-256 in a record. Here only that binding and the contract are checked,
            # so no decode escapes the aggregate budget and the thermal controller.
            def verify(clip):
                path = Path(record) if record else Path(clip).parent / VERIFIED
                try:
                    rec = json.loads(path.read_text())
                except (OSError, ValueError) as exc:
                    raise ValueError('no in-scope verification record') from exc
                if rec.get('sha256') != digest(Path(clip)):
                    raise ValueError('verification record does not belong to this clip')
                if (rec.get('frames'), rec.get('width'), rec.get('height')) != (job['frames'], width, height):
                    raise ValueError('decoded output does not match frame and geometry contract')
            return verify

        results = {}
        pending = []
        unverified = []                                 # cached by an older path, no record yet: verified in scope
        for job in jobs:
            entry = cache.root / job['key']
            if (entry / 'scene.mp4').is_file() and not (entry / VERIFIED).is_file():
                unverified.append(job)
                continue
            old = cache.adopt(job['key'], rights_for(job), verify_for(job))
            if old:
                results[job['key']] = {'key': job['key'], 'clip': str(old), 'cache_hit': True, 'encoder': job['encoder']}
            else:
                pending.append(job)
        if not pending and not unverified:
            return {'complete': True, 'stopped': None, 'windows': [results[j['key']] for j in jobs]}

        if _host_available() < profile.host_reserve + profile.budget.memory_max:
            raise RuntimeError('host memory reserve insufficient for the batch budget')
        problem = free_space_problem(cache.root, SCRATCH_ROOT, profile.budget.memory_max)
        if problem:
            raise RuntimeError(f'disk-space admission refused: {problem}')
        recover(workspace)
        fault = workspace / FAULT
        tokens = {}
        batch = Path(tempfile.mkdtemp(prefix='batch-', dir=cache.root))
        try:
            manifest = []
            (batch / 'verify').mkdir()
            checks = [{'key': j['key'], 'verify_only': str(cache.root / j['key'] / 'scene.mp4'),
                       'record': str(batch / 'verify' / f"{j['key']}.json"), 'frames': j['frames'], 'width': width,
                       'height': height} for j in unverified]
            for job in pending:
                token, staging = cache.reserve(job['key'], ttl=profile.timeout_s + 300)
                tokens[job['key']] = (token, staging, job)
                (staging / 'scene.json').write_text(json.dumps(job['scene']))
                manifest.append({'key': job['key'], 'staging': str(staging), 'encoder': job['encoder'], 'mode': mode,
                                 'assets': str(store) if job['cinematic'] else None, 'frames': job['frames'],
                                 'width': width, 'height': height})
            (batch / 'manifest.json').write_text(json.dumps({
                'workers': profile.workers, 'window_memory': profile.window_memory, 'jobs': manifest, 'checks': checks,
                'stagger_s': profile.stagger_s, 'hold': str(batch / HOLD), 'scratch_list': str(batch / SCRATCH_LIST),
                'vaapi_env': dict(profile.vaapi_env), 'cpus': sorted(profile.cpus), 'done': str(batch / DONE),
                'results': str(Path(evidence) / RESULTS if evidence else batch / RESULTS)}))
            if evidence:
                shutil.copyfile(batch / 'manifest.json', Path(evidence) / 'manifest.json')
            # the factory receives the completion-marker path: the end-of-run race guard needs it
            budget = profile.budget
            admission = None
            if policy_factory is None and profile.controller == 'hma':
                from . import hma
                initial, mean, waited = hma.admit(profile.max_quota)
                admission = {'initial_quota': initial, 'mean_c': mean, 'waited_s': waited}
                budget = dataclasses.replace(profile.budget, cpu_quota_percent=initial)

                def policy_factory(done):
                    return hma.HardwareManagedPolicy(profile.max_quota, initial, done_marker=done,
                                                     hold_file=done.parent / HOLD, guard=profile.guard)
            policy = (policy_factory or (lambda done: AdaptivePolicy(profile.max_quota, profile.ceiling,
                                                                     initial=profile.initial_quota,
                                                                     done_marker=done)))(batch / DONE)
            record = {'key': 'batch', 'group': None, 'unit': None}

            def note(**changes):
                record.update(changes)
                _write_active(workspace, record)
                if 'unit' in changes:
                    policy.unit = changes['unit']
            note()
            stopped = None
            telemetry = None
            emergency_record = None
            cancelled = None
            try:
                telemetry = encode([sys.executable, '-m', 'studio.scene91.parallel', 'worker', str(batch / 'manifest.json')],
                                   batch, timeout=profile.timeout_s, budget=budget, policy=policy,
                                   limits=Limits(cpus=8, cpu_seconds=int(profile.timeout_s * profile.max_quota / 100)),
                                   on_scope=lambda unit: note(unit=unit), on_start=lambda pid: note(group=pid),
                                   **({'extra': extra} if extra else {}),
                                   **({'emergency': _emergency(profile)} if profile.emergency_hz else {}))
            except BaseException as exc:  # noqa: BLE001 - cancellation is re-raised after publication
                fault.touch()
                stopped = str(exc.args[0]) if exc.args else type(exc).__name__
                if len(exc.args) > 1 and isinstance(exc.args[1], list):      # the monitor's own evidence
                    emergency_record = next((r['emergency'] for r in reversed(exc.args[1])
                                             if isinstance(r, dict) and 'emergency' in r), None)
                if not isinstance(exc, Exception):
                    cancelled = exc            # cancellation: the scope is already killed; publish finished windows first
            finally:
                (workspace / ACTIVE).unlink(missing_ok=True)
                if hasattr(policy, 'close'):
                    policy.close()
            for job in unverified:                      # adopt older cache entries with their in-scope record
                record = batch / 'verify' / f"{job['key']}.json"
                if record.is_file():
                    old = cache.adopt(job['key'], rights_for(job), verify_for(job, record))
                    if old:
                        with cache.lock(job['key']):
                            tmp = Path(old).parent / f'.{VERIFIED}.part'
                            tmp.write_bytes(record.read_bytes())
                            os.replace(tmp, Path(old).parent / VERIFIED)
                        results[job['key']] = {'key': job['key'], 'clip': str(old), 'cache_hit': True,
                                               'encoder': job['encoder']}
            # publish every window the worker finished, even after a later failure (partial recovery). Verification
            # decodes every clip outside the scope, so it runs on the batch's CPU set (this thread only, inherited by
            # ffprobe) and under the same fast emergency monitor; an emergency stops publication (unpublished windows
            # are re-rendered by the next run).
            emergency = None
            own_cpus = os.sched_getaffinity(0)
            if profile.cpus:
                os.sched_setaffinity(0, set(profile.cpus))
            try:
                if profile.emergency_hz:
                    emergency = EmergencyMonitor(_emergency(profile))
                    emergency.start()
                for key, (token, staging, job) in tokens.items():
                    if emergency is not None and (emergency.fault or emergency.stalled()):
                        why = emergency.fault or 'emergency-sampling-delay'
                        emergency_record = emergency_record or {'phase': 'publication', **emergency.summary()}
                        stopped = stopped or f'{why} during publication: fast monitor read {emergency.reading_at_fault}'
                        break
                    clip = staging / 'scene.mp4'
                    if clip.is_file():
                        (staging / 'scene.json').unlink(missing_ok=True)
                        try:
                            published = cache.publish(key, token, rights_for(job), verify_for(job))
                            results[key] = {'key': key, 'clip': str(published), 'cache_hit': False,
                                            'encoder': job['encoder']}
                        except ValueError as exc:
                            stopped = stopped or f'{Path(job["file"]).name}: {exc}'
            finally:
                if emergency is not None:
                    emergency.halt.set()
                os.sched_setaffinity(0, own_cpus)
            results_file = Path(evidence) / RESULTS if evidence else batch / RESULTS
            failed = [json.loads(line) for line in results_file.read_text().splitlines()
                      if json.loads(line).get('error')] if results_file.exists() else []
            if cancelled is not None:
                raise cancelled                 # after publication: completed, verified windows are preserved
            if failed and 'during publication' not in (stopped or ''):   # the window's own error beats 'exit 3'
                stopped = f"window failed: {failed[0]['error']}"
            complete = all(j['key'] in results for j in jobs) and stopped is None
            if emergency_record is None and telemetry and telemetry.get('emergency'):   # a stop's evidence wins
                emergency_record = telemetry['emergency']
            return {'complete': complete, 'stopped': stopped, 'telemetry': telemetry, 'quota_events': policy.events,
                    'admission': admission, 'emergency': emergency_record,
                    'windows': [results.get(j['key'], {'key': j['key'], 'missing': True}) for j in jobs]}
        finally:
            for key, (token, _, _) in tokens.items():
                cache.cancel(key, token)
            _remove_registered_scratch(batch / SCRATCH_LIST, SCRATCH_ROOT)
            shutil.rmtree(batch, ignore_errors=True)


# ---------------------------------------------------------------- worker (runs INSIDE the aggregate scope)
def _own_cgroup():
    line = Path('/proc/self/cgroup').read_text().strip().splitlines()[-1]
    return Path('/sys/fs/cgroup') / line.split('::', 1)[1].lstrip('/')


def allowed_workers(workers, cgroup, window_memory, active):
    """How many windows may run now: the scope's current CPU quota (quota // 100, at least 1) and its memory headroom
    for one more window decide. Never fewer than the windows already running (they are not stopped for pacing)."""
    try:
        quota, period = (cgroup / 'cpu.max').read_text().split()
        cpu = workers if quota == 'max' else max(1, int(quota) // int(period))
    except (OSError, ValueError):
        cpu = 1
    try:
        limit = (cgroup / 'memory.max').read_text().strip()
        used = int((cgroup / 'memory.current').read_text())
        roomy = limit == 'max' or int(limit) - used >= window_memory
    except (OSError, ValueError):
        roomy = False
    if active == 0:
        return 1                                              # always make progress with one window
    return max(active, min(workers, cpu)) if roomy else active


def check_clip(clip, frames, width, height):
    """Independent decode check (ffprobe, not the renderer), run inside the batch scope. Returns the record that binds
    the verified contract to the clip's SHA-256."""
    probe = subprocess.run(['ffprobe', '-v', 'error', '-threads', '1', '-select_streams', 'v:0', '-count_frames',
                            '-show_entries', 'stream=width,height,nb_read_frames', '-of', 'json', str(clip)],
                           capture_output=True, text=True, timeout=60, check=False)
    if probe.returncode:
        raise ValueError('video cannot be decoded')
    if json.loads(probe.stdout)['streams'] != [{'width': width, 'height': height, 'nb_read_frames': str(frames)}]:
        raise ValueError('decoded output does not match frame and geometry contract')
    return {'sha256': digest(Path(clip)), 'frames': frames, 'width': width, 'height': height,
            'verifier': 'ffprobe -count_frames, in the batch scope'}


def _write_atomic(path, payload):
    tmp = Path(path).with_name(f'.{Path(path).name}.part')
    with tmp.open('w') as fp:
        fp.write(json.dumps(payload))
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp, path)


def worker(manifest_path):
    from .run import SCRATCH_ROOT
    m = json.loads(Path(manifest_path).read_text())
    if m.get('cpus'):
        # CPU affinity (cpuset is not delegated to user scopes): set once here, before any child exists, so every
        # compositor, FFmpeg process and thread inherits it. Only this batch is restricted, never the host.
        os.sched_setaffinity(0, set(m['cpus']))
    results = Path(m['results'])
    cgroup = _own_cgroup()
    queue = list(m['jobs'])
    running = {}
    failed = False
    last_start = 0.0

    def log(row):
        with results.open('a') as fp:
            print(json.dumps(row), file=fp, flush=True)

    def start(job):
        scratch = Path(tempfile.mkdtemp(prefix='scene91-', dir=SCRATCH_ROOT))
        if m.get('scratch_list'):                     # registered before use: the parent removes it after a kill
            with open(m['scratch_list'], 'a') as fp:
                fp.write(f'{scratch}\n')
                fp.flush()
                os.fsync(fp.fileno())
        env = dict(os.environ)
        if job['encoder'] == 'vaapi':
            env.update(m['vaapi_env'])
        command = [sys.executable, '-m', 'studio.scene91.compositor', str(Path(job['staging']) / 'scene.json'),
                   str(scratch / 'scene.mp4'), job['mode'], '--encoder', job['encoder'],
                   *(['--assets', job['assets']] if job['assets'] else [])]
        proc = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            affinity = sorted(os.sched_getaffinity(proc.pid))
        except OSError:                               # already exited; its failure is reported below
            affinity = None
        running[proc] = (job, scratch, time.monotonic(), affinity)

    for check in m.get('checks', []):              # older cache entries: decode-checked here, inside the scope
        try:
            _write_atomic(check['record'], check_clip(check['verify_only'], check['frames'], check['width'],
                                                      check['height']))
            log({'key': check['key'], 'verified_cached': True})
        except Exception as exc:  # noqa: BLE001 - recorded; the parent then refuses to adopt this entry
            log({'key': check['key'], 'verified_cached': False, 'note': str(exc)[:300]})
    while running or (queue and not failed):      # after a failure: finish in-flight windows, admit no more, exit
        while queue and not failed and len(running) < allowed_workers(m['workers'], cgroup, m['window_memory'], len(running)):
            if time.monotonic() - last_start < m.get('stagger_s', 0):
                break                                  # spread window starts (start-up bursts), no fixed cooldown
            if m.get('hold') and Path(m['hold']).exists():
                break                                  # thermal admission hold: in-flight windows finish, none start
            start(queue.pop(0))
            last_start = time.monotonic()
        for proc in [p for p in running if p.poll() is not None]:
            job, scratch, t0, affinity = running.pop(proc)
            err = proc.stderr.read().decode(errors='replace')[-400:] if proc.stderr else ''
            try:
                if proc.returncode:
                    raise RuntimeError(f'compositor exit {proc.returncode}: {err.strip()}')
                staging = Path(job['staging'])
                t1 = time.monotonic()
                record = check_clip(scratch / 'scene.mp4', job['frames'], job['width'], job['height'])
                verify_s = round(time.monotonic() - t1, 3)
                part = staging / 'scene.mp4.part'
                shutil.copyfile(scratch / 'scene.mp4', part)
                with part.open('rb') as fp:
                    os.fsync(fp.fileno())
                _write_atomic(staging / VERIFIED, record)
                os.replace(part, staging / 'scene.mp4')        # complete or absent, never partial
                log({'key': job['key'], 'encoder': job['encoder'], 'render_s': round(t1 - t0, 3), 'verify_s': verify_s,
                     'affinity': affinity})
            except Exception as exc:  # noqa: BLE001 - any window failure is recorded; stop admitting, finish in-flight
                failed = True
                log({'key': job['key'], 'error': str(exc)[:500]})
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        if running:
            time.sleep(0.2)
    if failed:
        sys.exit(3)
    done = Path(m['done'])
    tmp = done.with_suffix('.part')
    tmp.write_text(json.dumps({'windows': len(m['jobs'])}))
    os.replace(tmp, done)


if __name__ == '__main__':
    if sys.argv[1:2] == ['worker']:
        worker(sys.argv[2])
    else:
        raise SystemExit('usage: python -m studio.scene91.parallel worker <manifest.json>')


# The owner-authorized laboratory candidate (30 Nov 2026). NOT a production default and not selected anywhere:
# 4 workers, start 300 % (adaptive up to 400 %, down to 50 %), 2.5 GiB aggregate memory, zero swap, 40 tasks per
# worker, 92 C emergency stop. VAAPI stays off unless a caller supplies a qualified driver environment.
MAXIMUM_ADAPTIVE_LAB = ParallelProfile(
    name='maximum-adaptive-lab',
    workers=4,
    budget=containment.Budget(memory_max=int(2.5 * 1024**3), swap_max=0, cpu_quota_percent=300, cpu_weight=20,
                              tasks_max=160),
    max_quota=400,
    initial_quota=300,
    window_memory=460 * 1024**2,
)


# Hardware-Managed Adaptive (owner-authorized production integration, 30 Nov 2026). Opt-in only: nothing selects it
# by default and live activation needs separate owner approval. All 4 cores / 8 threads are available to the
# controller (whole-core steps, 1-4 workers, cores follow the quota), 4 GiB aggregate memory, zero swap, 6 GiB host
# reserve, emergency: any fresh reading >= 99 C (20 Hz monitor) or 1 s mean >= 95 C for 3 s (hma.py), plus component,
# sensor and containment stops. No frequency caps, no mandatory cooldown. Start-up windows are spaced by 0.5 s.
HARDWARE_MANAGED_ADAPTIVE = ParallelProfile(
    name='hardware-managed-adaptive',
    workers=4,
    budget=containment.Budget(memory_max=4 * 1024**3, swap_max=0, cpu_quota_percent=200, cpu_weight=20, tasks_max=160),
    max_quota=400,
    initial_quota=200,
    window_memory=460 * 1024**2,
    ceiling=100,                            # instantaneous stop; held-99 and mean-95 rules: hma.emergency_config
    emergency_hz=20,
    controller='hma',
    stagger_s=0.5,
    encoders=(('footage', 'x264'), ('graphics', 'x264'), ('character', 'x264')),
    timeout_s=3600,
)


def hardware_managed_adaptive(vaapi_env=()):
    """The HMA profile; with a qualified Intel media-driver environment, footage windows use VAAPI (quality-qualified
    for footage and composites), character art and graphics stay on x264."""
    if not vaapi_env:
        return HARDWARE_MANAGED_ADAPTIVE
    return dataclasses.replace(HARDWARE_MANAGED_ADAPTIVE, vaapi_env=tuple(vaapi_env),
                               encoders=(('footage', 'vaapi'), ('graphics', 'x264'), ('character', 'x264')))
