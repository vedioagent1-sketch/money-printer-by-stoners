"""Production rendering profile for scene91 episodes (owner activation, 1 Dec 2026).

Hardware-Managed Adaptive (HMA) is the normal factory rendering profile, **conditional on its verified operating
prerequisite**. SAFE (the restricted profile, 100 % quota) and RESTRICTED-COOL (50 %) stay available as immediate
fallbacks; the owner chooses in the dashboard (Engine & settings). The choice lives in <studio_dir>/render_profile.json;
studio.json is never written.

Before an HMA job is admitted, `prerequisites()` must pass. Nothing is ever silently downgraded or continued under an
unqualified configuration:
* intel_pstate max_perf_pct == 81 (the qualified Turbo ceiling, applied by the owner for the production session);
* native Turbo Boost enabled (no_turbo == 0), intel_pstate active;
* thermal sensors operational: fresh package sensor, coretemp critical limit and alarm, NVMe / PCH / SEN2 sensors;
* thermald active, hardware throttle counters and platform critical trips present;
* host memory available >= 6 GiB reserve + 4 GiB HMA budget; kernel containment available;
* the configured Intel media-driver environment encodes one VAAPI frame.
During rendering, every HMA controller re-checks the ceiling and Turbo once per second (`ceiling_guard`); a change
stops the job safely (completed windows stay cached) with 'prerequisite-changed'.

The factory never runs sudo, never stores credentials and makes no persistent system change. The owner applies and
restores the ceiling (OWNER_INSTRUCTIONS) around production sessions. The thermal policy is
docs/phase9/HMA_THERMAL_POLICY.md."""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

from . import containment, hma, parallel, profiles
from .supervisor import fresh_package_temp

SETTINGS = 'render_profile.json'
STATUS = 'render_status.json'
DEFAULT = 'hma'
CHOICES = {
    'hma': 'Hardware-Managed Adaptive (normal; requires the qualified operating prerequisite)',
    'safe': 'SAFE: restricted profile, one worker, 100 % CPU, 1 GiB (fallback)',
    'restricted-cool': 'RESTRICTED-COOL: restricted profile at 50 % CPU (fallback)',
}
FALLBACK = {'safe': profiles.RESTRICTED, 'restricted-cool': profiles.RESTRICTED_COOL}
REQUIRED_MAX_PERF_PCT = 81
PSTATE = Path('/sys/devices/system/cpu/intel_pstate')
OWNER_INSTRUCTIONS = {
    'before_session': 'echo 81 | sudo tee /sys/devices/system/cpu/intel_pstate/max_perf_pct',
    'after_session': 'echo 100 | sudo tee /sys/devices/system/cpu/intel_pstate/max_perf_pct',
    'check': 'cat /sys/devices/system/cpu/intel_pstate/max_perf_pct /sys/devices/system/cpu/intel_pstate/no_turbo',
    'note': ('Apply the ceiling before an HMA production session and restore it afterwards (a reboot also restores it). '
             'The factory never runs sudo. Without the ceiling, HMA jobs are refused; select SAFE to render without it.'),
}


class PrerequisiteError(RuntimeError):
    """HMA was selected but its qualified operating prerequisite is not met; nothing was rendered."""

    def __init__(self, report):
        super().__init__('HMA prerequisite not met: ' + '; '.join(c['problem'] for c in report['checks'] if not c['ok']))
        self.report = report


# ---------------------------------------------------------------- settings (owner's choice, dashboard)
def settings(studio_dir):
    try:
        data = json.loads((Path(studio_dir) / SETTINGS).read_text())
    except (OSError, ValueError):
        data = {}
    profile = data.get('profile', DEFAULT)
    return {'profile': profile if profile in CHOICES else DEFAULT, 'vaapi_env': dict(data.get('vaapi_env') or {}),
            'changed_at': data.get('changed_at'), 'reason': data.get('reason', '')}


def select(studio_dir, profile, reason='', vaapi_env=None):
    """The owner's choice (dashboard). Writes only render_profile.json, atomically."""
    if profile not in CHOICES:
        raise ValueError(f'profile must be one of {sorted(CHOICES)}')
    current = settings(studio_dir)
    data = {'profile': profile, 'vaapi_env': dict(vaapi_env if vaapi_env is not None else current['vaapi_env']),
            'changed_at': dt.datetime.now().isoformat(timespec='seconds'), 'reason': str(reason)[:300]}
    path = Path(studio_dir) / SETTINGS
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{SETTINGS}.part')
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)
    return settings(studio_dir)


