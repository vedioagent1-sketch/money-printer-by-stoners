"""One ffmpeg renderer for both Comic Consequences formats, from the same pictures, clips, narration and word timings.

  layout "long"  1920x1080: pictures full frame with a slow camera move, clips, chapter title cards.
  layout "short" 1080x1920: the FULL landscape picture in the middle (nothing cropped away) over a blurred, darkened
                 copy of itself; hook title at the top; captions under the picture.

Both: word-by-word captions (white, black outline, the spoken word on a red box), slam-in callout words, a quiet
procedural music bed under the narration, loudness -14 LUFS.

  python ffrender.py spec.json

spec = {"layout": "long"|"short", "out": "...mp4", "narration": "...wav", "words": "...json" | [...],
        "shots": [{"src": "...png|mp4", "start": s, "end": e, "move": "in|out|left|right|up"}],
        "titles": [{"text": "...", "start": s, "end": e, "pos": "top|center"}],
        "callouts": [{"text": "MINE!", "at": s, "dur": 1.2, "color": "#E3342F"}],
        "music": {"freqs": [146.8, 174.6, 220.0], "gain_db": -24}}
Times are seconds on the output timeline (narration already paced). Words: [{"word", "start", "end"}].
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

FPS = 30
LIBASS_SCALE = 0.877      # libass draws Anton ~12 % narrower than the PIL measurement (calibrated 2 Dec 2026)
RED = '#E3342F'
SIZES = {'long': (1920, 1080), 'short': (1080, 1920)}


MEMORY_CAP = '6G'         # one ffmpeg may never take the whole machine (2 Dec 2026: an uncapped one reached 21.5 GB
                          # and the kernel killed ChatGPT, the browser and the engine along with it)


def _capped():
    """systemd-run --user --scope when this machine has it, so a runaway ffmpeg is stopped alone."""
    global _CAP
    if _CAP is None:
        try:
            ok = subprocess.run(['systemd-run', '--user', '--scope', '-q', '-p', f'MemoryMax={MEMORY_CAP}', 'true'],
                                capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        _CAP = ['systemd-run', '--user', '--scope', '-q', '-p', f'MemoryMax={MEMORY_CAP}', '-p', 'MemorySwapMax=1G'] if ok else []
    return _CAP


_CAP = None


def ff_filter_path(p):
    """A path inside an ffmpeg filter (ass=, fontsdir=): forward slashes, ':' and quotes escaped - a Windows path
    like C:\\Users\\... otherwise breaks the filter graph."""
    return Path(p).as_posix().replace('\\', '/').replace(':', r'\:').replace("'", r"\'")


def ff_list_line(p):
    """One line of an ffmpeg concat list, safe for spaces, quotes and Windows paths."""
    return "file '" + Path(p).as_posix().replace("'", "'\\''") + "'\n"


def run(cmd):
    p = subprocess.run([*_capped(), *cmd], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(' '.join(map(str, cmd))[:300] + '\n' + p.stderr[-1500:])


def ass_color(hexrgb, alpha=0):
    r, g, b = hexrgb[1:3], hexrgb[3:5], hexrgb[5:7]
    return f'&H{alpha:02X}{b}{g}{r}'.upper().replace('&H', '&H', 1)


def ts(t):
    t = max(0.0, t)
    return f'{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}'


# ------------------------------------------------------------------ pictures
def shot_clip(shot, layout, tmp, i):
    """One shot as a silent 30 fps clip of exactly its duration."""
    W, H = SIZES[layout]
    dur = max(0.2, shot['end'] - shot['start'])
    n = max(1, round(dur * FPS))
    out = tmp / f'shot{i:04d}.mp4'
    src = Path(shot['src'])
    move = shot.get('move', 'in')
    z0, z1 = {'in': (1.0, 1.10), 'out': (1.10, 1.0)}.get(move, (1.06, 1.06))
    dx = {'left': 1, 'right': -1}.get(move, 0)
    dy = {'up': 1}.get(move, 0)
    zexpr = f'{z0}+({z1}-{z0})*on/{n}'
    xexpr = f'(iw-iw/zoom)/2+{dx}*(iw-iw/zoom)*0.45*(on/{n}-0.5)'
    yexpr = f'(ih-ih/zoom)/2+{dy}*(ih-ih/zoom)*0.45*(0.5-on/{n})'
    still = src.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp')
    if shot.get('safe_frame'):
        # The foreground always fits; only its soft backdrop may crop. No face detection guess or camera punch
        # can remove pixels from this source, and generated action clips keep their original camera.
        title_band = round(H * .16) if layout == 'long' and shot.get('title_band') else 0
        box_h = H - title_band if layout == 'long' else round(W * 2 / 3)
        y = f'{title_band}+({box_h}-h)/2' if layout == 'long' else str(round(H * .30)) + '+(' + str(box_h) + '-h)/2'
        motion = shot.get('hold_action') if not still else None
        if still:
            inp = ['-loop', '1', '-framerate', str(FPS), '-i', str(src)]
        else:
            inp = ([] if motion else ['-stream_loop', '-1']) + ['-i', str(src)]
        timeline = (f'trim=duration={motion:.6f},setpts=PTS-STARTPTS,'
                    f'tpad=stop_mode=clone:stop_duration={dur:.6f},' if motion else '')
        fg = f'scale={W}:{box_h}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1'
        if still:
            # A still never freezes (judge-video: frozen shots read as a slideshow): the whole picture slowly pushes
            # in or pulls back while staying inside the frame, so no pixel of it is ever cropped. Later views of a
            # long-held picture start at a clearly different size, which reads as a cut to a new framing.
            a, b = ((0.93, 1.0), (0.84, 0.92), (1.0, 0.92))[int(shot.get('view') or 0) % 3]
            k = f'({a}+{b - a:.2f}*n/{max(1, n - 1)})'                      # the last frame reaches b exactly
            fg = (f"scale=w='trunc({W}*{k}/2)*2':h='trunc({box_h}*{k}/2)*2':force_original_aspect_ratio=decrease"
                  f':eval=frame,setsar=1')
        expr = (f'[0:v]fps={FPS},{timeline}split=2[a][b];'
                f'[a]scale={W//4}:{H//4}:force_original_aspect_ratio=increase,crop={W//4}:{H//4},'
                f'gblur=sigma=12,eq=brightness=-0.25:saturation=0.74,scale={W}:{H},setsar=1[bg];'
                f'[b]{fg}[fg];'
                f'[bg][fg]overlay=(W-w)/2:{y},setsar=1,format=yuv420p[v]')
        run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-threads', '2', *inp,
             '-filter_complex_threads', '2', '-filter_complex', expr, '-map', '[v]', '-frames:v', str(n), '-an',
             '-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast', '-crf', '16', '-r', str(FPS), str(out)])
        return out
    if still and layout == 'long':
        # the episode-4 look: a 2.5D camera move through the picture (figure and room on separate layers)
        import motion25d
        return motion25d.render_shot(src, out, W, H, n, FPS, frame=shot.get('frame', 'wide'), move=move,
                                     wrap=_capped())
    inp = (['-loop', '1', '-framerate', str(FPS), '-t', f'{dur:.3f}', '-i', str(src)] if still
           else ['-stream_loop', '-1', '-i', str(src), '-t', f'{dur:.3f}'])
    if layout == 'long':
        # cover the 16:9 frame (2x oversample keeps the camera move smooth), then move
        fg = (f'scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},'
              + (f"zoompan=z='{zexpr}':x='{xexpr}':y='{yexpr}':d=1:s={W}x{H}:fps={FPS}" if still
                 else f'fps={FPS},scale={W}:{H}'))
        vf = f'[0:v]{fg},setsar=1,format=yuv420p[v]'
    elif still:
        # the full picture in a 1080-wide band with the 2.5D camera move, over a blurred, darkened cover copy
        import motion25d
        bw, bh = W, round(W * 2 / 3)
        band = tmp / f'band{i:04d}.mp4'
        motion25d.render_shot(src, band, bw, bh, n, FPS, frame=shot.get('frame', 'wide'), move=move, wrap=_capped())
        vf = (f'[0:v]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,crop={W // 4}:{H // 4},gblur=sigma=14,'
              f'eq=brightness=-0.18:saturation=0.8,scale={W}:{H},fps={FPS}[bg];'
              f'[bg][1:v]overlay=0:{round(H * 0.30)}:shortest=1,setsar=1,format=yuv420p[v]')
        inp = [*inp, '-i', str(band)]
    else:
        # the full picture, contained in a 1080-wide band, over a blurred, darkened cover copy
        bw, bh = W, round(W * 2 / 3)
        mv = (f"zoompan=z='{zexpr}':x='{xexpr}':y='{yexpr}':d=1:s={bw}x{bh}:fps={FPS}" if still
              else f'fps={FPS},scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh}')
        vf = (f'[0:v]split=2[a][b];'
              f'[a]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,crop={W // 4}:{H // 4},gblur=sigma=14,'
              f'eq=brightness=-0.18:saturation=0.8,scale={W}:{H},fps={FPS}[bg];'
              f'[b]scale={bw * 2}:{bh * 2}:force_original_aspect_ratio=increase,crop={bw * 2}:{bh * 2},{mv}[fg];'
              f'[bg][fg]overlay=0:{round(H * 0.30)}:shortest=1,setsar=1,format=yuv420p[v]')
    run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *inp, '-filter_complex', vf, '-map', '[v]', '-frames:v', str(n),
         '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-r', str(FPS), str(out)])
    return out


# ------------------------------------------------------------------ captions, titles, callouts (ASS)
def groups(words, max_words, max_chars):
    out, cur = [], []
    for w in words:
        cur.append(w)
        text = ' '.join(x['word'] for x in cur)
        end_sentence = w['word'][-1:] in '.!?'
        if len(cur) >= max_words or len(text) >= max_chars or end_sentence:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _fonts_dir():
    """Where install_assets.py puts the fonts (work/comic_pipeline/fonts); older installs kept them in outputs/."""
    work = Path(__file__).resolve().parents[2]
    for d in (work / 'comic_pipeline' / 'fonts', work.parent / 'outputs' / 'Comic' / 'fonts'):
        if (d / 'Anton-Regular.ttf').is_file():
            return d
    return work / 'comic_pipeline' / 'fonts'


def _font():
    return _fonts_dir() / 'Anton-Regular.ttf'


def _measurer(ass_size):
    """Text width in output pixels as libass draws it: ASS font size = ascent + descent of the font (VSFilter rule),
    plus Spacing 1 px per character."""
    from PIL import ImageFont
    ref = ImageFont.truetype(str(_font()), 1000)
    asc, desc = ref.getmetrics()
    f = ImageFont.truetype(str(_font()), max(1, round(ass_size * 1000 / (asc + desc))))
    return lambda text: (f.getlength(text) + len(text) * 1) * LIBASS_SCALE


def ass(spec, path):
    layout = spec['layout']
    W, H = SIZES[layout]
    cap = 64 if layout == 'long' else 84
    cap_y = round(H * (0.88 if layout == 'long' else 0.80))
    title = 96 if layout == 'long' else 110
    lines = ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {W}', f'PlayResY: {H}', 'WrapStyle: 2', '',
             '[V4+ Styles]',
             'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, '
             'Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, '
             'MarginR, MarginV, Encoding',
             f'Style: Cap,Anton,{cap},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,1,0,1,6,2,2,40,40,0,1',
             f'Style: Box,Anton,{cap},&H00FFFFFF,&H00FFFFFF,{ass_color(RED)},&H00000000,0,0,0,0,100,100,1,0,3,10,0,2,'
             '40,40,0,1',
             f'Style: Title,Anton,{title},&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,0,0,0,0,100,100,1,0,1,7,4,8,60,60,0,1',
             f'Style: Call,Anton,{round(title * 1.15)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,1,8,'
             '0,5,40,40,0,1', '',
             '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    words = spec['words'] if spec.get('captions', True) else []      # long videos: subtitles go in a separate .srt
    # Kinetic typography (owner, 4 Dec 2026): every caption and every on-screen text is animated, never static.
    # Captions build word by word as they are spoken (each word slides up, pops with a small overshoot and comes into
    # focus); the red box pops under the spoken word; the group leaves together. Titles reveal from the centre with a
    # tracking (letter-spacing) close-up, blur-in and a drawn accent bar; labels wipe in left to right; callouts slam.
    gs = groups(words, 4 if layout == 'short' else 6, 24 if layout == 'short' else 40)
    measure = _measurer(cap)
    rise = round(cap * 0.45)
    for g in gs:
        g0, g1 = g[0]['start'], g[-1]['end'] + 0.05
        toks = [w['word'].upper() for w in g]
        total_w = measure(' '.join(toks))
        x = W / 2 - total_w / 2
        for i, (w, tok) in enumerate(zip(g, toks)):
            w1 = max(g0, g[i + 1]['start'] - 0.05) if i + 1 < len(g) else g1
            ww = measure(tok)
            xc = round(x + ww / 2)
            on = max(g0, w['start'] - 0.05)
            lines.append(f'Dialogue: 1,{ts(on)},{ts(g1)},Cap,,0,0,0,,'
                         f'{{\\an2\\move({xc},{cap_y + rise},{xc},{cap_y},0,150)\\blur6\\t(0,150,\\blur0)'
                         f'\\fscx70\\fscy70\\t(0,110,\\fscx112\\fscy112)\\t(110,200,\\fscx100\\fscy100)\\fad(90,140)}}{tok}')
            lines.append(f'Dialogue: 0,{ts(on)},{ts(w1)},Box,,0,0,0,,'
                         f'{{\\an2\\move({xc},{cap_y + rise},{xc},{cap_y},0,150)\\1a&HFF&\\fscx60\\fscy60\\t(0,90,\\fscx108\\fscy108)'
                         f'\\t(90,160,\\fscx100\\fscy100)}}{tok}')
            x += ww + measure(' ')
    for t in spec.get('titles', []):
        dur = max(0.4, t['end'] - t['start'])
        out_at = round(dur * 1000) - 260
        if layout == 'long' and t.get('kind') == 'label':
            y = round(H * .055)
            size = round(H * .052)
            txt = t['text'].upper()
            tw = _measurer(size)(txt) + 2 * size
            x0, x1 = round(W / 2 - tw / 2), round(W / 2 + tw / 2)
            lines.append(f'Dialogue: 2,{ts(t["start"])},{ts(t["end"])},Title,,0,0,0,,'
                         rf'{{\an8\pos({W // 2},{y})\fs{size}\bord2\shad1\blur5\t(0,220,\blur0)'
                         rf'\clip({x0},0,{x0 + 1},{round(H * .2)})\t(0,480,0.7,\clip({x0},0,{x1},{round(H * .2)}))'
                         rf'\fad(0,220)}}{txt}')
            continue
        y = round(H * (0.10 if t.get('pos', 'top') == 'top' else 0.42))
        txt = t['text'].upper().replace('\n', '\\N')
        rows = txt.count('\\N') + 1
        band = round(title * 1.3 * rows) + 40
        reveal = (rf'\clip({W // 2 - 2},{y - 20},{W // 2 + 2},{y + band})'
                  rf'\t(0,420,0.6,\clip(0,{y - 20},{W},{y + band}))')
        lines.append(f'Dialogue: 2,{ts(t["start"])},{ts(t["end"])},Title,,0,0,0,,'
                     f'{{\\an8\\pos({W // 2},{y}){reveal}\\blur10\\t(0,300,\\blur0)\\fsp22\\t(0,520,0.5,\\fsp1)'
                     f'\\t({max(0, out_at)},{round(dur * 1000)},\\blur8)\\fad(0,260)}}{txt}')
        bar_y = y + round(title * 1.25 * rows)
        lines.append(f'Dialogue: 2,{ts(t["start"] + 0.15)},{ts(t["end"])},Title,,0,0,0,,'
                     f'{{\\an8\\pos({W // 2},{bar_y})\\p1\\bord0\\shad0\\1c{ass_color(RED)}\\fscx0'
                     f'\\t(0,420,0.5,\\fscx100)\\fad(0,220)}}m 0 0 l 320 0 320 12 0 12{{\\p0}}')
    for c in spec.get('callouts', []):
        col = ass_color(c.get('color', RED))
        y = round(H * (0.40 if layout == 'long' else 0.24))
        lines.append(f'Dialogue: 3,{ts(c["at"])},{ts(c["at"] + c.get("dur", 1.2))},Call,,0,0,0,,'
                     f'{{\\an5\\pos({W // 2},{y})\\fscx180\\fscy180\\frz-6\\blur4\\t(0,140,\\fscx100\\fscy100\\frz0\\blur0)'
                     f'\\fad(0,220)\\3c{col}}}{c["text"].upper()}')
    Path(path).write_text('\n'.join(lines) + '\n', encoding='utf-8')


def srt(words, path, max_chars=42):
    """YouTube subtitle file: sentence-aware lines of up to ~42 characters, timed from the word timings."""
    cues, cur = [], []
    for w in words:
        cur.append(w)
        text = ' '.join(x['word'] for x in cur)
        if len(text) >= max_chars or w['word'][-1:] in '.!?':
            cues.append(cur)
            cur = []
    if cur:
        cues.append(cur)

    def t(x):
        ms = round(max(0.0, x) * 1000)
        return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'
    out = []
    for i, c in enumerate(cues, 1):
        end = min(c[-1]['end'] + 0.25, cues[i][0]['start'] if i < len(cues) else c[-1]['end'] + 0.25)
        out.append(f"{i}\n{t(c[0]['start'])} --> {t(end)}\n{' '.join(x['word'] for x in c)}\n")
    Path(path).write_text('\n'.join(out), encoding='utf-8')


# ------------------------------------------------------------------ assemble
def render(spec, *, progress=None):
    spec = dict(spec)
    if isinstance(spec['words'], str):
        spec['words'] = json.loads(Path(spec['words']).read_text())
    W, H = SIZES[spec['layout']]
    out = Path(spec['out'])
    out.parent.mkdir(parents=True, exist_ok=True)
    total = max(s['end'] for s in spec['shots'])
    fonts = _fonts_dir()
    with tempfile.TemporaryDirectory(prefix='ffr-') as t:
        tmp = Path(t)
        plan = sorted(spec['shots'], key=lambda s: s['start'])
        def report(phase, done, shot=None, source=None):
            if progress:
                try:
                    progress({'phase': phase, 'done': done, 'total': len(plan), 'shot': shot,
                              'artwork_key': Path(source).stem if source else None})
                except OSError:
                    pass  # progress output must not abort a healthy render
        clips = []
        for i, s in enumerate(plan):
            report('shots', i, i + 1, s.get('src'))
            label = spec['layout'] == 'long' and any(
                title.get('kind') == 'label' and title['start'] < s['end'] and s['start'] < title['end']
                for title in spec.get('titles', []))
            clips.append(shot_clip({**s, 'title_band': True, 'safe_frame': True} if label else s,
                                   spec['layout'], tmp, i))
            report('shots', i + 1, i + 1, s.get('src'))
        report('joining', len(plan))
        (tmp / 'list.txt').write_text(''.join(ff_list_line(c) for c in clips))
        run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(tmp / 'list.txt'),
             '-c', 'copy', str(tmp / 'video.mp4')])
        ass(spec, tmp / 'subs.ass')
        m = spec.get('music') or {'freqs': [146.8, 174.6, 220.0], 'gain_db': -26}
        pad = '+'.join(f'0.25*sin(2*PI*{f}*t)*(0.75+0.25*sin(2*PI*0.07*t))' for f in m['freqs'])
        vol = 10 ** (m.get('gain_db', -26) / 20)
        # 1) the soundtrack on its own (small): music bed ducked under the narration, loudness -14 LUFS.
        #    Mixing audio and burning the video in ONE ffmpeg run made ffmpeg hold every decoded HD frame while the
        #    audio graph caught up - 21.5 GB on an 8-minute video (2 Dec 2026, killed by the OOM killer).
        report('soundtrack', len(plan))
        audio = tmp / 'soundtrack.wav'
        afc = (f"aevalsrc='{pad}':s=48000:d={total:.3f},lowpass=f=900,volume={vol:.4f},afade=t=in:d=2,"
               f"afade=t=out:st={max(0, total - 2):.3f}:d=2[mus];"
               f"[0:a]aresample=48000,apad,atrim=0:{total:.3f},asplit=2[nar][key];"
               f"[mus][key]sidechaincompress=threshold=0.05:ratio=6:attack=20:release=400[duck];"
               f"[duck][nar]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=7[a]")
        run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(spec['narration']), '-filter_complex', afc,
             '-map', '[a]', '-t', f'{total:.3f}', '-ar', '48000', '-c:a', 'pcm_s16le', str(audio)])
        # 2) the picture: titles and captions burned in, streamed frame by frame, the finished soundtrack muxed in
        report('muxing', len(plan))
        run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(tmp / 'video.mp4'), '-i', str(audio),
             '-vf', f"ass='{ff_filter_path(tmp / 'subs.ass')}':fontsdir='{ff_filter_path(fonts)}',format=yuv420p", '-map', '0:v', '-map', '1:a',
             '-t', f'{total:.3f}', '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
             '-threads', '4', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(out)])
        report('complete', len(plan))
    return out


if __name__ == '__main__':
    print(render(json.loads(Path(sys.argv[1]).read_text())))
