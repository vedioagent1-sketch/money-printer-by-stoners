"""Validation and interpolation for the resolved 2D conformance profile."""
from dataclasses import dataclass
import math
import re
from typing import Protocol

CAPABILITIES = frozenset({'flat-rect', 'camera-translate', 'local-alpha-mask', 'source-over'})
EASINGS = {'linear', 'ease-in', 'ease-out', 'smoothstep', 'hold'}


@dataclass
class SceneFailure(ValueError):
    scene: str
    layer: str | None
    feature: str
    reason: str

    def __str__(self):
        return f'{self.scene}/{self.layer or "-"}: {self.feature}: {self.reason}'


class CapabilityFailure(SceneFailure):
    """A valid request calls for a capability outside the CPU profile."""


class Renderer(Protocol):
    def capabilities(self) -> frozenset[str]: ...
    def validate(self, scene: dict) -> None: ...
    def frame(self, scene: dict, frame: int, size: tuple[int, int]): ...


def sample(track, frame, ease='linear'):
    for (a, x), (b, y) in zip(track, track[1:]):
        if frame < b:
            t = max(0, (frame-a)/(b-a))
            t = {'linear': t, 'ease-in': t*t, 'ease-out': t*(2-t),
                 'smoothstep': t*t*(3-2*t), 'hold': 0}[ease]
            if isinstance(x, list):
                return [v+(w-v)*t for v,w in zip(x,y)]
            return x+(y-x)*t
    return track[-1][1]