# ---------------------------------------------------------------- prerequisites
def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def ceiling_guard(pstate=PSTATE):
    """In-run check (once per second, inside every HMA controller): None while the qualified ceiling holds."""
    pct, no_turbo, status = _read(pstate / 'max_perf_pct'), _read(pstate / 'no_turbo'), _read(pstate / 'status')
    if status != 'active':
        return f'intel_pstate is {status!r}, not active'
    if pct != str(REQUIRED_MAX_PERF_PCT):
        return f'max_perf_pct is {pct}, the qualified value is {REQUIRED_MAX_PERF_PCT}'
    if no_turbo != '0':
        return f'Turbo Boost is disabled (no_turbo={no_turbo})'
    return None


def _check(name, ok, value, problem, fix=''):
    return {'name': name, 'ok': bool(ok), 'value': value, 'problem': '' if ok else problem, 'fix': '' if ok else fix}


def _vaapi_probe(env):
    if not env:
        return False, 'no Intel media-driver environment is configured'
    for key in ('LIBVA_DRIVERS_PATH', 'LD_LIBRARY_PATH'):
        if key in env and not all(Path(p).is_dir() for p in env[key].split(':') if p):
            return False, f'{key} does not exist'
    if not Path('/dev/dri/renderD128').exists():
        return False, 'render node /dev/dri/renderD128 is missing'
    try:
        run = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-init_hw_device', 'vaapi=igpu:/dev/dri/renderD128',
                              '-filter_hw_device', 'igpu', '-f', 'lavfi', '-i', 'color=black:s=64x64:d=0.04',
                              '-frames:v', '1', '-vf', 'format=nv12,hwupload', '-c:v', 'h264_vaapi', '-f', 'null', '-'],
                             env={**os.environ, **env}, capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f'VAAPI test encode could not run: {exc}'
    return run.returncode == 0, (run.stderr.strip()[-200:] or 'VAAPI test encode failed') if run.returncode else 'ok'


def _thermald_active():
    try:
        return subprocess.run(['systemctl', 'is-active', 'thermald'], capture_output=True, text=True, timeout=5,
                              check=False).stdout.strip() == 'active'
    except (OSError, subprocess.TimeoutExpired):
        return False


def _coretemp():
    for h in Path('/sys/class/hwmon').glob('hwmon*'):
        if _read(h / 'name') == 'coretemp':
            return h
    return None


def _critical_trips():
    n = 0
    for z in Path('/sys/class/thermal').glob('thermal_zone*'):
        for t in z.glob('trip_point_*_type'):
            if _read(t) == 'critical':
                n += 1
    return n


