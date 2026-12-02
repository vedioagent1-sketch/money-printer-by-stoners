"""Dashboard routes media."""


import re
import os
import subprocess
from pathlib import Path
from onboarding import web
from onboarding.store import Store


from typing import Any


from .shared import ROOT, FF, HIDDEN_WINDOW, jload
from . import context as ctx


def find_folder(vid: Any) -> Any:
    hits = sorted(ctx.daily().glob(f'*/{vid}')) or sorted((ctx.extra()).glob(f'*/{vid}'))
    return hits[-1] if hits else None


def section_video_folder(video_id: Any) -> Any:
    if web.PILOT_ID.fullmatch(video_id):
        store = Store()
        for channel in store.channels():
            path = store.channel_dir(channel.niche) / 'pilots' / video_id
            if path.is_dir() and path.resolve().is_relative_to(store.root.resolve()):
                return path
        return None
    if not re.fullmatch(r'[SL]\d{8}(?:_\d+)?(?:_[A-Z]{2})?', video_id):
        return None
    folders = [*ctx.daily().glob(f'*/{video_id}'), *ctx.extra().glob(f'*/{video_id}'), ctx.tiktok() / video_id]
    return next((folder for folder in reversed(folders) if folder.is_dir()), None)


def frame(day: Any, vid: Any, sheet: Any = False) -> Any:
    f = ctx.daily() / day / vid
    if not (f / 'video.mp4').exists():   # special videos and German TikToks live elsewhere
        f = (ctx.extra() / day / vid) if (ctx.extra() / day / vid).exists() else ctx.tiktok() / vid
    video = f / 'video.mp4'
    out = f / ('dash_sheet.jpg' if sheet else 'dash_frame.jpg')
    if not video.exists():
        return None
    if not out.exists() or out.stat().st_mtime < video.stat().st_mtime:
        long = vid.startswith('L')
        vf = (f'fps=1/{30 if long else 3.5},scale={320 if long else 216}:-1,tile={4 if long else 6}x{3 if long else 2}' if sheet
              else 'scale=360:-1')
        args = [str(FF), '-hide_banner', '-loglevel', 'error', '-y'] + ([] if sheet else ['-ss', '0.6']) + \
               ['-i', str(video), '-vf', vf, '-frames:v', '1', str(out)]
        subprocess.run(args, timeout=180, creationflags=HIDDEN_WINDOW)
    return out.read_bytes() if out.exists() else None


def flow_data(folder: Any) -> Any:
    from .reports import stage_name
    st = jload(folder / 'state.json') or {}
    stages = []
    for spec in st.get('pipeline', []):
        key = spec['id']
        run = st.get('stages', {}).get(key, {})
        files = [{'name': name, 'ready': (folder / name).is_file()} for name in spec.get('outputs', [])]
        stages.append(dict(id=key, name=stage_name(key), status=run.get('status') or 'pending',
                           needs=spec.get('needs', []), files=files, note=run.get('wait_reason') or run.get('error') or run.get('note'),
                           started=run.get('started'), ended=run.get('ended')))
    base = ROOT / 'work' / 'sources' / ('pro_' + folder.name.lower())
    plan = (jload(folder / 'plan.json') or {}).get('beats', [])
    picks = (jload(folder / 'visuals.json') or {}).get('beats', [])
    gallery: list[dict[str, Any]] = []
    count = 0
    for d in sorted(base.glob('b[0-9]*'), reverse=True):
        if not re.fullmatch(r'b\d+', d.name):
            continue
        shot = int(d.name[1:])
        images = sorted(d.glob('*.jpg'), reverse=True)
        count += len(images)
        if images and len(gallery) < 8:
            cue = plan[shot-1] if 0 < shot <= len(plan) else {}
            gallery.append(dict(shot=shot, cue=cue.get('still_query',''), image=f'/source-image/{folder.name}/{d.name}/{images[0].name}'))
    selected: list[dict[str, Any]] = []
    for i, beat in enumerate(picks):
        if beat.get('still') and len(selected) < 8:
            selected.append(dict(shot=i+1, cue=beat.get('text',''), image=f'/source-image/{folder.name}/selected/{i}'))
    clips = sum(1 for _ in (base / 'footage').glob('*.mp4'))
    records = jload(base / 'footage' / 'Footage_Record.json') or []
    samples = [dict(query=c.get('query'), source=c.get('id','').split('_')[0],
                    url=f"/source-clip/{folder.name}/{c['file']}") for c in records
               if re.fullmatch(r'f_[a-f0-9]+\.mp4', c.get('file','')) and (base / 'footage' / c['file']).is_file()]
    return dict(stages=stages, activity=jload(folder / 'visual_activity.json'), candidates=gallery, samples=samples[-4:],
                selected=selected, stills=count, clips=clips, shots=len(plan), matched=sum(
                    bool(b.get('still') or b.get('clip')) for b in picks))


