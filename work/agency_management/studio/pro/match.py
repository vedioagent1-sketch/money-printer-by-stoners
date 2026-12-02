"""Image-text matching with SigLIP2-base (google/siglip2-base-patch16-224, Apache-2.0), local, CPU.

score(images, positive_texts, negative_texts) -> per image: pos (best positive similarity), neg (best negative),
ok (pos clearly above neg). Clips are scored on 3 frames (20/50/80 %), averaged."""
import subprocess

import numpy as np

from . import MODELS

PATH = MODELS / 'siglip2_base'
_M = {}


def model():
    if 'm' not in _M:
        import torch
        from transformers import AutoImageProcessor, AutoModel, PreTrainedTokenizerFast
        from transformers.utils import logging as hf_logging
        hf_logging.disable_progress_bar(); hf_logging.set_verbosity_error()
        torch.set_num_threads(4)
        # AutoProcessor trips over the Gemma tokenizer lookup in transformers 5.2: load the two parts directly
        tok = PreTrainedTokenizerFast(tokenizer_file=str(PATH / 'tokenizer.json'))
        tok.pad_token = '<pad>'
        _M['t'], _M['i'] = tok, AutoImageProcessor.from_pretrained(str(PATH))
        _M['p'] = _M['i']
        _M['m'] = AutoModel.from_pretrained(str(PATH)).eval()
    return _M['m'], _M['p']


def _text_emb(texts):
    import torch
    m, _ = model()
    with torch.no_grad():
        t = _M['t']([x.lower() for x in texts], padding='max_length', max_length=64, truncation=True, return_tensors='pt')
        e = m.get_text_features(input_ids=t['input_ids'])
        e = getattr(e, 'pooler_output', e)
    return torch.nn.functional.normalize(e, dim=-1)


def _img_emb(images):
    import torch
    m, p = model()
    out = []
    with torch.no_grad():
        for k in range(0, len(images), 8):
            x = p(images=[im.convert('RGB') for im in images[k:k + 8]], return_tensors='pt')
            e = m.get_image_features(pixel_values=x['pixel_values'])
            e = getattr(e, 'pooler_output', e)
            out.append(torch.nn.functional.normalize(e, dim=-1))
    return torch.cat(out) if out else None


def score(images, positive, negative=(), embs=None):
    """embs: optional list that receives each image's embedding (to spot the same picture in another crop)."""
    if not images:
        return []
    ie = _img_emb(images)
    if embs is not None:
        embs.extend(ie[k].numpy() for k in range(len(images)))
    pos = (ie @ _text_emb(list(positive)).T).max(dim=1).values.numpy()
    neg = (ie @ _text_emb(list(negative)).T).max(dim=1).values.numpy() if negative else np.full(len(images), -1.0)
    return [{'pos': float(a), 'neg': float(b), 'ok': bool(a > b + .005)} for a, b in zip(pos, neg)]


SAME_PICTURE = .90      # image-embedding similarity above this = the same picture (another crop/size/site).
                        # Measured 20 Nov: same Jar Jar frame from two sites 0.924; two different Jar Jar shots 0.87.


def clip_frames(path, ff):
    """3 small frames of a clip (20/50/80 %) as PIL images."""
    from PIL import Image
    import io
    from pathlib import Path as _P
    probe = str(_P(ff).with_name(_P(ff).name.replace('ffmpeg', 'ffprobe')))     # only the file name, not the folder
    r = subprocess.run([probe, '-v', 'error', '-show_entries', 'format=duration',
                        '-of', 'csv=p=0', str(path)], capture_output=True, text=True)
    try:
        d = float(r.stdout.strip())
    except ValueError:
        d = 4.0
    frames = []
    for k in (.2, .5, .8):
        p = subprocess.run([ff, '-v', 'error', '-ss', f'{d * k:.2f}', '-i', str(path), '-frames:v', '1', '-vf', 'scale=384:-2',
                            '-f', 'image2pipe', '-vcodec', 'png', '-'], capture_output=True)
        if p.stdout:
            frames.append(Image.open(io.BytesIO(p.stdout)).convert('RGB'))
    return frames