def prerequisites(vaapi_env=None, profile=parallel.HARDWARE_MANAGED_ADAPTIVE, pstate=PSTATE):
    """Every condition HMA was qualified under, checked live. Returns {'ok', 'checks': [...], 'instructions'}."""
    checks = []
    status, pct, no_turbo = _read(pstate / 'status'), _read(pstate / 'max_perf_pct'), _read(pstate / 'no_turbo')
    checks.append(_check('turbo_ceiling', pct == str(REQUIRED_MAX_PERF_PCT) and status == 'active',
                         {'max_perf_pct': pct, 'intel_pstate': status},
                         f'max_perf_pct is {pct} (intel_pstate {status}); HMA is qualified only at {REQUIRED_MAX_PERF_PCT}',
                         OWNER_INSTRUCTIONS['before_session']))
    checks.append(_check('turbo_boost', no_turbo == '0', {'no_turbo': no_turbo}, 'native Turbo Boost is disabled',
                         'echo 0 | sudo tee /sys/devices/system/cpu/intel_pstate/no_turbo'))
    temp = fresh_package_temp()
    checks.append(_check('package_sensor', temp is not None and 0 < temp < 125, {'fresh_c': temp},
                         'the fresh package temperature sensor (x86_pkg_temp) is unavailable'))
    core = _coretemp()
    crit = _read(core / 'temp1_crit') if core else None
    alarm = _read(core / 'temp1_crit_alarm') if core else None
    checks.append(_check('critical_limit', crit is not None and alarm is not None, {'crit_mc': crit, 'crit_alarm': alarm},
                         'the coretemp critical limit or alarm is unreadable'))
    comp = hma.components()
    missing = [k for k in ('nvme_c', 'pch_c', 'sen2_c') if comp.get(k) is None]
    checks.append(_check('component_sensors', not missing, comp, f'component sensors unavailable: {missing}'))
    throttle = hma.package_throttle_ms()
    trips = _critical_trips()
    thermald = _thermald_active()
    checks.append(_check('hardware_protection', thermald and throttle is not None and trips > 0,
                         {'thermald': thermald, 'throttle_counter_ms': throttle, 'critical_trips': trips},
                         'thermald, the hardware throttle counters or the platform critical trips are not operational',
                         'sudo systemctl start thermald'))
    available = parallel._host_available()
    need = profile.host_reserve + profile.budget.memory_max
    checks.append(_check('host_memory', available >= need, {'available_gib': round(available / 2**30, 1),
                                                           'required_gib': round(need / 2**30, 1)},
                         'not enough host memory available for the HMA budget plus the 6 GiB reserve',
                         'close other applications'))
    why = containment.available()
    checks.append(_check('containment', not why, {'problem': why}, f'kernel containment unavailable: {why}'))
    ok, detail = _vaapi_probe(vaapi_env or {})
    checks.append(_check('media_driver', ok, {'detail': detail}, f'Intel media driver: {detail}',
                         'configure the qualified driver environment (vaapi_env) in render_profile.json'))
    report = {'ok': all(c['ok'] for c in checks), 'checks': checks, 'instructions': OWNER_INSTRUCTIONS,
              'checked_at': dt.datetime.now().isoformat(timespec='seconds')}
    return report


def hma_profile(vaapi_env):
    """The qualified HMA profile for production: VAAPI for footage, the in-run ceiling guard."""
    return dataclasses.replace(parallel.hardware_managed_adaptive(tuple(sorted(vaapi_env.items()))), guard=ceiling_guard)


# ---------------------------------------------------------------- status (dashboard)
def record(studio_dir, entry):
    path = Path(studio_dir) / STATUS
    try:
        runs = json.loads(path.read_text()).get('runs', [])
    except (OSError, ValueError):
        runs = []
    runs = (runs + [{'at': dt.datetime.now().isoformat(timespec='seconds'), **entry}])[-20:]
    tmp = path.with_name(f'.{STATUS}.part')
    tmp.write_text(json.dumps({'runs': runs}, indent=1, default=str))
    os.replace(tmp, path)


def status(studio_dir):
    sel = settings(studio_dir)
    report = prerequisites(sel['vaapi_env']) if sel['profile'] == 'hma' else None
    try:
        runs = json.loads((Path(studio_dir) / STATUS).read_text()).get('runs', [])
    except (OSError, ValueError):
        runs = []
    ready = report['ok'] if report else True
    return {'profile': sel['profile'], 'choices': CHOICES, 'changed_at': sel['changed_at'], 'reason': sel['reason'],
            'prerequisites': report, 'ready': ready,
            'state': ('ready' if ready else 'blocked: HMA jobs are refused until the prerequisite is met'),
            'last_runs': runs[-5:], 'instructions': OWNER_INSTRUCTIONS,
            'policy': 'docs/phase9/HMA_THERMAL_POLICY.md'}


