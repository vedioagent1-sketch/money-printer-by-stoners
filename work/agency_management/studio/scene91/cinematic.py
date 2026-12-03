"""Phase 9.2 cinematic-v1 scene profile: validated declarative layers rendered on the CPU (Pillow + NumPy).

Opt-in and separate from the qualified synthetic-v1 profile (schema.py / compositor.py stay as they were). A scene is
data only: no expressions, no URLs, no file paths. Media and fonts are referenced by asset ID and SHA-256 from the
workspace asset store (assets.py), whose rights records are checked before render and again at cache adoption.

Layer types: solid, gradient, media (video or still: frame-accurate trim, cover/contain fit, focus/zoom reframing,
per-layer colour), text (typewriter/word reveal, highlights, tracking), path (animated stroke), ellipse, texture
(procedural paper/stars), captions (narration-synced word groups). Every layer has independent keyframed position,
scale, rotation, opacity, an anchor, a depth (camera parallax), an optional layer-local rectangular mask, shadow,
glow and blur. The scene adds a camera (pan + zoom), a grade (exposure, contrast, saturation, tint, vignette, grain)
and fades. Easing comes from schema.sample, unchanged."""
import functools
import json
import math
import re
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .schema import EASINGS, CapabilityFailure, SceneFailure, sample

PROFILE = 'cinematic-v1'
TYPES = {'solid', 'gradient', 'media', 'text', 'path', 'ellipse', 'texture', 'captions'}
SOUNDS = {'typewriter', 'bell', 'beep', 'impact', 'riser', 'wind', 'whoosh-soft', 'thud'}
HEX = re.compile(r'#[0-9a-fA-F]{6}')
ID = re.compile(r'[a-zA-Z0-9_-]{1,64}')
_SRGB = np.arange(256, dtype=np.float32) / 255
_LINEAR = np.where(_SRGB <= .04045, _SRGB / 12.92, ((_SRGB + .055) / 1.055) ** 2.4).astype(np.float32)

# Text is measured once, on the delivery canvas, and every output resolution draws that same layout scaled. Line
# breaks, character positions and box sizes are therefore identical at preview and delivery (Phase 9.2 round 3 found
# wraps flipping between 540x960 and 1080x1920 because the font pixel size was rounded per resolution).
REF_W, REF_H = 1080, 1920
FRAME_MARGIN = (.03, .02)                   # every visible text box stays inside the frame by this much (x, y)
SAFE_AREA = (.05, .06, .90, .80)            # captions and headline text: platform UI safe zone (x0, y0, x1, y1)
HEADLINE = .03                              # text this size (fraction of height) or larger counts as headline

# a jointed character with component faces plus a set needs ~30 layers (Phase 9.2 v2); still a hard bound
MAX_LAYERS = 48
COMMON = 'id type z frames parent position scale rotation opacity anchor depth easing mask shadow glow blur'
TYPE_KEYS = {
    'solid': 'size color',
    'gradient': 'size colors direction',
    'media': 'asset size fit sourceStart focus zoom saturation contrast brightness keyBlack',
    'text': 'font text size color align maxWidth lineHeight tracking reveal revealMode highlights jitter',
    'path': 'points width color dash progress',
    'ellipse': 'size color width fill progress',
    'texture': 'kind size color density',
    'captions': 'font size color highlight groups',
}


