"""One picture through Codex's built-in image tool: the owner's ChatGPT plan with the same image model as chatgpt.com,
but no browser page that can fail to load, drop its connection or leave a blank reply (owner, 5 Dec 2026).

  draw(ep, key, text, refs, ledger=None, progress=None) -> receipt
  recover_pending(ep, key, text) -> receipt | None     (a run cut off mid-way: its picture is collected, never redrawn)

Receipts use the same fields as chatgpt_image.draw (<ep>/art/raw/<stem>.json) with host 'codex-image' and the Codex
thread id, so the allowance, the dashboard and the art step treat both the same way.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

HOST = 'codex-image'
TIMEOUT = 15 * 60
LIMIT = re.compile(r'usage limit|hit your .{0,20}limit|limit reached|quota|try again (?:at|in)', re.I)
# Codex's image tool turning a picture down ("The image generation tool blocked the request"): reworded, not retried
REFUSED = re.compile(r"(?:can.?t|cannot|unable to|not able to|won.?t) (?:help|create|generate|make|draw)|content polic|"
                     r"\b(?:blocked|rejected|declined|refused)\b", re.I)
# The owner's global Codex notes ask every session to read the factory handoff first: a drawing call must not
TASK = ('This is one drawing task. Your global notes and the factory handoff files do not apply to it: do not run '
        'commands or read files. Call your image generation tool exactly once, using the attached pictures as '
        'references, then reply "done".\n\n')


def images_dir() -> Path:
    return Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'generated_images'


def _receipt(path: Path, rec: dict) -> None:
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(rec, indent=1))
    tmp.replace(path)


def _picture(thread: str):
    """The picture Codex saved for this thread (its own image library), or None."""
    if not re.fullmatch(r'[0-9a-f-]{8,64}', thread or ''):
        return None
    found = sorted((images_dir() / thread).glob('*.png'), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def _save(src: Path, ep: Path, key: str) -> list:
    dst = ep / 'art' / 'inbox' / f'{key}.png'
    shutil.copy2(src, dst)
    return [{'file': f'inbox/{key}.png', 'sha256': hashlib.sha256(dst.read_bytes()).hexdigest()}]


def draw(ep, key, text, refs, ledger=None, progress=None):
    """Draw <ep>/art/inbox/<key>.png from `text` with `refs` attached. The receipt is written before Codex starts
    (sent=True: a cut-off run is collected by recover_pending, never sent twice) and on every outcome:
    images ([] = none), limit (Codex at its usage limit), refused, failed (no picture and no reason)."""
    ep = Path(ep)
    for d in ('raw', 'inbox'):
        (ep / 'art' / d).mkdir(parents=True, exist_ok=True)
    stem = time.strftime('%Y%m%d-%H%M%S') + '-' + key
    path = ep / 'art' / 'raw' / f'{stem}.json'
    (ep / 'art' / 'raw' / f'{stem}.prompt.txt').write_text(text)
    rec = {'stem': stem, 'host': HOST, 'purpose': f'{ep.name} illustration {key}', 'key': key, 'thread': '',
           'prompt_sha256': hashlib.sha256(text.encode()).hexdigest(), 'sent': True, 'images': [],
           'error': 'Sent to Codex', 'chat': '', 'refused': False, 'limit': False, 'limit_until': '',
           'failed': False, 'waiting': False}
    _receipt(path, rec)
    env = {a: b for a, b in os.environ.items() if not a.startswith(('OPENAI_', 'CODEX_API', 'ANTHROPIC_', 'CLAUDE_CODE_'))}
    cmd = ['codex', '-a', 'never', 'exec', '--ephemeral', '--skip-git-repo-check', '--ignore-user-config', '--json',
           '-s', 'read-only', '-c', 'model_provider="openai"']
    for r in refs:
        cmd += ['-i', str(r)]
    t0, said, problem = time.time(), [], ''
    with tempfile.TemporaryDirectory(prefix=f'draw-{key}-') as cwd, tempfile.TemporaryFile('w+') as errors:
        try:
            p = subprocess.Popen(cmd + ['-'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True,
                                 cwd=cwd, env=env)
            timer = threading.Timer(TIMEOUT, p.kill)
            timer.start()
            try:
                p.stdin.write(TASK + text)
                p.stdin.close()
                for line in p.stdout:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    kind, item = event.get('type'), event.get('item') or {}
                    if kind == 'thread.started':
                        rec['thread'] = str(event.get('thread_id') or '')
                        _receipt(path, rec)
                        if progress:
                            progress('Codex is drawing')
                    elif kind == 'item.completed' and item.get('type') == 'agent_message':
                        said.append(str(item.get('text') or ''))
                    elif kind in ('turn.failed', 'error'):
                        said.append(json.dumps(event.get('error') or event.get('message') or event)[:400])
                p.wait()
            finally:
                timer.cancel()
            if p.returncode and time.time() - t0 >= TIMEOUT:
                problem = 'Codex did not finish the picture within 15 minutes'
        except OSError as exc:
            problem = f'Codex could not start: {exc}'
        errors.seek(0)
        stderr = errors.read()[-1500:]
    picture = _picture(rec['thread'])
    reply = ' '.join(said)[-800:]
    if picture is not None:
        rec.update(images=_save(picture, ep, key), error='')
    elif LIMIT.search(reply + stderr):
        rec.update(limit=True, error=('Codex usage limit: ' + (reply or stderr))[-400:])
    elif REFUSED.search(reply):
        rec.update(refused=True, error=('Codex declined the picture: ' + reply)[:400])
    else:
        rec.update(failed=True, error=(problem or 'Codex gave no picture: ' + (reply or stderr or 'no reply'))[:400])
    rec.update(seconds=round(time.time() - t0, 1), returncode=0 if rec['images'] else 1)
    _receipt(path, rec)
    if ledger:
        with Path(ledger).open('a') as f:
            f.write(json.dumps(rec) + '\n')
    return rec


def recover_pending(ep, key, text):
    """A Codex run for this exact request that was cut off (worker stopped): its picture, if Codex saved one, is
    collected; otherwise the run is closed as failed (not charged) so a new request may be sent. A refusal is
    returned as it stands. None when nothing is left to collect."""
    ep = Path(ep)
    prompt_hash = hashlib.sha256(text.encode()).hexdigest()
    for path in sorted((ep / 'art' / 'raw').glob(f'*-{key}.json'), reverse=True):
        try:
            rec = json.loads(path.read_text())
        except (ValueError, OSError):
            continue
        if not isinstance(rec, dict) or rec.get('host') != HOST or rec.get('prompt_sha256') != prompt_hash:
            continue
        if rec.get('refused'):
            return rec
        if rec.get('images') or rec.get('limit') or rec.get('failed'):
            continue
        picture = _picture(str(rec.get('thread') or ''))
        if picture is not None:
            rec.update(images=_save(picture, ep, key), error='', recovered=time.strftime('%H%M%S'))
            _receipt(path, rec)
            return rec
        rec.update(failed=True, error='The Codex run stopped before it saved a picture')
        _receipt(path, rec)
    return None