# ---------------------------------------------------------------- the workflow entry points
@contextmanager
def cancellable():
    """SIGTERM becomes a clean interrupt while a job runs, so the scope is killed, finished windows are published and
    registered scratch is removed (a plain SIGTERM would end Python without any of that)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupt(signum, _frame):
        raise KeyboardInterrupt(f'cancelled by signal {signum}')
    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def render_episode(studio_dir, plan, workspace, production, mode, timing, words, records, casts=None, evidence=None):
    """Render every scene window of an episode with the owner's selected profile. HMA is refused (PrerequisiteError,
    nothing rendered) when its prerequisite is not met; a change during rendering stops it safely (completed windows
    cached). Returns {'complete', 'stopped', 'clips', 'profile', ...}. The result is persisted to
    <production>/render-<mode>.json before returning; assets must live in <workspace>/assets (checked up front)."""
    from . import episode
    missing = store_problems(workspace, records, casts)
    if missing:                                               # the planner re-verifies every asset in this store
        raise ValueError(f'assets are not in the workspace store {Path(workspace) / "assets"}: {missing}')
    sel = settings(studio_dir)
    if sel['profile'] == 'hma':
        report = prerequisites(sel['vaapi_env'])
        if not report['ok']:
            record(studio_dir, {'profile': 'hma', 'mode': mode, 'refused': True,
                                'problems': [c['problem'] for c in report['checks'] if not c['ok']]})
            raise PrerequisiteError(report)
        try:
            with cancellable():
                out = episode.render_hma(plan, workspace, production, mode, timing, words, records,
                                         hma_profile(sel['vaapi_env']), casts=casts, evidence=evidence)
        except KeyboardInterrupt as exc:
            record(studio_dir, {'profile': 'hma', 'mode': mode, 'complete': False, 'stopped': f'cancelled: {exc}'})
            raise
    else:
        try:
            with cancellable():
                out = episode.render_segments(plan, workspace, production, mode, timing, words, records,
                                              profile=FALLBACK[sel['profile']])
        except KeyboardInterrupt as exc:
            record(studio_dir, {'profile': sel['profile'], 'mode': mode, 'complete': False, 'stopped': f'cancelled: {exc}'})
            raise
        out['windows'] = out.get('segments', [])
    out['profile'] = sel['profile']
    report_file = persist_render(production, mode, out)
    emergency = (out.get('telemetry') or {}).get('emergency') or {}
    record(studio_dir, {'profile': sel['profile'], 'mode': mode, 'complete': out['complete'], 'stopped': out['stopped'],
                        'windows': len(out.get('windows') or []),
                        'cache_hits': sum(1 for w in out.get('windows') or [] if w.get('cache_hit')),
                        'emergency_peak_c': emergency.get('emergency_peak_c'),
                        'seconds_at_or_above_c': emergency.get('seconds_at_or_above_c'), 'report': report_file})
    return out


def store_problems(workspace, records, casts=None):
    """Asset ids whose record is not in <workspace>/assets: the HMA planner verifies every scene asset there, so a
    record from another store would only fail later, mid-plan. Returns the sorted missing ids (empty when fine)."""
    ids = set(records or {})
    for cast in (casts or {}).values():
        ids |= set(cast.get('records') or {})
    store = Path(workspace) / 'assets'
    return sorted(i for i in ids if not (store / i / 'asset.json').exists())


def persist_render(production_dir, mode, out):
    """The render result (clips, windows, telemetry, emergency thermal summary) written atomically to
    <production>/render-<mode>.json as soon as rendering returns, so the evidence survives a later stage failure."""
    path = Path(production_dir) / f'render-{mode}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.part')
    tmp.write_text(json.dumps({'at': dt.datetime.now().isoformat(timespec='seconds'), **out}, indent=1, default=str))
    os.replace(tmp, path)
    return str(path)


def finish(studio_dir, name, args, staging):
    """Soundtrack, assembly or phone copy with the selected profile: HMA runs it as a contained stage under the same
    controller and prerequisite guard; the fallbacks use the existing restricted path."""
    from . import episode
    sel = settings(studio_dir)
    if sel['profile'] == 'hma':
        report = prerequisites(sel['vaapi_env'])
        if not report['ok']:
            raise PrerequisiteError(report)
        with cancellable():
            result, _ = episode.contained_stage(name, args, staging, hma_profile(sel['vaapi_env']))
        return result
    if name == 'assemble':
        return episode.assemble(args['clips'], args['audio'], args['out'], args['total_frames'])
    if name == 'phone_copy':
        return {'file': str(episode.phone_copy(args['src'], args['out'], args['total_frames'], chunk=args.get('chunk', 180)))}
    if name == 'soundtrack':
        return episode.soundtrack(args['plan'], args['production'], args['scenes'], args['total_frames'])
    raise ValueError(f'unknown stage {name}')


def scratch_report(root='/dev/shm'):
    """Tmpfs scratch currently present (dashboard memory hygiene)."""
    dirs = list(Path(root).glob('scene91-*'))
    return {'folders': len(dirs), 'bytes': sum(f.stat().st_size for d in dirs for f in d.rglob('*') if f.is_file()),
            'free_gib': round(shutil.disk_usage(root).free / 2**30, 1)}
