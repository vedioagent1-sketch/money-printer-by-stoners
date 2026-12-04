"""The factory fixes its own code (owner, 4 Dec 2026: "it will automatically call the attached Claude or Codex and fix
itself, so next time it doesn't need to call them").

When a stage fails for good, the runner starts this fixer instead of only stopping (switches.self_fix, on by default).
1. The factory's code is copied to a temporary folder; the live factory is untouched.
2. The tests run once on the copy (the baseline).
3. Claude Code (Codex when Claude is not installed) gets the error and edits the COPY: the smallest fix of the cause,
   with a test that reproduces it. It answers NO_FIX when the cause is not code (a login, a limit, a judgement only the
   owner can make).
4. The tests run again. The fix is accepted only when no test that passed before fails now and none went missing.
   One more round with the failing tests if not.
5. Accepted: the changed files are backed up and copied into the live factory, the patch and a record are kept in
   outputs/_studio/selffix/, the video's timeline says what changed, and the stage tries again. The same error is
   fixed for every later video too.

Guard rails: only Python files of the stage code may change (never the engine core, publishing, accounts, limits,
security, the dashboard, settings or the review's scoring); a creative-review hold or a used-up picture allowance is
never "fixed" by code (technical holds still are); nothing is deleted; at most one fix per error per video and DAILY_CAP a day;
one fixer at a time. A fixer that never reports back frees its stage after WAIT_MINUTES (it tries again normally).
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AGENCY = Path(__file__).resolve().parents[1]           # work/agency_management
WORK = AGENCY.parent                                    # work/
NO_FIX_STAGES = {'upload', 'schedule'}                  # posting is never retried by a machine-made change
DAILY_CAP = 6
WAIT_MINUTES = 90
MAX_DIFF_LINES = 400
EDITABLE = ('agency_management/studio/', 'agency_management/sections/', 'agency_management/helpers/',
            'agency_management/tests/', 'comic/lib/')
PROTECTED = ('agency_management/studio/runner.py', 'agency_management/studio/runner_lock.py',
             'agency_management/studio/workers.py', 'agency_management/studio/selffix.py',
             'agency_management/studio/mechanic.py', 'agency_management/studio/config.py',
             'agency_management/studio/state.py', 'agency_management/studio/release.py',
             'agency_management/studio/platforms.py', 'agency_management/studio/preflight.py',
             'agency_management/studio/limits.py', 'agency_management/sections/ui/',
             'agency_management/sections/engine/', 'agency_management/tests/conftest.py',
             # the quality bar itself: the review's scoring and the profiles' pass marks
             'agency_management/sections/review/', 'agency_management/sections/setup/profile.py')
PROTECTED_WORDS = ('upload', 'publish', 'tiktok', 'credential', 'secret', 'token', 'security', 'account')
SKIP_DIRS = {'.venv', 'venv', '__pycache__', '.git', 'node_modules', '.pytest_cache'}


def _now() -> str:
    return dt.datetime.now().isoformat(timespec='seconds')


def signature(stage_id: str, error: str) -> str:
    """The same failure on another try or video has the same signature (numbers, paths and ids removed)."""
    text = re.sub(r'(?:/[\w.@~-]+)+|\b[A-Z]?\d[\d.:_-]*\b', '#', str(error or '').splitlines()[0] if error else '')
    return hashlib.sha256(f'{stage_id}|{text[:300]}'.encode()).hexdigest()[:16]


def editable(rel: str) -> bool:
    low = rel.lower()
    return (rel.endswith('.py') and rel.startswith(EDITABLE) and not rel.startswith(PROTECTED)
            and not any(w in Path(low).name for w in PROTECTED_WORDS))


def _home(studio_dir: Path) -> Path:
    d = Path(studio_dir) / 'selffix'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def _agent_cmd() -> tuple[str, list[str]] | None:
    try:
        from sections.platform.paths import add_import_paths
        add_import_paths()
        from platform_paths import binaries
        bins = binaries()
    except Exception:                       # noqa: BLE001 - no writer CLI known: no self-fix
        bins = {'claude': shutil.which('claude'), 'codex': shutil.which('codex')}
    found = _agents(bins)
    return found[0] if found else None


def _agents(bins: dict | None = None) -> list[tuple[str, list[str]]]:
    """Every installed writer, Claude first: when one is out of its limit the next one is asked."""
    if bins is None:
        try:
            from sections.platform.paths import add_import_paths
            add_import_paths()
            from platform_paths import binaries
            bins = binaries()
        except Exception:                   # noqa: BLE001
            bins = {'claude': shutil.which('claude'), 'codex': shutil.which('codex')}
    return [(k, [bins[k]]) for k in ('claude', 'codex') if bins.get(k)]


UNAVAILABLE = re.compile(r"hit your .{0,20}limit|usage limit|rate limit|quota|limit reached|not logged in|please log ?in|"
                         r"authentication|unauthori[sz]ed|credit balance", re.I)


def unavailable(answer: str) -> bool:
    """The writer did not work at all (limit, login): ask the next one instead of counting it as an answer."""
    return len(answer) < 600 and bool(UNAVAILABLE.search(answer))


# holds that are judgements, not bugs: the creative review's verdict and the owner's picture allowance
OWNER_HOLD = re.compile(r'^HELD: creative review|picture allowance is used up', re.I)


def start(cfg, video, stage, error: str) -> bool:
    """Start a fixer for this failed stage when allowed. True: the stage waits for it."""
    sid = stage['id']
    if os.environ.get('FACTORY_SELFFIX') or sid in NO_FIX_STAGES or _agent_cmd() is None:   # never inside a fixer's tests
        return False
    if OWNER_HOLD.search(str(error)):      # the quality bar or the owner's allowance working, not broken code: never
        return False                        # "fixed" by changing code (the review repair and the owner handle it)
    home = _home(cfg.studio_dir)
    lock = home / 'running.json'
    try:
        busy = json.loads(lock.read_text())
        if _alive(int(busy.get('pid', 0))):
            return False
    except (OSError, ValueError):
        pass
    today = dt.date.today().isoformat()
    if sum(1 for p in home.glob(f'{today}*.json')) >= DAILY_CAP:
        return False
    tried_path = video.dir / 'reports' / 'selffix.json'
    try:
        tried = json.loads(tried_path.read_text())
    except (OSError, ValueError):
        tried = {}
    sig = signature(sid, error)
    if sig in tried:
        return False
    tried[sig] = {'stage': sid, 'error': str(error)[:400], 'at': _now()}
    tried_path.parent.mkdir(parents=True, exist_ok=True)
    tried_path.write_text(json.dumps(tried, indent=1))
    log = open(video.dir / 'reports' / f'selffix-{sid}.log', 'a', encoding='utf-8')
    p = subprocess.Popen([sys.executable, '-m', 'studio.selffix', str(video.dir), sid, str(cfg.studio_dir)],
                         cwd=str(AGENCY), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True)
    lock.write_text(json.dumps({'pid': p.pid, 'video': video.id, 'stage': sid, 'at': _now()}))
    return True


# ------------------------------------------------------------------ the fixer process
def _copy(dest: Path) -> dict[str, str]:
    """Copy the editable code (and link everything else) into dest/work. Returns {rel: sha256} of the live files."""
    hashes = {}
    for child in WORK.parent.iterdir():                  # the project's other folders (plugins, outputs...) are shared
        if child.name != WORK.name and not (dest.parent / child.name).exists():
            (dest.parent / child.name).symlink_to(child)
    for child in WORK.iterdir():
        if child.name in ('agency_management', 'comic'):
            continue
        (dest / child.name).symlink_to(child)
    for top in ('agency_management', 'comic'):
        src = WORK / top
        if top == 'comic':
            (dest / 'comic').mkdir()
            for child in src.iterdir():
                if child.name != 'lib':
                    (dest / 'comic' / child.name).symlink_to(child)
            src, out = src / 'lib', dest / 'comic' / 'lib'
        else:
            out = dest / top
        shutil.copytree(src, out, symlinks=True, ignore=lambda d, names: [n for n in names if n in SKIP_DIRS])
    for f in _code_files(dest):
        hashes[f] = _sha(WORK / f)
    for venv in ('.venv', 'venv'):                       # the agency's own interpreter (if any) is shared, not copied
        if (WORK / 'agency_management' / venv).exists():
            (dest / 'agency_management' / venv).symlink_to(WORK / 'agency_management' / venv)
    return hashes


def _code_files(root: Path) -> list[str]:
    out = []
    for base in ('agency_management', 'comic/lib'):
        for p in (root / base).rglob('*.py'):
            if not set(p.relative_to(root).parts) & SKIP_DIRS and not p.is_symlink():
                out.append(p.relative_to(root).as_posix())
    return sorted(out)


def _sha(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ''


def run_tests(agency: Path, timeout=40 * 60) -> dict:
    p = subprocess.run([sys.executable, '-m', 'pytest', '-q', 'tests', '-p', 'no:cacheprovider', '-rf'],
                       cwd=str(agency), capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, 'FACTORY_SELFFIX': '1'})
    out = (p.stdout or '') + (p.stderr or '')
    failed = sorted(set(re.findall(r'^(?:FAILED|ERROR) (\S+)', out, re.M)))
    m = re.search(r'(\d+) passed', out)
    return {'passed': int(m.group(1)) if m else 0, 'failed': failed, 'tail': out[-3000:]}


def _prompt(stage: dict, error: str, log_tail: str, copy: Path, round_no: int, feedback: str) -> str:
    rules = ('Only edit Python files under studio/, sections/ (never sections/ui or sections/engine), helpers/, tests/ '
             f'and {copy / "comic" / "lib"}. Never edit: {", ".join(p.split("/", 1)[1] for p in PROTECTED)}, nor any file '
             'about uploading, publishing, accounts or security. Never delete files or tests, never loosen a test to make '
             'it pass, never weaken a quality check, a safety rule, the AI label or an owner rule written in a comment.')
    again = (f'\n\nYour first fix made these tests fail; fix that without loosening them:\n{feedback[-2500:]}'
             if round_no > 1 else '')
    return (f'You maintain a video factory. One of its stages failed and it must fix itself so this never happens again, '
            f'for this video or any later one. Work ONLY in this test copy of its code: {copy / "agency_management"} '
            f'(and {copy / "comic" / "lib"}). The live factory is not here.\n\nStage: {stage.get("id")} '
            f'(code: {stage.get("step")})\nError:\n{error[:3000]}\n\nEnd of the stage log:\n{log_tail[-3000:]}\n\n'
            'Find the root cause in the code and make the smallest change that removes it, then add or extend a test in '
            f'tests/ that fails without your fix. {rules}\n'
            'If the cause is not a code problem (a sign-in, a usage limit, the network, a missing file the owner must '
            'provide, or a creative judgement only the owner can make), change nothing and answer exactly '
            '"NO_FIX: <one plain sentence why>".\nOtherwise end your answer with one plain sentence for the owner that '
            'starts with "FIXED:" and says what was wrong and what now happens instead.' + again)


def _ask_agent(kind: str, base: list[str], prompt: str, copy: Path) -> str:
    agency = copy / 'agency_management'
    if kind == 'claude':
        cmd = [*base, '-p', '--model', os.environ.get('FACTORY_SELFFIX_MODEL', 'claude-sonnet-5-5'), '--effort', 'medium',
               '--allowedTools', 'Read', 'Edit', 'Write', 'Grep', 'Glob', '--permission-mode', 'acceptEdits',
               '--add-dir', str(copy / 'comic' / 'lib'), '--output-format', 'text']
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=45 * 60, cwd=str(agency))
    else:
        cmd = [*base, 'exec', '--sandbox', 'workspace-write', '--cd', str(agency), prompt]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=45 * 60, cwd=str(agency))
    return ((p.stdout or '') + ('\n' + p.stderr if p.returncode else '')).strip()


def _changes(copy: Path, hashes: dict[str, str]) -> tuple[list[str], list[str]]:
    """(changed or new .py files, problems). Deleted files and edits outside the editable code are problems."""
    now = set(_code_files(copy))
    changed, problems = [], []
    for rel in sorted(set(hashes) | now):
        if rel not in now:
            problems.append(f'{rel} was deleted')
        elif _sha(copy / rel) != hashes.get(rel):
            (changed if editable(rel) else problems).append(rel if editable(rel) else f'{rel} may not be changed')
    return changed, problems


def _diff(copy: Path, files: list[str]) -> str:
    out = []
    for rel in files:
        old = (WORK / rel).read_text(encoding='utf-8').splitlines(True) if (WORK / rel).is_file() else []
        new = (copy / rel).read_text(encoding='utf-8').splitlines(True)
        out += difflib.unified_diff(old, new, f'a/work/{rel}', f'b/work/{rel}')
    return ''.join(out)


def fix(video_dir: Path, sid: str, studio_dir: Path, *, agent=None, tests=run_tests) -> dict:
    """Run the whole fixer for one failed stage. Returns its record (also written to outputs/_studio/selffix/)."""
    from . import interventions
    from .state import Video
    v = Video(video_dir)
    st = v.load()
    stage = next(s for s in st['pipeline'] if s['id'] == sid)
    error = str(st['stages'][sid].get('error') or st['stages'][sid].get('last_error') or '')
    log = video_dir / 'reports' / f'{sid}.log'
    log_tail = log.read_text(encoding='utf-8', errors='replace')[-3000:] if log.is_file() else ''
    queue = (list(agent) if isinstance(agent, list) else [agent]) if agent else _agents()
    found = queue[0] if queue else None
    stamp = dt.datetime.now().strftime('%Y-%m-%dT%H%M%S')
    rec = {'video': v.id, 'stage': sid, 'error': error[:1500], 'started': _now(), 'agent': found and found[0]}
    tmp = Path(tempfile.mkdtemp(prefix='factory-selffix-'))
    try:
        copy = tmp / 'work'
        copy.mkdir()
        hashes = _copy(copy)
        before = tests(copy / 'agency_management')
        rec['tests_before'] = {'passed': before['passed'], 'failed': before['failed']}
        if not before['passed']:
            raise RuntimeError('the tests could not run in the test copy: ' + before.get('tail', '')[-300:])
        feedback, result = '', None
        for round_no in (1, 2):
            while True:
                answer = (found[2](_prompt(stage, error, log_tail, copy, round_no, feedback), copy) if len(found) > 2
                          else _ask_agent(found[0], found[1], _prompt(stage, error, log_tail, copy, round_no, feedback), copy))
                rec.setdefault('answers', []).append(f'[{found[0]}] ' + answer[-1500:])
                if not unavailable(answer) or _changes(copy, hashes)[0]:
                    break
                queue = queue[1:]
                if not queue:
                    break
                found = queue[0]                 # e.g. Claude's weekly limit is used up: Codex takes over
                rec['agent'] = found[0]
            if unavailable(answer) and not _changes(copy, hashes)[0]:
                result = ('unavailable', 'no fixer could be reached: ' + answer.strip().splitlines()[0][:200])
                break
            changed, problems = _changes(copy, hashes)
            if 'NO_FIX' in answer and not changed:
                result = ('no_fix', answer.split('NO_FIX', 1)[1].lstrip(': ').splitlines()[0][:300])
                break
            if problems or not changed:
                result = ('rejected', '; '.join(problems) or 'no code was changed')
                break
            patch = _diff(copy, changed)
            if patch.count('\n') > MAX_DIFF_LINES:
                result = ('rejected', f'the change is too large ({patch.count(chr(10))} lines)')
                break
            after = tests(copy / 'agency_management')
            broke = sorted(set(after['failed']) - set(before['failed']))
            if not broke and after['passed'] >= before['passed']:
                summary = next((ln.split('FIXED:', 1)[1].strip() for ln in reversed(answer.splitlines())
                                if 'FIXED:' in ln), 'the code was fixed')
                result = ('fixed', summary[:300])
                rec.update(files=changed, tests_after={'passed': after['passed'], 'failed': after['failed']})
                break
            feedback = 'Newly failing: ' + ', '.join(broke) + '\n' + after['tail']
            result = ('tests_failed', f"the fix broke {len(broke) or 'some'} test(s): {', '.join(broke)[:200]}")
        kind, why = result or ('rejected', 'no answer')
        if kind == 'fixed':
            moved = [rel for rel in rec['files'] if _sha(WORK / rel) != hashes.get(rel, '')]
            if moved:                                    # someone changed the live code meanwhile: never overwrite it
                kind, why = 'rejected', 'the live code changed during the fix: ' + ', '.join(moved)
            else:
                backup = Path(studio_dir) / 'backups' / f'selffix-{stamp}'
                for rel in rec['files']:
                    if (WORK / rel).is_file():
                        (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(WORK / rel, backup / rel)
                (_home(studio_dir) / f'{stamp}.diff').write_text(_diff(copy, rec['files']), encoding='utf-8')
                for rel in rec['files']:
                    (WORK / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(copy / rel, WORK / rel)
                rec['backup'] = str(backup)
        rec.update(result=kind, why=why, ended=_now())
        if kind == 'fixed':
            interventions.record(video_dir, 'self_fix', f'{sid} failed and the factory fixed its own code: {why} '
                                 f'(changed {", ".join(Path(f).name for f in rec["files"])}; all tests pass). '
                                 'Trying again.', by='factory (self-fix)')

            def again(cur):
                cur['stages'][sid].update(status='pending', attempts=0, retry_at=None, wait_reason=None, error=None,
                                          mechanic=False)
                cur['status'] = 'pending'
            v.update(again)
        else:
            interventions.record(video_dir, 'self_fix_failed', f'{sid} failed; the factory tried to fix its own code '
                                 f'but could not ({why}). It waits for the owner.', by='factory (self-fix)')
            _give_up(v, sid, f'{error[:1500]}\n\nSelf-fix: {why}')
    except Exception as exc:                       # noqa: BLE001 - the fixer must never leave the stage stuck
        rec.update(result='error', why=f'{type(exc).__name__}: {exc}'[:500], ended=_now())
        _give_up(v, sid, f'{error[:1500]}\n\nSelf-fix could not run: {rec["why"]}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        (_home(studio_dir) / f'{stamp}.json').write_text(json.dumps(rec, indent=1, ensure_ascii=False))
        lock = _home(studio_dir) / 'running.json'
        try:
            if json.loads(lock.read_text()).get('pid') == os.getpid():
                lock.unlink()
        except (OSError, ValueError):
            pass
    return rec


def _give_up(v, sid: str, error: str) -> None:
    def fn(cur):
        cur['stages'][sid].update(status='failed', retry_at=None, wait_reason=None, error=error[:2000], ended=_now())
        cur['status'] = 'failed'
    v.update(fn)


if __name__ == '__main__':
    fix(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
