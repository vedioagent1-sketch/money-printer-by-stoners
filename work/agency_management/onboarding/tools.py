"""Targeted free-tool discovery: start from a concrete gap, list candidates honestly, install nothing.

Each candidate records where it comes from, its licence, what hardware it needs, roughly how much it downloads, and
whether it can run unattended. It is then labelled for THIS machine with the same four labels the format catalogue
uses. A label of "Worth testing" means: run ``benchmark.py`` on a representative task before relying on it.

Sizes are approximate (they change between releases) and marked as such; the upstream page is the authority.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .models import DeviceProfile, Label


@dataclass(frozen=True)
class Candidate:
    id: str
    gaps: tuple[str, ...]          # keywords of the problems it solves
    name: str
    does: str
    upstream: str
    licence: str
    runs: str                      # local | hosted
    needs: str                     # cpu | vulkan_gpu | cuda | internet
    download: str                  # approximate
    unattended: bool
    note: str = ''


CANDIDATES: tuple[Candidate, ...] = (
    Candidate('whisper_cpp', ('caption', 'subtitle', 'transcri', 'timing', 'german', 'offline', 'speech to text'),
              'whisper.cpp', 'Offline speech-to-text with word timings; many languages', 'https://github.com/ggml-org/whisper.cpp',
              'MIT', 'local', 'cpu', '~0.5 GB for the "small" model (approx.)', True,
              'Alternative to faster-whisper on machines where PyTorch is unwanted'),
    Candidate('kokoro', ('voice', 'narration', 'tts', 'speech'), 'Kokoro TTS', 'Small, fast neural voice (82M parameters)',
              'https://huggingface.co/hexgrad/Kokoro-82M', 'Apache-2.0', 'local', 'cpu', '~0.35 GB (approx.)', True,
              'Lighter than Chatterbox; fewer languages'),
    Candidate('piper', ('voice', 'narration', 'tts', 'speech', 'german', 'offline'), 'Piper', 'Fast offline voices, one file per voice',
              'https://github.com/OHF-Voice/piper1-gpl', 'GPL-3.0 (engine); voice licences vary', 'local', 'cpu',
              '~60 MB per voice (approx.)', True, 'Check each voice model card before commercial use'),
    Candidate('manim', ('animate', 'diagram', 'map', 'route', 'orbit', 'mechanism', 'timeline', 'chart'), 'Manim Community',
              'Precise animated diagrams rendered from code', 'https://www.manim.community', 'MIT', 'local', 'cpu',
              '~0.35 GB with dependencies (approx.)', True, 'Install in its own environment (newer numpy than the media venv)'),
    Candidate('realesrgan_ncnn', ('upscale', 'low resolution', 'blurry', 'archive photo', 'sharpen'), 'Real-ESRGAN (ncnn-vulkan)',
              'Upscales small archive pictures 2-4x', 'https://github.com/xinntao/Real-ESRGAN', 'BSD-3-Clause', 'local',
              'vulkan_gpu', '~50 MB (approx.)', True, 'Runs on integrated GPUs through Vulkan; slow on CPU-only machines'),
    Candidate('rembg', ('cut-out', 'cutout', 'background', 'isolate', 'remove background'), 'rembg', 'Cuts people and objects out of photos',
              'https://github.com/danielgatis/rembg', 'MIT', 'local', 'cpu', '~0.2 GB model download (approx.)', True),
    Candidate('ollama', ('writer', 'script', 'local model', 'offline writing', 'no subscription'), 'Ollama', 'Runs open language models locally',
              'https://ollama.com', 'MIT', 'local', 'cpu', '2-5 GB per model (approx.)', True,
              'Weaker writing than Claude or ChatGPT; useful as a free fallback'),
    Candidate('comfyui', ('ai image', 'illustration', 'generate image', 'painting'), 'ComfyUI + open image models',
              'Local image generation pipelines', 'https://github.com/comfyanonymous/ComfyUI', 'GPL-3.0 (models vary)', 'local',
              'cuda', '5-20 GB with models (approx.)', True, 'Practical only with an NVIDIA GPU'),
    Candidate('hf_zerogpu', ('ai video', 'video generation', 'ai image', 'generate video'), 'Hugging Face Spaces (ZeroGPU)',
              'Hosted demos of open video and image models', 'https://huggingface.co/docs/hub/spaces-zerogpu',
              'Per model', 'hosted', 'internet', 'none', False,
              'Daily GPU quotas and queues; most demos have no supported automation - manual use only'),
)


def _matches(c: Candidate, gap: str) -> int:
    text = gap.lower()
    return sum(1 for g in c.gaps if g in text)


def label(c: Candidate, device: DeviceProfile) -> tuple[Label, str]:
    if c.runs == 'hosted':
        return Label.ONLINE_WITH_LIMITS, c.note
    if c.needs == 'cuda' and not device.cuda:
        return Label.MISSING, 'needs an NVIDIA GPU'
    if c.needs == 'vulkan_gpu' and not device.gpus:
        return Label.MISSING, 'needs a GPU with Vulkan drivers'
    return Label.WORTH_TESTING, 'requirements met - benchmark a representative task before relying on it'


def discover(gap: str, device: DeviceProfile, limit: int = 5) -> list[dict]:
    """Candidates for one concrete gap ("offline German caption timing", "animate a route on a map"), best match
    first. A vague gap ("best video AI") matches little on purpose: describe the actual problem."""
    if len(re.findall(r'\w+', gap)) < 2:
        raise ValueError('describe the gap in a few words, e.g. "offline German caption timing"')
    scored = sorted(((m, c) for c in CANDIDATES if (m := _matches(c, gap))), key=lambda t: -t[0])
    out = []
    for _, c in scored[:limit]:
        lab, why = label(c, device)
        out.append({**asdict(c), 'label': lab.value, 'label_title': lab.title, 'why': why, 'installed': False})
    return out