def validate(scene):
    sid = scene.get('sceneId', '?') if isinstance(scene, dict) else '?'
    layer = None

    def need(ok, feature, reason, kind=SceneFailure):
        if not ok:
            raise kind(str(sid), layer, feature, reason)

    def keys(d, allowed):
        need(isinstance(d, dict), 'schema', 'expected object')
        extra = d.keys() - set(allowed.split())
        need(not extra, sorted(extra)[0] if extra else 'schema', 'unsupported property', CapabilityFailure)

    def vector(value, n, lo, hi):
        row = value if n > 1 else [value]
        return isinstance(row, list) and len(row) == n and all(
            type(v) in (float, int) and abs(v) <= 10000 and math.isfinite(v) and lo <= v <= hi for v in row)

    def bounds(value, lo, hi):
        return (isinstance(value, list) and len(value) == 2 and all(type(n) is int for n in value)
                and lo <= value[0] < value[1] <= hi)

    def track(d, k, n, low, high, span):
        if k not in d:
            return
        ts = d[k]
        need(isinstance(ts, list) and 1 <= len(ts) <= 60, k, 'expected 1–60 keys')
        prior = span[0]-1
        for row in ts:
            need(isinstance(row, list) and len(row) == 2, k, 'expected [frame,value]')
            t,v = row
            need(type(t) is int and prior < t < span[1] and vector(v,n,low,high),k,'invalid or unordered key')
            prior = t
        need(ts[0][0] == span[0], k, 'first key must start the track')

    keys(scene, 'schemaVersion sceneId profile script seed fps canvas frames narrationAnchors intent emotionalTurn capabilities fallback camera layers defaults sound rights')
    need(type(scene.get('schemaVersion')) is int and scene['schemaVersion'] == 1, 'version','expected schema 1')
    need(isinstance(sid,str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',sid), 'sceneId','invalid ID')
    need(scene.get('profile') == 'synthetic-v1' and scene.get('script') is None, 'profile','synthetic fixture profile only', CapabilityFailure)
    need(type(scene.get('seed')) is int and 0 <= scene['seed'] < 2**32, 'seed','expected bounded integer')
    need(isinstance(scene.get('intent'),str) and 0 < len(scene['intent'].strip()) <= 500, 'intent','required')
    need(not scene.get('narrationAnchors') and not scene.get('sound'), 'audio','resolved silent fixture only', CapabilityFailure)
    need(scene.get('rights') == {'source':'original procedural fixture','thirdPartyAssets':[]},
         'rights','only original procedural inputs are admitted')
    need(scene.get('fallback') == 'hold-job', 'fallback','only explicit hold supported', CapabilityFailure)
    caps = scene.get('capabilities')
    need(isinstance(caps,list) and all(isinstance(c,str) for c in caps),'capabilities','expected list')
    for cap in caps:
        need(cap in CAPABILITIES,cap,'not available in CPU profile',CapabilityFailure)
    span = scene.get('frames')
    need(bounds(span,0,10000) and span[1]-span[0]<=180,'frames','expected at most 180 frames')
    fps = scene.get('fps')
    need(isinstance(fps,list) and len(fps)==2 and all(type(n) is int and 0<n<=120000 for n in fps)
         and 1<=fps[0]/fps[1]<=60,'fps','invalid rational frame rate')
    canvas=scene.get('canvas')
    need(isinstance(canvas,list) and len(canvas)==2 and all(type(n) is int and 2<=n<=1920 and n%2==0 for n in canvas)
         and canvas[0]*canvas[1]<=1080*1920,'canvas','bounded even canvas required')
    d=scene.get('defaults',{})
    keys(d,'positionEasing opacityEasing origin rotation scale blend space colorSpace postLastKey')
    for k,v in {'origin':'top-left','blend':'source-over','space':'normalized-2d','colorSpace':'linear-srgb','postLastKey':'hold'}.items():
        need(d.get(k,v)==v,k,'unsupported coordinate or compositing convention',CapabilityFailure)
    for k in ('positionEasing','opacityEasing'):
        need(d.get(k,'linear') in EASINGS if isinstance(d.get(k,'linear'),str) else False,k,'unknown easing',CapabilityFailure)
    need(vector(d.get('rotation',0),1,-360,360) and vector(d.get('scale',[1,1]),2,.05,5),'defaults','invalid transform')
    camera=scene.get('camera',{})
    keys(camera,'position easing')
    track(camera,'position',2,-2,2,span)
    need(isinstance(camera.get('easing','linear'),str) and camera.get('easing','linear') in EASINGS,'camera','invalid easing')
    layers=scene.get('layers')
    need(isinstance(layers,list) and 1<=len(layers)<=12,'layers','expected 1–12 layers')
    index={}
    for item in layers:
        layer=item.get('id') if isinstance(item,dict) else None
        keys(item,'id type z frames size color parent position opacity rotation scale mask easing')
        need(isinstance(layer,str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',layer) and layer not in index,'id','invalid or duplicate layer')
        index[layer]=item
        need(item.get('type')=='flat-rect',str(item.get('type')),'unsupported layer type',CapabilityFailure)
        need(type(item.get('z')) is int and abs(item['z'])<=1000,'z','expected bounded integer')
        need(bounds(item.get('frames'),*span),'frames','layer interval exceeds scene')
        need(vector(item.get('size'),2,.001,2),'size','invalid layer dimensions')
        need(isinstance(item.get('color'),str) and re.fullmatch(r'#[0-9a-fA-F]{6}',item['color']),'color','expected #RRGGBB')
        for k,n,low,high in [('position',2,-2,2),('opacity',1,0,1),('rotation',1,-360,360),('scale',2,.05,5)]:
            track(item,k,n,low,high,item['frames'])
        eases=item.get('easing',{})
        keys(eases,'position opacity rotation scale')
        need(all(isinstance(x,str) and x in EASINGS for x in eases.values()),'easing','unknown easing',CapabilityFailure)
        if 'mask' in item:
            mask=item['mask']
            keys(mask,'space rect easing')
            need(mask.get('space')=='layer-local' and 'rect' in mask,'mask','layer-local rectangle required',CapabilityFailure)
            track(mask,'rect',4,0,1,item['frames'])
            need(all(r[0]<r[2] and r[1]<r[3] for _,r in mask['rect']),'mask','empty rectangle')
            need(isinstance(mask.get('easing','linear'),str) and mask.get('easing','linear') in EASINGS,'mask','invalid easing')
    for layer,item in index.items():
        seen={layer}
        while 'parent' in item:
            parent=item['parent']
            need(isinstance(parent,str) and parent in index and parent not in seen,'parent','missing parent or cycle')
            seen.add(parent)
            prior=index[parent]
            need(bounds(item['frames'],*prior['frames']),'parent','parent interval must enclose child')
            item=prior
