"""Supervised, isolated, opt-in CLI for synthetic conformance scenes."""
import argparse
from contextlib import ExitStack, contextmanager
import functools
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from . import containment
from .assets import verify as verify_assets
from .cache import Cache, file_lock, key_for
from .cinematic import PROFILE as CINEMATIC, validate as validate_cinematic
from .schema import validate
from .supervisor import Policy, cooldown, group_members, supervise

ACTIVE='.scene91-active'
SCRATCH_ROOT=Path('/dev/shm')        # tmpfs: worker output pages are charged to the scope's memory.max
MIN_FREE_DISK=2*1024**3              # free space required on the cache filesystem before any encode
LOCK_DIR=Path(os.environ.get('XDG_RUNTIME_DIR') or '/dev/shm')


def free_space_problem(cache_root, scratch_root, scratch_need):
    """Disk-space admission (fail closed): room for staging and the published clip, and for the tmpfs scratch."""
    if shutil.disk_usage(cache_root).free<MIN_FREE_DISK:
        return f'less than {MIN_FREE_DISK//2**30} GiB free under {cache_root}'
    if shutil.disk_usage(scratch_root).free<scratch_need:
        return f'less than {scratch_need//2**20} MiB free in {scratch_root}'
    return None


@contextmanager
def exclusive(lock_dir=None):
    """One restricted render at a time for this user, across workspaces; a second one is refused, not queued."""
    path=Path(lock_dir or LOCK_DIR)/'scene91-restricted.lock'
    with path.open('a+b') as handle, ExitStack() as stack:
        try:
            stack.enter_context(file_lock(handle, blocking=False))
        except BlockingIOError:
            raise RuntimeError('another restricted scene render is running') from None
        yield
FAULT='.scene91-render-fault'


def engine_id():
    import numpy
    import PIL
    here=Path(__file__).parent
    revisions=[hashlib.sha256((here/name).read_bytes()).hexdigest() for name in ('schema.py','compositor.py','cinematic.py')]
    return [*revisions, numpy.__version__, PIL.__version__,
            subprocess.check_output(['ffmpeg','-version'],text=True).splitlines()[0]]


def _write_active(workspace, record):
    tmp=workspace/f'{ACTIVE}.tmp'
    tmp.write_text(json.dumps(record))
    os.replace(tmp,workspace/ACTIVE)


def recover(workspace, members=group_members, cmdline=lambda pid: (Path('/proc')/str(pid)/'cmdline').read_bytes(),
            find=containment.find):
    """An active marker left behind means the previous run was force-terminated (supervisor killed, power cut). A
    scope it recorded that still holds processes is killed with cgroup.kill (the unit name is unique to that run, so
    nothing else can be hit) and must then be empty; the next encode needs a thermal cooldown like any other fault."""
    marker=workspace/ACTIVE
    if not marker.exists():
        return None
    try:
        record=json.loads(marker.read_text())
        group=int(record.get('group') or 0)
        unit=record.get('unit')
    except (OSError,ValueError,AttributeError):
        group,unit=0,None
    outcome='interrupted'
    scope=find(unit) if unit else None
    if scope is not None and scope.procs():
        scope.kill()                         # raises, keeping the marker, if the scope cannot be emptied
        outcome='interrupted: killed the leftover scope '+unit
    survivors=[]
    for pid in (members(group) if group else []):
        try:
            if str(workspace).encode() in cmdline(pid):
                survivors.append(pid)
        except OSError:
            continue
    if survivors:
        raise RuntimeError(f'worker from an interrupted run is still running: {survivors}')
    (workspace/FAULT).touch()
    marker.unlink()
    return outcome


def render(scene_file, mode, workspace, handles=(), encode=supervise, profile=None, cool=None):
    """profile=None: the qualified default. A Profile (profiles.RESTRICTED) is opt-in and changes only the budget,
    the thermal policy, the cooldown before each encode and exclusivity; every other safeguard is unchanged."""
    if profile is None:
        return _render(scene_file,mode,workspace,handles,encode,None,cool)
    if profile.exclusive:
        with exclusive():
            return _render(scene_file,mode,workspace,handles,encode,profile,cool)
    return _render(scene_file,mode,workspace,handles,encode,profile,cool)