# ---------------------------------------------------------------------------------------------------- validation
def validate(scene, assets=None):
    """Raise SceneFailure/CapabilityFailure (scene, layer, feature) before anything renders. `assets` maps asset ID ->
    record (assets.py); when given, every referenced asset must exist with the digest the scene names."""
    sid = scene.get('sceneId', '?') if isinstance(scene, dict) else '?'
    state = {'layer': None}

    def need(ok, feature, reason, kind=SceneFailure):
        if not ok:
            raise kind(str(sid), state['layer'], feature, reason)

    def keys(d, allowed):
        need(isinstance(d, dict), 'schema', 'expected object')
        extra = d.keys() - set(allowed.split())
        need(not extra, sorted(extra)[0] if extra else 'schema', 'unsupported property', CapabilityFailure)

    def num(v, lo, hi):
        return type(v) in (int, float) and math.isfinite(v) and lo <= v <= hi

    def vector(v, n, lo, hi):
        row = v if n > 1 else [v]
        return isinstance(row, list) and len(row) == n and all(num(x, lo, hi) for x in row)

    def interval(v, lo, hi):
        return isinstance(v, list) and len(v) == 2 and all(type(n) is int for n in v) and lo <= v[0] < v[1] <= hi

    def track(d, k, n, lo, hi, span):
        if k not in d:
            return
        ts = d[k]
        need(isinstance(ts, list) and 1 <= len(ts) <= 60, k, 'expected 1-60 keys')
        prior = span[0] - 1
        for row in ts:
            need(isinstance(row, list) and len(row) == 2, k, 'expected [frame,value]')
            t, v = row
            need(type(t) is int and prior < t < span[1] and vector(v, n, lo, hi), k, 'invalid or unordered key')
            prior = t
        need(ts[0][0] == span[0], k, 'first key must start the track')

    keys(scene, 'schemaVersion sceneId profile seed fps canvas frames window intent narration camera grade sound '
                'rights fallback layers')
    need(scene.get('schemaVersion') == 2 and type(scene['schemaVersion']) is int, 'version', 'expected schema 2')
    need(isinstance(sid, str) and ID.fullmatch(sid), 'sceneId', 'invalid ID')
    need(scene.get('profile') == PROFILE, 'profile', 'expected cinematic-v1', CapabilityFailure)
    need(type(scene.get('seed')) is int and 0 <= scene['seed'] < 2 ** 32, 'seed', 'expected bounded integer')
    need(isinstance(scene.get('intent'), str) and 0 < len(scene['intent'].strip()) <= 500, 'intent', 'required')
    need(scene.get('fallback') == 'hold-job', 'fallback', 'only explicit hold supported', CapabilityFailure)
    span = scene.get('frames')
    need(interval(span, 0, 10000) and span[1] - span[0] <= 180, 'frames', 'expected at most 180 frames')
    if 'window' in scene:                       # render segment: a sub-interval of the scene's unchanged timeline
        need(interval(scene['window'], span[0], span[1]), 'window', 'segment must lie inside the scene frames')
    need(scene.get('fps') == [30, 1], 'fps', 'cinematic-v1 renders 30 fps', CapabilityFailure)
    need(scene.get('canvas') == [540, 960], 'canvas', 'cinematic-v1 is authored on a 540x960 vertical canvas',
         CapabilityFailure)
    if 'narration' in scene:
        n = scene['narration']
        keys(n, 'text start end')
        need(isinstance(n.get('text'), str) and len(n['text']) <= 400 and type(n.get('start')) is int
             and type(n.get('end')) is int and span[0] <= n['start'] < n['end'] <= span[1] + 90,
             'narration', 'text with an in-scene start frame and end frame')
    cam = scene.get('camera', {})
    keys(cam, 'position zoom easing')
    track(cam, 'position', 2, -1, 1, span)
    track(cam, 'zoom', 1, .5, 3, span)
    need(cam.get('easing', 'smoothstep') in EASINGS, 'camera', 'unknown easing', CapabilityFailure)
    g = scene.get('grade', {})
    keys(g, 'exposure contrast saturation tint vignette grain fadeIn fadeOut')
    need(num(g.get('exposure', 0), -2, 2) and num(g.get('contrast', 1), .5, 1.6) and num(g.get('saturation', 1), 0, 2)
         and vector(g.get('tint', [1, 1, 1]), 3, .7, 1.3) and num(g.get('vignette', 0), 0, 1)
         and num(g.get('grain', 0), 0, .2) and type(g.get('fadeIn', 0)) is int and type(g.get('fadeOut', 0)) is int
         and 0 <= g.get('fadeIn', 0) <= 60 and 0 <= g.get('fadeOut', 0) <= 60, 'grade', 'out of bounds')
    sounds = scene.get('sound', [])
    need(isinstance(sounds, list) and len(sounds) <= 200, 'sound', 'expected list')
    for ev in sounds:
        keys(ev, 'kind frame gain count spacing')
        need(ev.get('kind') in SOUNDS, 'sound', 'unknown original sound kind', CapabilityFailure)
        need(type(ev.get('frame')) is int and span[0] <= ev['frame'] < span[1] and num(ev.get('gain', 0), -40, 6)
             and type(ev.get('count', 1)) is int and 1 <= ev.get('count', 1) <= 200
             and num(ev.get('spacing', 2), 1, 30), 'sound', 'invalid event')
    rights = scene.get('rights')
    keys(rights, 'assets')
    refs = rights.get('assets')
    need(isinstance(refs, list) and len(refs) <= MAX_LAYERS, 'rights', 'expected asset list')
    digests = {}
    for ref in refs:
        keys(ref, 'id sha256')
        need(isinstance(ref.get('id'), str) and ID.fullmatch(ref['id']) and isinstance(ref.get('sha256'), str)
             and re.fullmatch(r'[0-9a-f]{64}', ref['sha256']), 'rights', 'asset ID and SHA-256 required')
        digests[ref['id']] = ref['sha256']
        if assets is not None:
            rec = assets.get(ref['id'])
            need(rec is not None and rec['sha256'] == ref['sha256'], 'rights', f'asset {ref["id"]} missing or changed')
    layers = scene.get('layers')
    need(isinstance(layers, list) and 1 <= len(layers) <= MAX_LAYERS, 'layers', f'expected 1-{MAX_LAYERS} layers')
    index = {}
    for item in layers:
        state['layer'] = item.get('id') if isinstance(item, dict) else None
        need(isinstance(item, dict) and item.get('type') in TYPES, str(item.get('type') if isinstance(item, dict) else '?'),
             'unsupported layer type', CapabilityFailure)
        keys(item, COMMON + ' ' + TYPE_KEYS[item['type']])
        lid = item.get('id')
        need(isinstance(lid, str) and ID.fullmatch(lid) and lid not in index, 'id', 'invalid or duplicate layer')
        index[lid] = item
        need(type(item.get('z')) is int and abs(item['z']) <= 1000, 'z', 'expected bounded integer')
        need(interval(item.get('frames'), *span), 'frames', 'layer interval exceeds scene')
        fr = item['frames']
        for k, n, lo, hi in (('position', 2, -2, 3), ('scale', 2, .02, 8), ('rotation', 1, -360, 360),
                             ('opacity', 1, 0, 1), ('blur', 1, 0, 40), ('zoom', 1, 1, 6), ('focus', 2, 0, 1),
                             ('progress', 1, 0, 1), ('reveal', 1, 0, 1)):
            track(item, k, n, lo, hi, fr)
        need(vector(item.get('anchor', [0, 0]), 2, 0, 1) and num(item.get('depth', 1), 0, 2), 'anchor', 'out of bounds')
        eases = item.get('easing', {})
        keys(eases, 'position scale rotation opacity blur zoom focus progress reveal')
        need(all(e in EASINGS for e in eases.values()), 'easing', 'unknown easing', CapabilityFailure)
        if 'mask' in item:
            keys(item['mask'], 'rect easing')
            track(item['mask'], 'rect', 4, 0, 1, fr)
            need('rect' in item['mask'] and all(r[0] < r[2] and r[1] < r[3] for _, r in item['mask']['rect'])
                 and item['mask'].get('easing', 'linear') in EASINGS, 'mask', 'layer-local rectangle required')
        for k in ('shadow', 'glow'):
            if k in item:
                keys(item[k], 'offset radius opacity color')
                e = item[k]
                need(vector(e.get('offset', [0, 0]), 2, -.1, .1) and num(e.get('radius', 0), 0, 60)
                     and num(e.get('opacity', .5), 0, 1) and HEX.fullmatch(e.get('color', '#000000')), k, 'out of bounds')
        t = item['type']
        if t in ('solid', 'gradient', 'media', 'ellipse', 'texture'):
            need(vector(item.get('size'), 2, .001, 4), 'size', 'invalid layer dimensions')
        if t in ('solid', 'ellipse', 'text', 'path', 'texture', 'captions'):
            need(HEX.fullmatch(str(item.get('color', ''))), 'color', 'expected #RRGGBB')
        if t == 'gradient':
            need(isinstance(item.get('colors'), list) and len(item['colors']) == 2
                 and all(HEX.fullmatch(str(c)) for c in item['colors'])
                 and item.get('direction', 'vertical') in ('vertical', 'radial'), 'colors', 'two colours, vertical/radial')
        if t == 'media':
            need(item.get('asset') in digests, 'asset', 'media must reference a rights-listed asset')
            need(item.get('fit', 'cover') in ('cover', 'contain') and type(item.get('sourceStart', 0)) is int
                 and item.get('sourceStart', 0) >= 0, 'media', 'invalid fit or trim')
            need(num(item.get('saturation', 1), 0, 2) and num(item.get('contrast', 1), .5, 1.6)
                 and num(item.get('brightness', 1), .3, 1.6), 'media', 'colour out of bounds')
            if 'keyBlack' in item:                                    # soft luminance key for space backgrounds
                kb = item['keyBlack']
                need(vector(kb, 2, 0, 1) and kb[0] < kb[1], 'keyBlack', 'expected [low, high] luminance')
            if assets is not None:
                rec = assets[item['asset']]
                if rec['kind'] == 'video':
                    need(item.get('sourceStart', 0) + (fr[1] - fr[0]) <= rec['frames'], 'sourceStart',
                         'trim runs past the ingested footage')
                else:
                    need(rec['kind'] == 'image', 'asset', 'media must be video or image')
        if t in ('text', 'captions'):
            need(item.get('font') in digests, 'font', 'font must be a rights-listed asset')
            need(num(item.get('size'), .005, .3), 'size', 'text size as a fraction of canvas height')
            if assets is not None:
                need(assets[item['font']]['kind'] == 'font', 'font', 'not a font asset')
        if t == 'text':
            need(isinstance(item.get('text'), str) and 0 < len(item['text']) <= 300, 'text', '1-300 characters')
            need(item.get('align', 'left') in ('left', 'center', 'right') and num(item.get('maxWidth', 1), .05, 2)
                 and num(item.get('lineHeight', 1.2), .8, 2) and num(item.get('tracking', 0), -.1, .5)
                 and item.get('revealMode', 'chars') in ('chars', 'words') and num(item.get('jitter', 0), 0, .2),
                 'text', 'layout out of bounds')
            for h in item.get('highlights', []):
                keys(h, 'start end color style')
                need(type(h.get('start')) is int and type(h.get('end')) is int and 0 <= h['start'] < h['end'] <= len(item['text'])
                     and HEX.fullmatch(str(h.get('color', ''))) and h.get('style', 'marker') in ('marker', 'underline', 'ink'),
                     'highlights', 'character range and colour')
        if t == 'path':
            pts = item.get('points')
            need(isinstance(pts, list) and 2 <= len(pts) <= 64 and all(vector(p, 2, -1, 2) for p in pts), 'points',
                 '2-64 points')
            need(num(item.get('width'), .5, 40) and vector(item.get('dash', [0, 0]), 2, 0, 200), 'path', 'stroke')
        if t == 'ellipse':
            need(num(item.get('width', 2), .5, 40) and isinstance(item.get('fill', False), bool), 'ellipse', 'stroke')
        if t == 'texture':
            need(item.get('kind') in ('paper', 'stars') and num(item.get('density', .5), 0, 1), 'texture', 'paper/stars')
        if t == 'captions':
            need(HEX.fullmatch(str(item.get('highlight', ''))), 'highlight', 'expected #RRGGBB')
            groups = item.get('groups')
            need(isinstance(groups, list) and 1 <= len(groups) <= 40, 'groups', '1-40 caption groups')
            for grp in groups:
                need(isinstance(grp, list) and 1 <= len(grp) <= 4, 'groups', '1-4 words per group')
                for w in grp:
                    need(isinstance(w, list) and len(w) == 3 and isinstance(w[0], str) and 0 < len(w[0]) <= 24
                         and type(w[1]) is int and type(w[2]) is int and fr[0] <= w[1] < w[2] <= fr[1] + 30,
                         'groups', '[word,start,end] inside the layer')
    if assets is not None and all('path' in assets.get(l.get('font'), {}) for l in layers if l['type'] in ('text', 'captions')):
        for lid, feature, reason in layout_problems(scene, assets):
            state['layer'] = lid
            need(False, feature, reason)
    for lid, item in index.items():
        state['layer'] = lid
        seen = {lid}
        while 'parent' in item:
            p = item['parent']
            need(isinstance(p, str) and p in index and p not in seen, 'parent', 'missing parent or cycle')
            seen.add(p)
            need(item['frames'][0] >= index[p]['frames'][0] and item['frames'][1] <= index[p]['frames'][1],
                 'parent', 'parent interval must enclose child')
            item = index[p]


