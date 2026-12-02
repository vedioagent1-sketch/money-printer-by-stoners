"""Character cut-outs for motion comics (rembg isnet-anime ONNX, local, no network).

  python cutout.py IMAGE OUT_PREFIX
    -> OUT_PREFIX_fg.png (character with alpha), OUT_PREFIX_bg.png (background with the
       character inpainted away), OUT_PREFIX_mask.png
"""
import sys
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image

MODEL = Path(__file__).resolve().parents[3] / 'work' / 'comic_pipeline' / 'models' / 'rembg' / 'isnet-general-use.onnx'
_SESSION = None


def session():
    global _SESSION
    if _SESSION is None:
        so = ort.SessionOptions(); so.intra_op_num_threads = 2
        _SESSION = ort.InferenceSession(str(MODEL), so, providers=['CPUExecutionProvider'])
    return _SESSION


def mask(img):
    """Soft alpha (0..1, image size) for the main subject."""
    s = session()
    x = np.asarray(img.convert('RGB').resize((1024, 1024), Image.BILINEAR), np.float32) / 255.0
    x = x - np.array([0.485, 0.456, 0.406], np.float32)   # rembg's normalisation for isnet models (std 1)
    x = x.transpose(2, 0, 1)[None]
    pred = s.run(None, {s.get_inputs()[0].name: x})[0][:, 0]
    pred = (pred - pred.min()) / (pred.max() - pred.min() + 1e-8)
    m = Image.fromarray((pred[0] * 255).astype(np.uint8)).resize(img.size, Image.BILINEAR)
    return np.asarray(m, np.float32) / 255.0


def split(img):
    """-> (foreground RGBA, background RGB with the subject inpainted, alpha)."""
    img = img.convert('RGB')
    a = mask(img)
    a = np.clip((a - .25) / .5, 0, 1)                      # firmer edges
    fg = np.dstack([np.asarray(img), (a * 255).astype(np.uint8)])
    hole = (cv2.dilate((a > .2).astype(np.uint8), np.ones((25, 25), np.uint8)) * 255)
    small = 1024 / max(img.size)                           # inpaint at reduced size for speed
    sz = (int(img.width * small), int(img.height * small))
    bg_small = cv2.inpaint(cv2.resize(np.asarray(img)[:, :, ::-1], sz), cv2.resize(hole, sz), 9, cv2.INPAINT_TELEA)
    bg = cv2.resize(bg_small, img.size)[:, :, ::-1]
    bg = np.where((cv2.resize(hole, img.size) > 0)[..., None], bg, np.asarray(img))
    return Image.fromarray(fg, 'RGBA'), Image.fromarray(bg.astype(np.uint8)), a


if __name__ == '__main__':
    src, out = sys.argv[1], sys.argv[2]
    fg, bg, a = split(Image.open(src))
    fg.save(out + '_fg.png'); bg.save(out + '_bg.png')
    Image.fromarray((a * 255).astype(np.uint8)).save(out + '_mask.png')
    print('subject coverage', round(float((a > .5).mean()), 3))
