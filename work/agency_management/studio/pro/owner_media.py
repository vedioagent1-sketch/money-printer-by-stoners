"""Persist shot boundaries and SigLIP features for an explicitly selected footage folder."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import match


def _run(args):
    return subprocess.run(args, capture_output=True, check=True, timeout=600)


def index(folder, cache, ff):
    root = Path(folder) if folder else None
    if root is None or not root.is_dir():
        raise ValueError("Choose the folder containing your recordings in Setup.")
    cache.mkdir(parents=True, exist_ok=True)
    probe = str(Path(ff).with_name(Path(ff).name.replace("ffmpeg", "ffprobe")))
    shots = []
    for src in sorted(root.rglob("*")):
        if not src.is_file() or src.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
            continue
        stat = src.stat()
        key = hashlib.sha256(f"siglip2-v1:{src.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()
        dest = cache / key
        record = dest / "shots.json"
        if not record.is_file():
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                work = Path(tmp)
                duration = float(_run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)]).stdout)
                scan = _run([ff, "-hide_banner", "-i", str(src), "-an", "-vf",
                             "scale=240:-2,select='gt(scene,0.34)',showinfo", "-f", "null", "-"])
                cuts = [0.0] + [float(t) for t in re.findall(r"pts_time:([0-9.]+)", scan.stderr.decode(errors="replace"))] + [duration]
                entries = []
                for a, b in zip(cuts, cuts[1:]):
                    while b-a >= 0.6:
                        length = min(5.0, b-a)
                        name = f"shot{len(entries):04}.mp4"
                        path = work / name
                        _run([ff, "-v", "error", "-ss", str(a), "-i", str(src), "-t", str(length), "-an",
                              "-vf", "scale='min(iw,960)':-2", "-c:v", "libx264", "-preset", "veryfast", str(path)])
                        frames = match.clip_frames(str(path), ff)
                        if frames:
                            emb = match._img_emb(frames).mean(dim=0)
                            entries.append({"name": name, "embedding": (emb / emb.norm()).tolist()})
                            path.with_suffix(".json").write_text(json.dumps(dict(source="owner", title=src.name,
                                credit="Owner recording", licence="Owner supplied", start=a, end=a+length)), encoding="utf-8")
                        a += length
                (work / "shots.json").write_text(json.dumps(entries), encoding="utf-8")
                try:
                    os.rename(work, dest)
                except OSError:
                    if not record.is_file():
                        raise
        for row in json.loads(record.read_text(encoding="utf-8")):
            shots.append((str(dest / row["name"]), row["embedding"]))
    return shots


def candidates(shots, beat, limit):
    import numpy as np
    if not shots:
        return []
    text = match._text_emb([beat.get("still_query") or beat["text"]])[0].numpy()
    order = sorted(shots, key=lambda row: -np.dot(row[1], text))
    return [path for path, _ in order[:limit]]