# ---------------------------------------------------------------------------------------------------- rendering
def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


class Media:
    """Sequential, frame-accurate decode of an ingested clip (or a still) at its stored resolution."""

    def __init__(self, record, path, start):
        self.record, self.path, self.next, self.proc, self.still = record, path, start, None, None
        self.last_index = self.last_frame = None
        if record['kind'] == 'image':
            with Image.open(path) as src:
                self.still = src.convert('RGBA' if record.get('alpha') else 'RGB')

    def frame(self, n):
        if self.still is not None:
            return self.still
        if n == self.last_index:
            return self.last_frame
        w, h = self.record['width'], self.record['height']
        if self.proc is None or n != self.next:
            self.close()
            self.proc = subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '1', '-i', str(self.path),
                                          '-vf', f'select=gte(n\\,{n})', '-fps_mode', 'passthrough', '-f', 'rawvideo',
                                          '-pix_fmt', 'rgb24', 'pipe:1'], stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL)   # a short read is detected below
            self.next = n
        raw = self.proc.stdout.read(w * h * 3)
        if len(raw) != w * h * 3:
            raise RuntimeError(f'media {self.record["id"]}: frame {n} unavailable')
        self.next = n + 1
        self.last_index = n
        self.last_frame = Image.frombuffer('RGB', (w, h), raw, 'raw', 'RGB', 0, 1)
        return self.last_frame

    def close(self):
        if self.proc is not None:
            self.proc.stdout.close()
            self.proc.kill()
            self.proc.wait()
            self.proc = None


