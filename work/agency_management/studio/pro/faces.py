"""Faces in film stills (OpenCV YuNet, MIT) and in cartoons/anime/comics (deepghs anime_face_detection v1.4_s, MIT).
Both ONNX, CPU, local. Returns boxes as fractions of the image: [(x0, y0, x1, y1, score), ...] best first."""
import json

import numpy as np

from . import MODELS

YUNET = MODELS / 'face_detection_yunet_2026may.onnx'
ANIME = MODELS / 'anime_face' / 'face_detect_v1.4_s'
_S = {}


def _bgr(img, max_side=1280):
    import cv2
    k = min(1.0, max_side / max(img.size))
    im = img.convert('RGB')
    if k < 1:
        im = im.resize((int(im.width * k), int(im.height * k)))
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def film_faces(img, score=0.7):
    import cv2
    if not YUNET.exists():
        return []
    a = _bgr(img)
    h, w = a.shape[:2]
    det = _S.get('yunet')
    if det is None:
        det = _S['yunet'] = cv2.FaceDetectorYN.create(str(YUNET), '', (w, h), score, 0.3, 50)
    det.setInputSize((w, h))
    det.setScoreThreshold(score)
    _, faces = det.detect(a)
    out = []
    for f in (faces if faces is not None else []):
        x, y, bw, bh, s = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[-1])
        if bw * bh < (w * h) * .0008:      # tiny background faces (crowds) are not the subject
            continue
        out.append((max(0, x / w), max(0, y / h), min(1, (x + bw) / w), min(1, (y + bh) / h), s))
    return sorted(out, key=lambda b: -((b[2] - b[0]) * (b[3] - b[1]) * b[4]))


def anime_faces(img):
    import cv2
    import onnxruntime as ort
    model = ANIME / 'model.onnx'
    if not model.exists():
        return []
    s = _S.get('anime')
    if s is None:
        so = ort.SessionOptions(); so.intra_op_num_threads = 2
        s = _S['anime'] = ort.InferenceSession(str(model), so, providers=['CPUExecutionProvider'])
        try:
            _S['anime_thr'] = float(json.loads((ANIME / 'threshold.json').read_text()).get('threshold', .3))
        except Exception:
            _S['anime_thr'] = .3
    thr = _S['anime_thr']
    rgb = np.asarray(img.convert('RGB'))
    h, w = rgb.shape[:2]
    size = 640
    k = size / max(h, w)
    nh, nw = int(round(h * k)), int(round(w * k))
    pad = np.full((size, size, 3), 114, np.uint8)
    pad[:nh, :nw] = cv2.resize(rgb, (nw, nh))
    x = pad.astype(np.float32).transpose(2, 0, 1)[None] / 255.0
    out = s.run(None, {s.get_inputs()[0].name: x})[0][0]          # (4 + classes, N), YOLOv8 layout
    if out.shape[0] > out.shape[1]:
        out = out.T
    scores = out[4:].max(axis=0)
    keep = scores > thr
    if not keep.any():
        return []
    cx, cy, bw, bh = out[0][keep], out[1][keep], out[2][keep], out[3][keep]
    sc = scores[keep]
    boxes = [[float(a - c / 2), float(b - d / 2), float(c), float(d)] for a, b, c, d in zip(cx, cy, bw, bh)]
    idx = cv2.dnn.NMSBoxes(boxes, sc.tolist(), thr, .5)
    res = []
    for i in np.array(idx).flatten():
        x0, y0, bw_, bh_ = boxes[i]
        res.append((max(0, x0 / k / w), max(0, y0 / k / h), min(1, (x0 + bw_) / k / w), min(1, (y0 + bh_) / k / h), float(sc[i])))
    return sorted(res, key=lambda b: -((b[2] - b[0]) * (b[3] - b[1]) * b[4]))


_QUAL = {}


def face_quality(path, out_w=1080, out_h=1920):
    """Owner review 20 Nov (Gandalf looked smeared / changed shape): -> {'face', 'big', 'soft'}.
    face = a film or cartoon face is in the picture; big = it fills a real part of it (close-up / medium shot);
    soft = that face will look smeared on screen (blurry face area, worse when the picture must be enlarged a lot)."""
    key = (str(path), out_w, out_h)
    if key in _QUAL:
        return _QUAL[key]
    res = {'face': False, 'big': False, 'soft': False}
    try:
        import cv2
        import numpy as np
        from PIL import Image
        img = Image.open(path).convert('RGB')
        boxes, _ = faces(img)
        if boxes:
            x0, y0, x1, y1 = boxes[0][:4]
            res.update(face=True, big=(x1 - x0) * (y1 - y0) > 0.02)
            crop = img.crop((int(x0 * img.width), int(y0 * img.height), int(x1 * img.width), int(y1 * img.height)))
            if crop.width >= 8 and crop.height >= 8:
                g = cv2.cvtColor(np.asarray(crop.resize((160, max(8, int(160 * crop.height / crop.width))))), cv2.COLOR_RGB2GRAY)
                sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
                upscale = max(out_w / img.width, out_h / img.height) * 1.12
                res['soft'] = bool(sharp < 45 or (upscale > 2.2 and sharp < 110))
                res.update(sharp=round(sharp, 1), upscale=round(upscale, 2))
    except Exception:
        pass
    _QUAL[key] = res
    return res


def faces(img):
    """Film faces first; if none, cartoon/anime faces. -> (boxes, kind)."""
    f = film_faces(img)
    if f:
        return f, 'face'
    a = anime_faces(img)
    return (a, 'cartoon face') if a else ([], None)
