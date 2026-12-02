"""Expressive free narration for Shorts: Chatterbox (Resemble AI, MIT licence, commercial use OK).

python tts_chatterbox.py SCRIPT.txt out.wav [--exaggeration 0.6] [--cfg 0.4] [--ref voice.wav]

- Sentence-by-sentence synthesis with natural pauses (longer after ? and !).
- PRONOUNCE map fixes names the model mispronounces (spelled phonetically before synthesis).
- --ref: optional 10 s reference clip to keep one consistent channel voice.
"""
import re
import sys

import numpy as np

PRONOUNCE = {
    "Ra's al Ghul": 'Raysh al Gool', 'Ras al Ghul': 'Raysh al Gool', "J'onn": 'John', 'Darkseid': 'Dark-side',
    'Galactus': 'Guh-lack-tus', 'Thanos': 'Than-oss', 'Mjolnir': 'Myol-neer', 'Asgard': 'Az-gard',
    'Kree': 'Kree', 'Skrull': 'Skrull', 'Wakanda': 'Wah-kahn-dah', 'Krakoa': 'Krah-ko-ah', 'Sakaar': 'Sah-kar',
    'JLA': 'J. L. A.', 'S.H.I.E.L.D.': 'Shield',
}
_MODEL = None


def model():
    global _MODEL
    if _MODEL is None:
        import torch
        from chatterbox.tts import ChatterboxTTS, REPO_ID
        from huggingface_hub import hf_hub_download
        from pathlib import Path
        torch.set_num_threads(8)
        try:   # use the model already on this PC: no Hugging Face request (and no "unauthenticated requests" warning)
            files = ['ve.safetensors', 't3_cfg.safetensors', 's3gen.safetensors', 'tokenizer.json', 'conds.pt']
            paths = [hf_hub_download(repo_id=REPO_ID, filename=f, local_files_only=True) for f in files]
            _MODEL = ChatterboxTTS.from_local(Path(paths[-1]).parent, 'cpu')
        except Exception:   # first run / a file missing: download once from Hugging Face
            _MODEL = ChatterboxTTS.from_pretrained(device='cpu')
    return _MODEL


_MTL = None


def model_mtl():
    """Chatterbox Multilingual (23 languages, MIT) - used for the German TikTok versions."""
    global _MTL
    if _MTL is None:
        import torch
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS
        torch.set_num_threads(8)
        from pathlib import Path
        local = Path(__file__).resolve().parents[3] / 'work' / 'comic_pipeline' / 'models' / 'chatterbox_mtl'
        # chatterbox-tts 0.1.3 loads s3gen.pt / ve.pt with a bare torch.load; s3gen.pt was saved on a CUDA device, so
        # on a computer without NVIDIA it fails unless the tensors are mapped to the CPU while loading.
        load = torch.load
        torch.load = lambda f, *a, **k: load(f, *a, **{'map_location': 'cpu', **k})
        try:
            _MTL = (ChatterboxMultilingualTTS.from_local(local, 'cpu') if (local / 't3_23lang.safetensors').exists()
                    else ChatterboxMultilingualTTS.from_pretrained(device='cpu'))
        finally:
            torch.load = load
    return _MTL


def fix(text):
    for k, v in PRONOUNCE.items():
        text = text.replace(k, v)
    return text


PRONOUNCE_DE = {'DC': 'De Zeh', 'MCU': 'Em Zeh U', 'CIA': 'Zeh I A', 'FBI': 'Eff Beh I', 'USA': 'U Es A', 'TV': 'Fernsehen',
                 'X-Men': 'Ex-Men', 'MKUltra': 'Em Kah Ultra'}


def fix_de(text):
    """German TTS input: spoken numbers and acronyms (the multilingual model misreads digits and capitals)."""
    from num2words import num2words
    for k, v in PRONOUNCE_DE.items():
        text = re.sub(rf'\b{re.escape(k)}\b', v, text)
    text = re.sub(r'\b(1[0-9]{3}|20[0-9]{2})\b', lambda m: num2words(int(m.group()), lang='de', to='year'), text)
    return re.sub(r'\b\d+\b', lambda m: num2words(int(m.group()), lang='de'), text)


def groups(text, min_words=7):
    """Sentences joined until each chunk has >= min_words: tiny fragments ("Tot.") make the model babble."""
    out, cur = [], ''
    for s in [p.strip() for p in re.split(r'(?<=[.!?])\s+', text) if p.strip()]:
        cur = f'{cur} {s}'.strip()
        if len(cur.split()) >= min_words:
            out.append(cur); cur = ''
    if cur:
        if out and len(cur.split()) < 4:
            out[-1] += ' ' + cur
        else:
            out.append(cur)
    return out


def write_wav(out, samples, rate):
    # This preserves the floating-point WAV without requiring TorchCodec.
    import soundfile
    soundfile.write(out, samples, rate, subtype='FLOAT')


def speak(text, out, exaggeration=.6, cfg=.4, ref=None, lang='en'):
    m = model() if lang == 'en' else model_mtl()
    if lang == 'en':
        parts = [p.strip() for p in re.split(r'(?<=[.!?])\s+', fix(text.strip())) if p.strip()]
    else:   # PRONOUNCE respellings are English phonetics; other languages get their own fixes
        parts = groups(fix_de(text.strip()) if lang == 'de' else text.strip())
    chunks = []
    for p in parts:
        if lang == 'en':
            wav = m.generate(p, audio_prompt_path=ref, exaggeration=exaggeration, cfg_weight=cfg)
        else:
            # the multilingual model sometimes runs on with babble after the sentence: retry, then hard-trim
            limit = max(len(p.split()) * .55, len(p) / 10) + 1.2
            for attempt in range(3):
                wav = m.generate(p, language_id=lang, audio_prompt_path=ref, exaggeration=min(exaggeration, .5), cfg_weight=.5)
                if wav.shape[-1] / m.sr <= limit:
                    break
            n = int(limit * m.sr)
            if wav.shape[-1] > n:
                wav = wav[..., :n].clone()
                fade = int(.15 * m.sr)
                import torch
                wav[..., -fade:] *= torch.linspace(1, 0, fade)
        chunks.append(wav.squeeze(0).numpy())
        pause = .32 if p.endswith(('?', '!')) else .2
        chunks.append(np.zeros(int(m.sr * pause), np.float32))
    write_wav(out, np.concatenate(chunks), m.sr)
    return out


if __name__ == '__main__':
    a = sys.argv[1:]
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    text = open(a[0], encoding='utf-8').read()
    print(speak(text, a[1], float(opt('--exaggeration', .6)), float(opt('--cfg', .4)), opt('--ref', None)))