def flow_image(folder: Any, group: Any, key: Any) -> Any:
    from io import BytesIO
    from PIL import Image
    sources = (ROOT / 'work' / 'sources').resolve()
    if group == 'selected' and key.isdecimal() and len(key) <= 5:
        beats = (jload(folder / 'visuals.json') or {}).get('beats', [])
        if int(key) >= len(beats) or not beats[int(key)].get('still'):
            return None
        path = Path(beats[int(key)]['still'])
    elif re.fullmatch(r'b\d{2,5}', group) and re.fullmatch(r'[\w.-]+\.jpg', key, re.I):
        path = sources / ('pro_' + folder.name.lower()) / group / key
    else:
        return None
    if not path.resolve().is_relative_to(sources) or not path.is_file():
        return None
    try:
        with Image.open(path) as im:
            im.thumbnail((320, 180))
            buf = BytesIO()
            im.convert('RGB').save(buf, 'JPEG', quality=75)
            return buf.getvalue()
    except (OSError, ValueError):
        return None


class MediaRoutes:
    def preview(self: Any, folder: Any, path: Any = None, *, content_type: Any = 'video/mp4') -> Any:
        path = path or folder / 'video.mp4'
        if not path.is_file():
            return self.send_error(404)
        with path.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            start, end = 0, size - 1
            requested = self.headers.get('Range')
            if requested:
                match = re.fullmatch(r'bytes=(\d*)-(\d*)', requested)
                if match and any(match.groups()):
                    left, right = match.groups()
                    start = int(left) if left else max(0, size - int(right))
                    end = min(end, int(right)) if left and right else end
                else:
                    start = size
                if start > end:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.end_headers()
                    return
            self.send_response(206 if requested else 200)
            self.send_header('Content-Type', content_type)
            self.send_header('Accept-Ranges', 'bytes')
            if requested:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            remaining = end - start + 1
            self.send_header('Content-Length', str(remaining))
            self.end_headers()
            stream.seek(start)
            try:
                while remaining > 0:
                    chunk = stream.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def download(self: Any, day: Any, vid: Any) -> Any:
        """The finished MP4 of a special (extra) Short, as a file download."""
        import re as _re
        f = ctx.extra() / day / vid / 'video.mp4'
        if not (_re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) and _re.fullmatch(r'[SL]\d{8}_\d+', vid) and f.exists()):
            self.send_response(404); self.end_headers(); return
        title = (jload(f.parent.parent / 'jobs' / f'{vid}.json', {}) or {}).get('title', vid).replace('#Shorts', '')
        name = (_re.sub(r'[^A-Za-z0-9]+', '_', title).strip('_')[:60] or vid) + '.mp4'
        self.send_response(200)
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Content-Length', str(f.stat().st_size))
        self.send_header('Content-Disposition', f'attachment; filename="{name}"')
        self.end_headers()
        with f.open('rb') as fh:
            while chunk := fh.read(1 << 20):
                self.wfile.write(chunk)
