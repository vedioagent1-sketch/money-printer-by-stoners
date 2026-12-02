"""Render one local film pilot using the daily film stages and their real quality checks."""
import sys
from pathlib import Path

from studio import stages, stages_pro
from studio.state import Video, read_json


def render_inputs_ready(folder):
    previous = read_json(folder / "pilot.json") or {}
    if previous.get("ok") is not False or (folder / "video.mp4").exists():
        return False
    log = folder / "reports/render.make.log"
    if not log.is_file() or "[exit 0]" in log.read_text(encoding="utf-8"):
        return False
    required = ("pro_job.json", "factcheck.json", "plan.json", "narration.wav",
                "visuals.json", "matchcheck.json", "opening.json")
    return all((folder / name).is_file() and (folder / name).stat().st_size for name in required)


def build(job_path):
    job = read_json(job_path)
    if job.get("pilot") is not True or job.get("post") is not False:
        raise ValueError("expected a local, create-only pilot")
    video = Video(job_path.parent)
    video.save({"job": str(job_path)})
    ctx = stages.Ctx({"python": sys.executable}, video, "pilot")
    film = (job.get("recipe_id") or job.get("pitch", {}).get("format_id") or "film_commentary") == "film_commentary"

    def run(*steps):
        for step in steps:
            print(step.__name__, step(ctx), flush=True)

    reuse = render_inputs_ready(ctx.dir)
    if not reuse:
        run(stages_pro.factcheck, stages_pro.plan)
        if not film:
            run(stages_pro.voice)
        run(stages_pro.visuals, stages_pro.opening)
    if film:
        opening = read_json(ctx.dir / "opening.json") or {}
        if opening.get("ok") is not True:
            raise stages.Hold("Opening picture unavailable: " + (opening.get("note") or "no candidate shows the first line"))
        if not reuse:
            run(stages_pro.voice)
    run(stages_pro.render, stages_pro.review)
    rounds = read_json(ctx.dir / "review.json") or []
    if film and rounds and rounds[-1].get("opening_ok") is False:
        raise stages.Hold("The final opening does not show the first spoken line")
    ok, detail = stages.check_render(ctx)
    if not ok:
        raise RuntimeError(detail)
    for name in ("matchcheck.json", "reports/review_details.md", "CREDITS.md", "subtitles.srt"):
        path = video.dir / name
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f"missing pilot deliverable: {name}")


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
