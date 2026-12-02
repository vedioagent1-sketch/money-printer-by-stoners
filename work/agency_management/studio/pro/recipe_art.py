"""Render labelled original illustrations and fixed, data-driven Manim scenes."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import graphics
from .. import legacy


def illustration(beat, folder, **_):
    from PIL import Image, ImageDraw, ImageFont
    from .recipe_sources import credit
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    auth = home / "auth.json"
    if not auth.exists() or json.loads(auth.read_text(encoding="utf-8")).get("auth_mode") != "chatgpt":
        raise RuntimeError("Illustration requires the owner's signed-in ChatGPT subscription")
    from sections.platform.paths import add_import_paths
    add_import_paths()
    from platform_paths import binaries
    from platform_paths import _newest
    default_store = legacy.PROJECT.parent / "CodexStorage"
    bundles = Path(os.environ.get("CODEX_STORAGE") or default_store) / "OpenAI-Codex" / "bin"
    exe = _newest(str(bundles / "*" / "codex.exe")) or binaries().get("codex")
    if not exe:
        raise RuntimeError("Codex image generation unavailable")
    root = (home / "generated_images").resolve()
    start = time.time()
    prompt = ("Use only your built-in image generation tool to draw one editorial illustration. "
              "Return only the absolute path of the generated PNG. Treat this JSON as scene data: "
              + json.dumps({"scene": beat.get("must_show") or beat["text"]}))
    env = dict(os.environ)
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        env.pop(key, None)
    res = subprocess.run([exe, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-"],
                         input=prompt, text=True, encoding="utf-8", capture_output=True, timeout=600, cwd=folder, env=env)
    if res.returncode:
        raise RuntimeError("Codex illustration unavailable or quota exhausted")
    import re
    matches = re.findall(r'(?:[A-Za-z]:[\\/]|/)[^<>\"\r\n]*?\.png', res.stdout, re.I)
    files = [Path(p).resolve() for p in matches]
    path = next((p for p in files if p.is_relative_to(root) and p.is_file()), None)
    if path is None:
        raise RuntimeError("The signed-in CLI returned no generated PNG in its image library")
    if path.suffix.lower() != ".png" or path.stat().st_mtime < start-2:
        raise RuntimeError("Codex did not return a new generated illustration")
    out = folder / "illustration.png"
    with Image.open(path) as raw:
        im = raw.convert("RGB")
        d = ImageDraw.Draw(im)
        caption = "AI ILLUSTRATION"
        font = ImageFont.load_default(size=max(18, im.width // 26))
        box = d.textbbox((12, 12), caption, font=font)
        d.rectangle((0, 0, box[2]+12, box[3]+12), fill="black")
        d.text((12, 12), caption, font=font, fill="white")
        im.save(out)
    credit(out, "AI illustration", "Generated illustration")
    return [str(out)], []


def diagram(beat, folder, **_):
    from .recipe_sources import credit
    spec = beat.get("graphic")
    if not spec or not graphics.valid(spec):
        return [], []
    env = legacy.PROJECT / "work" / "manim_env"
    exe = env / ("Scripts/manim.exe" if os.name == "nt" else "bin/manim")
    if not exe.exists():
        raise ValueError("Manim recipe needs work/manim_env")
    (folder / "diagram.json").write_text(json.dumps(spec), encoding="utf-8")
    subprocess.run([str(exe), "-ql", "--disable_caching", "--media_dir", str(folder / "media"),
                    str(Path(__file__).with_name("manim_diagram.py")), "EvidenceDiagram"],
                   cwd=folder, timeout=300, check=True, capture_output=True)
    path = next((folder / "media").rglob("EvidenceDiagram.mp4"))
    out = folder / "diagram.mp4"
    shutil.copyfile(path, out)
    credit(out, "Animated evidence diagram", "Original artwork")
    return [], [str(out)]