def _render(scene_file, mode, workspace, handles, encode, profile, cool):
    if scene_file.stat().st_size>128_000:
        raise ValueError('serialized scene exceeds size budget')
    scene=json.loads(scene_file.read_bytes())
    workspace=Path(workspace).resolve()
    cinematic=scene.get('profile')==CINEMATIC
    store=workspace/'assets'
    if cinematic:                 # Phase 9.2: validated against the asset store, rights and digests checked
        validate_cinematic(scene,verify_assets(store,scene['rights']['assets']))
    else:
        validate(scene)
    width,height=scene['canvas']
    if mode=='delivery':
        width,height=width*2,height*2
    if mode not in ('preview','delivery') or width*height>1080*1920:
        raise ValueError('mode or output size outside CPU profile')
    span=scene.get('window',scene['frames'])            # a cinematic-v1 segment renders only its window
    expected=span[1]-span[0]
    if not workspace.is_dir() or not (workspace/'.scene91-isolated').is_file():
        raise ValueError('workspace must be an explicitly marked isolated directory')
    cache=Cache(workspace/'cache')
    key=key_for(scene,mode,engine_id(),handles)

    def rights():
        # synthetic-v1 admits no external assets; cinematic-v1 re-checks every asset's rights record and bytes
        current=json.loads(scene_file.read_bytes())
        if cinematic:
            validate_cinematic(current,verify_assets(store,current['rights']['assets']))
        else:
            validate(current)
        if current!=scene:
            raise ValueError('scene inputs changed')

    def verify(clip):
        run=subprocess.run(['ffprobe','-v','error','-threads','1','-select_streams','v:0','-count_frames','-show_entries',
                            'stream=width,height,nb_read_frames','-of','json',str(clip)],capture_output=True,text=True,timeout=10)
        if run.returncode:
            raise ValueError('cached or staged video cannot be decoded')
        streams=json.loads(run.stdout)['streams']
        if streams!=[{'width':width,'height':height,'nb_read_frames':str(expected)}]:
            raise ValueError('decoded output does not match frame and geometry contract')

    with cache.lock('worker'):
        old=cache.adopt(key,rights,verify)
        if old:
            return {'key':key,'clip':str(old),'cache_hit':True}
        fault=workspace/FAULT
        recover(workspace)
        if fault.exists():
            cooldown()
            fault.unlink()
        budget=profile.budget if profile else containment.Budget()
        problem=free_space_problem(cache.root,SCRATCH_ROOT,budget.memory_max)
        if problem:
            raise RuntimeError(f'disk-space admission refused: {problem}')
        cooled=None
        if profile:
            cooled=(cool or cooldown)(below=profile.cooldown_below,hold=profile.cooldown_hold,timeout=profile.cooldown_timeout)
            encode=functools.partial(encode,budget=profile.budget,policy=Policy(**profile.policy))
        token,staging=cache.reserve(key)
        try:
            # Freeze the source bytes supplied to the child.
            (staging/'scene.json').write_text(json.dumps(scene))
            record={'key':key,'group':None,'unit':None}

            def note(**changes):
                record.update(changes)
                _write_active(workspace,record)
            note()
            if not SCRATCH_ROOT.is_dir():
                raise containment.ContainmentUnavailable(f'{SCRATCH_ROOT} (tmpfs scratch) is unavailable')
            scratch=Path(tempfile.mkdtemp(prefix='scene91-',dir=SCRATCH_ROOT))
            try:
                try:
                    metrics=encode([sys.executable,'-m','studio.scene91.compositor',str(staging/'scene.json'),
                                    str(scratch/'scene.mp4'),mode,*(['--assets',str(store)] if cinematic else [])],
                                   staging,scratch=scratch,
                                   on_scope=lambda unit: note(unit=unit),on_start=lambda pid: note(group=pid))
                except BaseException:
                    fault.touch()         # the active marker stays: the next run checks its scope/group is gone
                    raise
                shutil.copyfile(scratch/'scene.mp4',staging/'scene.mp4')     # publish fsyncs it
            finally:
                shutil.rmtree(scratch,ignore_errors=True)
            (workspace/ACTIVE).unlink()
            (staging/'scene.json').unlink()
            clip=cache.publish(key,token,rights,verify)
            return {'key':key,'clip':str(clip),'cache_hit':False,'telemetry':metrics,
                    'profile':profile.name if profile else 'default','cooldown_before_s':cooled}
        finally:
            cache.cancel(key,token)


def peak_temperature(record):
    samples=(record.get('telemetry') or {}).get('samples') or []
    return max((s['temperature'] for s in samples if s.get('temperature') is not None),default=None)


def render_sequence(scene_files, mode, workspace, profile, render_one=None):
    """Segmented rendering: independent scene renders, each after the profile's cooldown, cached per scene. A
    sequence never escalates: once a scene peaked at or above the profile's escalation limit, or any scene failed,
    no further scene starts. Completed scenes stay cached, so a later run resumes from the first missing one."""
    render_one=render_one or functools.partial(render,profile=profile)
    done=[]
    for path in scene_files:
        try:
            record=render_one(Path(path),mode,workspace)
        except Exception as exc:                   # recorded; the scene's own safeguards already stopped it
            return {'complete':False,'stopped':f'{Path(path).name}: {exc if isinstance(exc,ValueError) else (exc.args[0] if exc.args else exc)}','scenes':done}
        record['scene']=Path(path).name
        record['peak_c']=peak_temperature(record)
        done.append(record)
        if record['peak_c'] is not None and record['peak_c']>=profile.escalation_stop_c:
            return {'complete':False,'stopped':f'{record["scene"]} peaked at {record["peak_c"]} C: no escalation',
                    'scenes':done}
    return {'complete':True,'stopped':None,'scenes':done}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('scene',type=Path)
    parser.add_argument('mode',choices=['preview','delivery'])
    parser.add_argument('workspace',type=Path)
    args=parser.parse_args()
    print(json.dumps(render(args.scene,args.mode,args.workspace)))


if __name__=='__main__':
    main()