# ---------------------------------------------------------------------------------------------------- text layout
@functools.lru_cache(maxsize=256)
def _ref_font(path, size):
    return ImageFont.truetype(path, size * REF_H)


@functools.lru_cache(maxsize=4096)
def text_layout(path, text, size, max_width=1.0, tracking=0.0, line_height=1.2):
    """Resolution-independent layout. Returns line strings, each character's x offset within its line and each
    line's width (fractions of canvas width), and the line pitch (fraction of canvas height)."""
    font = _ref_font(path, size)
    tr = tracking * size * REF_H
    adv = {}

    def width(t):
        return sum(adv.setdefault(c, font.getlength(c) + tr) for c in t)
    lines = []
    for paragraph in text.split('\n'):
        cur = ''
        for word in paragraph.split(' '):
            trial = (cur + ' ' + word).strip()
            if cur and width(trial) > max_width * REF_W:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
    offsets = []
    for line in lines:
        x, xs = 0.0, []
        for c in line:
            xs.append(x / REF_W)
            x += adv.setdefault(c, font.getlength(c) + tr)
        offsets.append(tuple(xs))
    boxes = [font.getbbox(l) if l.strip() else (0, 0, 0, 0) for l in lines]  # glyph extents, not the line pitch
    return {'lines': tuple(lines), 'x': tuple(offsets), 'widths': tuple(width(l) / REF_W for l in lines),
            'pitch': size * line_height, 'ink': (boxes[0][1] / REF_H, boxes[-1][3] / REF_H)}


def word_width(path, word, size):
    """A caption word's width as a fraction of canvas width."""
    return _ref_font(path, size).getlength(word) / REF_W


def text_raster(layer, path, W, H):
    """Raster size (px) of a text layer at W x H and its inked rectangle inside that raster."""
    lay = text_layout(path, layer['text'], layer['size'], layer.get('maxWidth', 1), layer.get('tracking', 0),
                      layer.get('lineHeight', 1.2))
    px = layer['size'] * H
    width = max(1, math.ceil(max(lay['widths']) * W + px))
    height = max(1, math.ceil(lay['pitch'] * H * len(lay['lines']) + px * .6))
    n = len(lay['lines'])
    ink = (px / 2, px * .1 + lay['ink'][0] * H, width - px / 2, px * .1 + lay['pitch'] * H * (n - 1) + lay['ink'][1] * H)
    return lay, (width, height), ink


def caption_raster(layer, path, group, W, H):
    px = layer['size'] * H
    widths = [word_width(path, w[0], layer['size']) * W for w in group]
    total = sum(widths) + px * .28 * (len(group) - 1)
    top, bottom = _ref_font(path, layer['size']).getbbox(' '.join(w[0] for w in group))[1::2]
    return widths, (max(1, math.ceil(total + px)), max(1, math.ceil(px * 1.6))), (
        px / 2, px * .25 + top / REF_H * H, px / 2 + total, px * .25 + bottom / REF_H * H)


def layout_problems(scene, assets, step=2):
    """Clipped, unsafe or colliding text, judged on the delivery canvas through the real placement (parents, anchors,
    camera, depth). Frames where a text box (or its parent chain) is moving are entrances/exits and are not judged.
    Returns a list of (layer id, feature, reason)."""
    geo = Cinematic.__new__(Cinematic)
    geo.scene, geo.assets = scene, assets
    geo.index = {l['id']: l for l in scene['layers']}
    W, H = REF_W, REF_H
    texts = [l for l in scene['layers'] if l['type'] in ('text', 'captions')]
    a, b = scene.get('window', scene['frames'])
    problems, seen = [], set()

    def box(layer, f):
        path = assets[layer['font']]['path']
        if layer['type'] == 'text':
            if geo.value(layer, 'reveal', 1, f) <= 0:
                return None
            _, size, ink = text_raster(layer, path, W, H)
        else:
            group = next((g for g in layer['groups'] if g[0][1] <= f < max(w[2] for w in g)), None)
            if group is None:
                return None
            _, size, ink = caption_raster(layer, path, group, W, H)
        m = geo.matrix(layer, f, W, H, size)
        still = np.allclose(geo.local(layer, f, W, H, size), geo.local(layer, f + 1, W, H, size), atol=.5)
        c = m @ np.array([[ink[0], ink[2], ink[2], ink[0]], [ink[1], ink[1], ink[3], ink[3]], [1, 1, 1, 1]])
        return (c[0].min() / W, c[1].min() / H, c[0].max() / W, c[1].max() / H), still

    def flag(lid, feature, reason):
        if (lid, feature) not in seen:
            seen.add((lid, feature))
            problems.append((lid, feature, reason))
    for f in range(a, b, step):
        live = []
        for layer in texts:
            if not layer['frames'][0] <= f < layer['frames'][1] or geo.value(layer, 'opacity', 1, f) <= .05:
                continue
            got = box(layer, f)
            if got is None:
                continue
            (x0, y0, x1, y1), still = got
            if not still:
                continue
            live.append((layer, (x0, y0, x1, y1)))
            mx, my = FRAME_MARGIN
            if x0 < mx or y0 < my or x1 > 1 - mx or y1 > 1 - my:
                flag(layer['id'], 'clipped', f'text box {x0:.3f},{y0:.3f}-{x1:.3f},{y1:.3f} leaves the frame margin at frame {f}')
            sx0, sy0, sx1, sy1 = SAFE_AREA
            if (layer['type'] == 'captions' or layer['size'] >= HEADLINE) and (x0 < sx0 or y0 < sy0 or x1 > sx1 or y1 > sy1):
                flag(layer['id'], 'safe-area', f'text box {x0:.3f},{y0:.3f}-{x1:.3f},{y1:.3f} outside the safe area at frame {f}')
        for i, (la, ba) in enumerate(live):
            for lb, bb in live[i + 1:]:
                w = min(ba[2], bb[2]) - max(ba[0], bb[0])
                h = min(ba[3], bb[3]) - max(ba[1], bb[1])
                small = min((ba[2] - ba[0]) * (ba[3] - ba[1]), (bb[2] - bb[0]) * (bb[3] - bb[1]))
                if w > 0 and h > 0 and w * h > .05 * small:
                    flag(la['id'], 'overlap', f'collides with {lb["id"]} at frame {f}')
    return problems


