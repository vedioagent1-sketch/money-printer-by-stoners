"""Item 9a - 3D-style parallax on film stills, CPU only.

Depth-Anything-V2-Small (Apache-2.0, ONNX, models/depth_anything_v2_small) estimates what is near and far in a still;
while the camera moves, near pixels shift more than far ones (a depth-weighted warp), so the picture gains depth like
a "3D photo". Shift stays small (max ~2.5% of the width) so edges never tear visibly.
"""
import numpy as np

from . import MODELS

MODEL = MODELS / 'depth_anything_v2_small' / 'model.onnx'
_S = {}
_CACHE = {}


def depth(img):
    """Relative nearness 0..1 (1 = nearest), same size as img. Cached per image."""
    key = (id(img), img.size)
    if key in _CACHE:
        return _CACHE[key]
    import cv2
    import onnxruntime as ort
    if 's' not in _S:
        so = ort.SessionOptions(); so.intra_op_num_threads = 4
        _S['s'] = ort.InferenceSession(str(MODEL), so, providers=['CPUExecutionProvider'])
    s = _S['s']
    rgb = np.asarray(img.convert('RGB'), np.float32) / 255.0
    h, w = rgb.shape[:2]
    k = 518 / min(h, w)
    nh, nw = max(14, int(round(h * k / 14)) * 14), max(14, int(round(w * k / 14)) * 14)
    x = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_CUBIC)
    x = (x - np.array([.485, .456, .406], np.float32)) / np.array([.229, .224, .225], np.float32)
    d = s.run(None, {s.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
    d = cv2.resize(d, (w, h), interpolation=cv2.INTER_LINEAR)
    lo, hi = np.percentile(d, 2), np.percentile(d, 98)
    d = np.clip((d - lo) / (hi - lo + 1e-6), 0, 1).astype(np.float32)
    d = cv2.GaussianBlur(d, (0, 0), 3)                # soft edges: no tearing around hair and outlines
    _CACHE.clear()
    _CACHE[key] = d
    return d


def contrast(d):
    """How much depth the picture has (flat posters/cards ~0, real scenes higher)."""
    return float(np.percentile(d, 90) - np.percentile(d, 10))


class Warper:
    """Warps the (graded) art for a camera move: near pixels move `amount` x more than far ones."""

    def __init__(self, art, d_small, max_shift=.025):
        import cv2
        self.cv2 = cv2
        self.a = np.asarray(art)
        h, w = self.a.shape[:2]
        self.d = cv2.resize(d_small, (w, h), interpolation=cv2.INTER_LINEAR)
        self.gx, self.gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        self.max = max_shift * w

    def frame(self, t, dx=1.0, dy=.25):
        """t in 0..1 along the move; the near layer drifts from -max to +max (x) and a little in y."""
        s = (t - .5) * 2
        mx = self.gx - self.d * self.max * s * dx
        my = self.gy - self.d * self.max * s * dy
        return self.cv2.remap(self.a, mx, my, self.cv2.INTER_LINEAR, borderMode=self.cv2.BORDER_REFLECT)
