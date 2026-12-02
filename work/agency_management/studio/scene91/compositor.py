"""CPU implementation using Pillow coverage masks and linear-light source-over."""
import argparse
import json
import math
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image, ImageDraw

from .schema import CAPABILITIES, sample, validate

_SRGB = np.arange(256, dtype=np.float32)/255
_LINEAR = np.where(_SRGB <= .04045, _SRGB/12.92, ((_SRGB+.055)/1.055)**2.4)


class CPU:
    def capabilities(self):
        return CAPABILITIES

    def validate(self, scene):
        validate(scene)

    def frame(self, scene, frame, size):
        w,h = size
        defaults = scene.get('defaults',{})
        camera = scene.get('camera',{})
        cam = sample(camera.get('position', [[0,[0,0]]]), frame, camera.get('easing','linear'))
        accumulator = np.zeros((h,w,3),dtype=np.float32)
        index = {l['id']:l for l in scene['layers']}

        def value(layer, key, default):
            if key not in layer:
                return default
            ease = layer.get('easing',{}).get(key, defaults.get(key+'Easing','linear'))
            return sample(layer[key],frame,ease)

        def transform(layer, point):
            x,y=point
            sx,sy=value(layer,'scale',defaults.get('scale',[1,1]))
            a=math.radians(value(layer,'rotation',defaults.get('rotation',0)))
            dx,dy=value(layer,'position',[0,0])
            result=(dx+x*sx*math.cos(a)-y*sy*math.sin(a),dy+x*sx*math.sin(a)+y*sy*math.cos(a))
            return transform(index[layer['parent']],result) if 'parent' in layer else result

        for layer in sorted(index.values(),key=lambda l:(l['z'],l['id'])):
            if not layer['frames'][0]<=frame<layer['frames'][1]:
                continue
            opacity=value(layer,'opacity',1)
            if opacity == 0:
                continue
            mask=layer.get('mask')
            x0,y0,x1,y1=sample(mask['rect'],frame,mask.get('easing','linear')) if mask else (0,0,1,1)
            sw,sh=layer['size']
            vertices=[transform(layer,(x*sw,y*sh)) for x,y in ((x0,y0),(x1,y0),(x1,y1),(x0,y1))]
            vertices=[((x-cam[0])*w,(y-cam[1])*h) for x,y in vertices]
            left=max(0,math.floor(min(x for x,y in vertices)))
            top=max(0,math.floor(min(y for x,y in vertices)))
            right=min(w,math.ceil(max(x for x,y in vertices)))
            bottom=min(h,math.ceil(max(y for x,y in vertices)))
            if left>=right or top>=bottom:
                continue
            coverage=Image.new('L',(right-left,bottom-top))
            ImageDraw.Draw(coverage).polygon([(x-left,y-top) for x,y in vertices],fill=255)
            alpha=np.asarray(coverage,dtype=np.float32)[...,None]*(opacity/255)
            rgb=[int(layer['color'][i:i+2],16) for i in (1,3,5)]
            patch=accumulator[top:bottom,left:right]
            patch *= 1-alpha
            patch += alpha*_LINEAR[rgb]
        encoded=np.where(accumulator<=.0031308, accumulator*12.92, 1.055*accumulator**(1/2.4)-.055)
        return Image.fromarray(np.rint(encoded*255).astype(np.uint8))

    def render(self, scene, output, mode, codec='x264'):
        self.validate(scene)
        width,height=scene['canvas']
        if mode=='delivery':
            width,height=width*2,height*2
        if width*height>1080*1920:
            raise ValueError('CPU output exceeds pixel budget')
        rate='/'.join(map(str,scene['fps']))
        from . import encoders
        command=['ffmpeg','-nostdin','-v','error',*encoders.device_args(codec),'-filter_threads','1','-f','rawvideo',
                 '-pixel_format','rgb24','-video_size',f'{width}x{height}','-framerate',rate,'-i','pipe:0',
                 *encoders.args(codec,output)]
        with subprocess.Popen(command,stdin=subprocess.PIPE) as encoder:
            try:
                for frame in range(*scene['frames']):
                    encoder.stdin.write(self.frame(scene,frame,(width,height)).tobytes())
            finally:
                encoder.stdin.close()
                if encoder.wait():
                    raise RuntimeError('FFmpeg encoder failed')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('scene',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('mode',choices=['preview','delivery'])
    parser.add_argument('--assets',type=Path)
    parser.add_argument('--encoder',choices=['x264','vaapi'],default='x264')
    args=parser.parse_args()
    if args.scene.stat().st_size>128_000:
        parser.error('serialized scene exceeds size budget')
    # the worker writes only into its own tmpfs scratch, which the containment scope's memory budget caps
    out=args.output.resolve()
    if out.name!='scene.mp4' or out.parent.parent!=Path('/dev/shm') or not out.parent.name.startswith('scene91-'):
        parser.error(f'output {out} is outside the authorised scratch (/dev/shm/scene91-*/scene.mp4)')
    scene=json.loads(args.scene.read_text())
    if scene.get('profile')=='cinematic-v1':            # Phase 9.2: assets re-verified inside the worker too
        from .assets import verify
        from .cinematic import render
        if args.assets is None:
            parser.error('cinematic-v1 needs --assets')
        render(scene,args.output,args.mode,verify(args.assets,scene['rights']['assets']),args.encoder)
        return
    CPU().render(scene,args.output,args.mode,args.encoder)


if __name__=='__main__':
    main()