class Cinematic:
    """CPU renderer for cinematic-v1. `assets` maps ID -> record with an absolute 'path' (checked by run.py)."""

    def __init__(self, scene, assets):
        validate(scene, assets)
        self.scene, self.assets = scene, assets
        self.index = {l['id']: l for l in scene['layers']}
        self.order = sorted(scene['layers'], key=lambda l: (l['z'], l['id']))
        self.media = {}
        decoders = {}
        for layer in scene['layers']:
            if layer['type'] != 'media':
                continue
            asset_id = layer['asset']
            start = layer.get('sourceStart', 0)
            # Layers with the same offset request the same source frame at any shared project frame.
            key = (asset_id, start - layer['frames'][0])
            if key not in decoders:
                record = assets[asset_id]
                decoders[key] = Media(record, record['path'], start)
            self.media[layer['id']] = decoders[key]
        self.fonts = {}
        self.rng_cache = {}

    def close(self):
        for decoder in set(self.media.values()):
            decoder.close()

    def font(self, fid, px):
        px = round(px, 3)                                      # fractional sizes: no per-resolution rounding
        key = (fid, px)
        if key not in self.fonts:
            self.fonts[key] = ImageFont.truetype(str(self.assets[fid]['path']), px)
        return self.fonts[key]

    def value(self, layer, key, default, f):
        if key not in layer:
            return default
        return sample(layer[key], f, layer.get('easing', {}).get(key, 'smoothstep'))

    def static_key(self, layer, f):
        """A key for layer content that does not change from frame to frame (None: render every frame)."""
        t = layer['type']
        if t in ('solid', 'gradient'):
            return ()
        if t == 'texture' and layer['kind'] == 'paper':
            return ()
        if t == 'ellipse':
            return (round(self.value(layer, 'progress', 1, f), 4),)
        if t == 'text':
            return (round(self.value(layer, 'reveal', 1, f), 4),)
        if t == 'media' and self.assets[layer['asset']]['kind'] == 'image':
            return (tuple(self.value(layer, 'focus', [.5, .5], f)), round(self.value(layer, 'zoom', 1, f), 5))
        return None

    def cached_content(self, layer, f, W, H):
        key = self.static_key(layer, f)
        if key is None:
            return self.content(layer, f, W, H), None
        full = ('content', layer['id'], W, H) + key
        if full not in self.rng_cache:
            self.rng_cache = {k: v for k, v in self.rng_cache.items() if not (k[:2] == ('content', layer['id']))}
            self.rng_cache[full] = self.content(layer, f, W, H)
        return self.rng_cache[full].copy(), full

    # -- layer content in its own raster (RGBA), size in pixels
    def content(self, layer, f, W, H):
        t = layer['type']
        local = f - layer['frames'][0]
        if t in ('text', 'captions'):
            return self.text(layer, f, W, H) if t == 'text' else self.captions(layer, f, W, H)
        if t == 'path':
            return self.path(layer, f, W, H)
        bw, bh = max(1, round(layer['size'][0] * W)), max(1, round(layer['size'][1] * H))
        if t == 'solid':
            return Image.new('RGBA', (bw, bh), _rgb(layer['color']) + (255,))
        if t == 'gradient':
            a, b = (np.array(_rgb(c), np.float32) for c in layer['colors'])
            if layer.get('direction', 'vertical') == 'vertical':
                tt = np.linspace(0, 1, bh, dtype=np.float32)[:, None, None] * np.ones((1, bw, 1), np.float32)
            else:
                yy, xx = np.mgrid[0:bh, 0:bw]
                tt = np.clip(np.hypot((xx - bw / 2) / (bw / 2), (yy - bh / 2) / (bh / 2)) / 1.2, 0, 1)[..., None]
            rgb = a + (b - a) * tt
            return Image.fromarray(np.dstack([rgb, np.full(rgb.shape[:2] + (1,), 255, np.float32)]).astype(np.uint8), 'RGBA')
        if t == 'ellipse':
            img = Image.new('RGBA', (bw, bh), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            col = _rgb(layer['color']) + (255,)
            prog = self.value(layer, 'progress', 1, f)
            wpx = max(1, round(layer.get('width', 2) * W / 540))
            if layer.get('fill'):
                d.ellipse([0, 0, bw - 1, bh - 1], fill=col)
            elif prog > 0:
                d.arc([wpx, wpx, bw - 1 - wpx, bh - 1 - wpx], -90, -90 + 360 * prog, fill=col, width=wpx)
            return img
        if t == 'texture':
            return self.texture(layer, f, bw, bh)
        if t == 'media':
            src = self.media[layer['id']].frame(layer.get('sourceStart', 0) + local)
            zoom = self.value(layer, 'zoom', 1, f)
            fx, fy = self.value(layer, 'focus', [.5, .5], f)
            sw, sh = src.size
            if layer.get('fit', 'cover') == 'cover':
                s = max(bw / sw, bh / sh) * zoom
            else:
                s = min(bw / sw, bh / sh) * zoom
            cw, ch = bw / s, bh / s                                   # view window in source pixels
            cx = min(max(fx * sw, cw / 2), sw - cw / 2) if cw < sw else sw / 2
            cy = min(max(fy * sh, ch / 2), sh - ch / 2) if ch < sh else sh / 2
            x0, y0 = max(0.0, cx - cw / 2), max(0.0, cy - ch / 2)  # the part of the window that has picture
            x1, y1 = min(float(sw), cx + cw / 2), min(float(sh), cy + ch / 2)
            rw, rh = max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s))
            part = src.resize((rw, rh), Image.BICUBIC, box=(x0, y0, x1, y1), reducing_gap=2.0)
            if (rw, rh) == (bw, bh):
                img = part
            else:                                                     # contain: picture inside a transparent box
                img = Image.new('RGB', (bw, bh))
                mask = Image.new('L', (bw, bh), 0)
                at = (round((x0 - (cx - cw / 2)) * s), round((y0 - (cy - ch / 2)) * s))
                img.paste(part, at)
                mask.paste(part.getchannel('A') if part.mode == 'RGBA' else 255,
                           (at[0], at[1], at[0] + rw, at[1] + rh))
                img.putalpha(mask)
            alpha = img.getchannel('A') if img.mode == 'RGBA' else None
            br, ct, sat = layer.get('brightness', 1), layer.get('contrast', 1), layer.get('saturation', 1)
            if (br, ct, sat) != (1, 1, 1):
                arr = np.asarray(img.convert('RGB'), np.float32)
                grey = arr.mean(axis=2, keepdims=True)
                arr = grey + (arr - grey) * sat
                arr = (arr * br - 128) * ct + 128
                img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
            img = img.convert('RGBA')
            if alpha is not None:
                img.putalpha(alpha)
            if 'keyBlack' in layer:
                lo, hi = layer['keyBlack']
                lum = np.asarray(img.convert('L'), np.float32) / 255
                k = np.clip((lum - lo) / (hi - lo), 0, 1)
                k = k * k * (3 - 2 * k)
                a = np.asarray(img.getchannel('A'), np.float32) / 255 * k
                img.putalpha(Image.fromarray((a * 255).astype(np.uint8)))
            return img
        raise CapabilityFailure(self.scene['sceneId'], layer['id'], t, 'no renderer')

    def texture(self, layer, f, bw, bh):
        rng = np.random.default_rng(self.scene['seed'] + sum(map(ord, layer['id'])))
        col = np.array(_rgb(layer['color']), np.float32)
        if layer['kind'] == 'paper':
            key = ('paper', layer['id'], bw, bh)
            if key not in self.rng_cache:
                small = rng.normal(0, 1, (max(2, bh // 6), max(2, bw // 6))).astype(np.float32)
                fib = np.asarray(Image.fromarray(((small - small.min()) / (np.ptp(small) + 1e-6) * 255).astype(np.uint8))
                                 .resize((bw, bh), Image.BICUBIC), np.float32) / 255
                fine = rng.normal(0, 1, (bh, bw)).astype(np.float32)
                yy, xx = np.mgrid[0:bh, 0:bw]
                edge = np.clip(np.minimum.reduce([xx, yy, bw - xx, bh - yy]) / (0.06 * min(bw, bh)), 0, 1)
                shade = (0.9 + 0.1 * edge) * (0.94 + 0.08 * fib) + 0.015 * fine * layer.get('density', .5)
                rgb = np.clip(col * shade[..., None], 0, 255)
                self.rng_cache[key] = Image.fromarray(np.dstack([rgb, np.full((bh, bw, 1), 255, np.float32)]).astype(np.uint8), 'RGBA')
            return self.rng_cache[key]
        key = ('stars', layer['id'], bw, bh)
        if key not in self.rng_cache:
            n = int(400 * layer.get('density', .5) * bw * bh / (540 * 960))
            self.rng_cache[key] = (rng.uniform(0, bw, n), rng.uniform(0, bh, n), rng.uniform(.2, 1, n) ** 2,
                                   rng.uniform(0, 6.28, n), rng.uniform(.5, 1.8, n))
        state = f % 8                                             # eight twinkle states, cycled and cached
        skey = ('stars-img', layer['id'], bw, bh, state)
        if skey in self.rng_cache:
            return self.rng_cache[skey]
        f = state * 3
        xs, ys, b, ph, r = self.rng_cache[key]
        img = Image.new('RGBA', (bw, bh), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        tw = 0.75 + 0.25 * np.sin(ph + f * 0.12)
        k = max(1, bw / 540)
        for x, y, bb, t, rr in zip(xs, ys, b, tw, r):
            a = int(255 * min(1, bb * t))
            rad = rr * k * (0.6 + bb)
            d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=tuple(int(c) for c in col) + (a,))
        self.rng_cache[skey] = img
        return img

    def text(self, layer, f, W, H):
        path = self.assets[layer['font']]['path']
        lay, (width, height), _ = text_raster(layer, path, W, H)
        px = layer['size'] * H
        font = self.font(layer['font'], px)
        lines = lay['lines']
        lh = lay['pitch'] * H
        img = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        total = len(layer['text'])
        reveal = self.value(layer, 'reveal', 1, f)
        if layer.get('revealMode', 'chars') == 'words':
            bounds = [m.end() for m in re.finditer(r'\S+', layer['text'])]
            shown = bounds[min(len(bounds) - 1, int(reveal * len(bounds)))] if reveal < 1 and bounds else total
            shown = 0 if reveal <= 0 else shown
        else:
            shown = int(round(reveal * total))
        rng = np.random.default_rng(self.scene['seed'] + 7)
        jit = rng.normal(0, 1, (total + 1, 2)) * layer.get('jitter', 0) * px
        col = _rgb(layer['color'])
        marks = layer.get('highlights', [])
        pos = 0
        for i, line in enumerate(lines):
            lw = lay['widths'][i] * W
            x0 = {'left': px / 2, 'center': (width - lw) / 2, 'right': width - lw - px / 2}[layer.get('align', 'left')]
            y = i * lh + px * .1
            xs = lay['x'][i]
            for k, ch in enumerate(line):
                if pos >= shown:
                    break
                hl = next((h for h in marks if h['start'] <= pos < h['end']), None)
                x = x0 + xs[k] * W
                cw = ((xs[k + 1] if k + 1 < len(xs) else lay['widths'][i]) - xs[k]) * W
                if hl is not None and hl.get('style', 'marker') == 'marker':
                    d.rectangle([x - px * .02, y + px * .12, x + cw + px * .02, y + px * 1.08], fill=_rgb(hl['color']) + (235,))
                c = _rgb(hl['color']) if hl is not None and hl.get('style') == 'ink' else col
                d.text((x + jit[pos][0], y + jit[pos][1]), ch, font=font, fill=c + (255,))
                if hl is not None and hl.get('style') == 'underline':
                    d.line([x, y + px * 1.1, x + cw, y + px * 1.1], fill=_rgb(hl['color']) + (255,), width=max(1, round(px / 12)))
                pos += 1
            pos += 1                                                   # consume the wrap space or explicit newline
        return img

    def captions(self, layer, f, W, H):
        px = layer['size'] * H
        font = self.font(layer['font'], px)
        group = next((g for g in layer['groups'] if g[0][1] <= f < max(w[2] for w in g)), None)
        if group is None:
            return Image.new('RGBA', (2, 2), (0, 0, 0, 0))
        gap = px * .28
        widths, size, _ = caption_raster(layer, self.assets[layer['font']]['path'], group, W, H)
        img = Image.new('RGBA', size, (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        x = px / 2
        for (w, s, e), ww in zip(group, widths):
            if f >= s:
                active = s <= f < e
                pop = min(1, (f - s) / 3)
                fill = _rgb(layer['highlight']) if active else _rgb(layer['color'])
                d.text((x, px * .25 + (1 - pop) * px * .12), w, font=font, fill=fill + (int(255 * (.35 + .65 * pop)),),
                       stroke_width=max(1, round(px / 14)), stroke_fill=(0, 0, 0, 200))
            x += ww + gap
        return img

    def path(self, layer, f, W, H):
        pts = [(x * W, y * H) for x, y in layer['points']]
        prog = self.value(layer, 'progress', 1, f)
        segs = list(zip(pts, pts[1:]))
        lengths = [math.dist(a, b) for a, b in segs]
        want = prog * sum(lengths)
        drawn, acc = [pts[0]], 0.0
        for (a, b), ln in zip(segs, lengths):
            if acc + ln >= want:
                t = (want - acc) / ln if ln else 0
                drawn.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
                break
            drawn.append(b)
            acc += ln
        img = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        if prog <= 0:
            return img
        d = ImageDraw.Draw(img)
        wpx = max(1, round(layer['width'] * W / 540))
        col = _rgb(layer['color']) + (255,)
        on, off = layer.get('dash', [0, 0])
        if on and off:
            on, off = on * W / 540, off * W / 540
            for a, b in zip(drawn, drawn[1:]):
                ln, t = math.dist(a, b), 0.0
                while t < ln:
                    t2 = min(ln, t + on)
                    d.line([(a[0] + (b[0] - a[0]) * t / ln, a[1] + (b[1] - a[1]) * t / ln),
                            (a[0] + (b[0] - a[0]) * t2 / ln, a[1] + (b[1] - a[1]) * t2 / ln)], fill=col, width=wpx)
                    t = t2 + off
        else:
            d.line(drawn, fill=col, width=wpx, joint='curve')
        head = drawn[-1]
        d.ellipse([head[0] - wpx * 1.6, head[1] - wpx * 1.6, head[0] + wpx * 1.6, head[1] + wpx * 1.6], fill=col)
        return img

    # -- placement: layer raster -> canvas through parent chain, camera and depth
    def local(self, layer, f, W, H, size):
        """Placement through the parent chain, before camera and depth."""
        ax, ay = layer.get('anchor', [0, 0])
        m = np.array([[1, 0, -ax * size[0]], [0, 1, -ay * size[1]], [0, 0, 1]], np.float64)
        item = layer
        while True:
            sx, sy = self.value(item, 'scale', [1, 1], f)
            a = math.radians(self.value(item, 'rotation', 0, f))
            px, py = self.value(item, 'position', [0, 0], f)
            rs = np.array([[sx * math.cos(a), -sy * math.sin(a), 0], [sx * math.sin(a), sy * math.cos(a), 0], [0, 0, 1]])
            m = np.array([[1, 0, px * W], [0, 1, py * H], [0, 0, 1]]) @ rs @ m
            if 'parent' not in item:
                return m
            item = self.index[item['parent']]

    def matrix(self, layer, f, W, H, size):
        ax, ay = layer.get('anchor', [0, 0])
        m = np.array([[1, 0, -ax * size[0]], [0, 1, -ay * size[1]], [0, 0, 1]], np.float64)
        item = layer
        while True:
            sx, sy = self.value(item, 'scale', [1, 1], f)
            a = math.radians(self.value(item, 'rotation', 0, f))
            px, py = self.value(item, 'position', [0, 0], f)
            rs = np.array([[sx * math.cos(a), -sy * math.sin(a), 0], [sx * math.sin(a), sy * math.cos(a), 0], [0, 0, 1]])
            m = np.array([[1, 0, px * W], [0, 1, py * H], [0, 0, 1]]) @ rs @ m
            if 'parent' not in item:
                break
            item = self.index[item['parent']]
        cam = self.scene.get('camera', {})
        ease = cam.get('easing', 'smoothstep')
        cx, cy = sample(cam['position'], f, ease) if 'position' in cam else (0, 0)
        zoom = sample(cam['zoom'], f, ease) if 'zoom' in cam else 1
        depth = layer.get('depth', 1)
        z = 1 + (zoom - 1) * depth
        c = np.array([[z, 0, W / 2 - z * (W / 2 + cx * W * depth)], [0, z, H / 2 - z * (H / 2 + cy * H * depth)], [0, 0, 1]])
        return c @ m

    def place(self, img, mat, W, H):
        w, h = img.size
        corners = mat @ np.array([[0, w, w, 0], [0, 0, h, h], [1, 1, 1, 1]], np.float64)
        x0, y0 = max(0, math.floor(corners[0].min())), max(0, math.floor(corners[1].min()))
        x1, y1 = min(W, math.ceil(corners[0].max())), min(H, math.ceil(corners[1].max()))
        if x1 <= x0 or y1 <= y0:
            return None
        if abs(mat[0, 1]) < 1e-9 and abs(mat[1, 0]) < 1e-9 and abs(mat[0, 0] - 1) < 1e-9 and abs(mat[1, 1] - 1) < 1e-9:
            offset = (round(mat[0, 2]) - x0, round(mat[1, 2]) - y0)
            if offset == (0, 0) and (x1 - x0, y1 - y0) == img.size:
                return img, (x0, y0)
            out = Image.new('RGBA', (x1 - x0, y1 - y0), (0, 0, 0, 0))
            out.paste(img, offset)
        else:
            inv = np.linalg.inv(np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]]) @ mat)
            out = img.transform((x1 - x0, y1 - y0), Image.AFFINE, tuple(inv[:2].ravel()), Image.BICUBIC)
        return out, (x0, y0)

    def composite(self, acc, img, at, opacity):
        x0, y0 = at
        arr = np.asarray(img, np.uint8)
        region = acc[y0:y0 + arr.shape[0], x0:x0 + arr.shape[1]]
        if opacity == 1 and img.getchannel('A').getextrema() == (255, 255):
            region[:] = _LINEAR[arr[..., :3]]
            return
        a = arr[..., 3:4].astype(np.float32) / 255 * opacity
        if not a.any():
            return
        region *= 1 - a
        region += a * _LINEAR[arr[..., :3]]

    def frame(self, f, size):
        W, H = size
        acc = np.zeros((H, W, 3), np.float32)
        for layer in self.order:
            if not layer['frames'][0] <= f < layer['frames'][1]:
                continue
            opacity = self.value(layer, 'opacity', 1, f)
            if opacity <= 0:
                continue
            img, ckey = self.cached_content(layer, f, W, H)
            if 'mask' in layer:
                ckey = None
                x0, y0, x1, y1 = sample(layer['mask']['rect'], f, layer['mask'].get('easing', 'smoothstep'))
                w, h = img.size
                m = Image.new('L', img.size, 0)
                ImageDraw.Draw(m).rectangle([x0 * w, y0 * h, x1 * w - 1, y1 * h - 1], fill=255)
                img.putalpha(Image.fromarray(np.minimum(np.asarray(img.getchannel('A')), np.asarray(m))))
            blur = self.value(layer, 'blur', 0, f)
            if blur > 0:
                img = img.filter(ImageFilter.GaussianBlur(blur * W / 540))
                ckey = None
            mat = self.matrix(layer, f, W, H, img.size)
            for kind in ('shadow', 'glow'):
                if kind in layer:
                    e = layer[kind]
                    fkey = (kind, ckey) if ckey else None
                    if fkey and fkey in self.rng_cache:
                        fx = self.rng_cache[fkey]
                    else:
                        alpha = img.getchannel('A').filter(ImageFilter.GaussianBlur(max(.1, e.get('radius', 6) * W / 540)))
                        fx = Image.new('RGBA', img.size, _rgb(e.get('color', '#000000')) + (0,))
                        fx.putalpha(alpha)
                        if fkey:
                            self.rng_cache[fkey] = fx
                    off = np.array([[1, 0, e.get('offset', [0, 0])[0] * W], [0, 1, e.get('offset', [0, 0])[1] * H], [0, 0, 1]])
                    placed = self.place(fx, off @ mat, W, H)
                    if placed:
                        self.composite(acc, placed[0], placed[1], opacity * e.get('opacity', .5))
            placed = self.place(img, mat, W, H)
            if placed:
                self.composite(acc, placed[0], placed[1], opacity)
        return self.finish(acc, f, W, H)

    def finish(self, acc, f, W, H):
        g = self.scene.get('grade', {})
        exposure = g.get('exposure', 0)
        tint = g.get('tint', (1, 1, 1))
        lin = acc * (2 ** exposure) if exposure else acc
        if tuple(tint) != (1, 1, 1):
            lin = lin * np.array(tint, np.float32)
        # The compositor starts at zero and blends nonnegative light with bounded opacity.
        # Exposure and tint are both positive; negative inputs cannot reach this transfer.
        srgb = np.where(lin <= .0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - .055)
        sat = g.get('saturation', 1)
        if sat != 1:
            grey = (srgb * np.array([.2126, .7152, .0722], np.float32)).sum(axis=2, keepdims=True)
            srgb = grey + (srgb - grey) * sat
        con = g.get('contrast', 1)
        if con != 1:
            srgb = (srgb - .5) * con + .5
        vig = g.get('vignette', 0)
        if vig:
            key = ('vig', W, H)
            if key not in self.rng_cache:
                yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
                r = np.hypot((xx - W / 2) / (W / 2), (yy - H / 2) / (H / 2)) / math.sqrt(2)
                self.rng_cache[key] = (1 - np.clip(r - .35, 0, 1) ** 1.6)[..., None]
            srgb = srgb * (1 - vig + vig * self.rng_cache[key])
        grain = g.get('grain', 0)
        if grain:                                                  # six grain fields, cycled
            gkey = ('grain', W, H, grain, f % 6)
            if gkey not in self.rng_cache:
                rng = np.random.default_rng(self.scene['seed'] * 100003 + f % 6)
                n = rng.normal(0, grain, (H // 2, W // 2)).astype(np.float32)
                self.rng_cache[gkey] = np.asarray(Image.fromarray(n).resize((W, H), Image.BILINEAR), np.float32)[..., None]
            srgb = srgb + self.rng_cache[gkey]
        local = f - self.scene['frames'][0]
        remain = self.scene['frames'][1] - 1 - f
        fade = 1.0
        if g.get('fadeIn', 0):
            fade = min(fade, local / g['fadeIn'])
        if g.get('fadeOut', 0):
            fade = min(fade, remain / g['fadeOut'])
        if fade < 1:
            srgb = srgb * max(0.0, fade)
        return Image.fromarray(np.clip(np.rint(srgb * 255), 0, 255).astype(np.uint8))


def render(scene, output, mode, assets, codec='x264'):
    """Encode the scene (preview 540x960 or delivery 1080x1920) to `output`. Default x264 (two threads, same as 9.1);
    'vaapi' is opt-in (encoders.py)."""
    from . import encoders
    W, H = (1080, 1920) if mode == 'delivery' else (540, 960)
    r = Cinematic(scene, assets)
    command = ['ffmpeg', '-nostdin', '-v', 'error', *encoders.device_args(codec), '-filter_threads', '1', '-f', 'rawvideo',
               '-pixel_format', 'rgb24', '-video_size', f'{W}x{H}', '-framerate', '30', '-i', 'pipe:0',
               *encoders.args(codec, output)]
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
            try:
                for f in range(*scene.get('window', scene['frames'])):
                    encoder.stdin.write(r.frame(f, (W, H)).tobytes())
            finally:
                encoder.stdin.close()
                if encoder.wait():
                    raise RuntimeError('FFmpeg encoder failed')
    finally:
        r.close()


def load_assets(store, refs):
    """Asset records for the scene's references from the store (assets.py layout), with absolute paths."""
    out = {}
    for ref in refs:
        rec = json.loads((Path(store) / ref['id'] / 'asset.json').read_text())
        rec['path'] = str(Path(store) / ref['id'] / rec['file'])
        out[ref['id']] = rec
    return out
