"""Context and errors shared by studio workers and section steps."""
import json
from pathlib import Path
from typing import Any, cast

from studio.state import read_json


class Skip(Exception):
    pass


class Hold(Exception):
    """The video failed a quality bar that more tries will not fix (owner, 22 Nov: a video full of mismatched
    pictures must never be finished or posted). The stage fails at once and shows the reason on the board."""


class Rewind(Exception):
    """The stage repaired the cause of its own hold (for example: set aside the pictures a review rejected, with the
    reviewer's notes for the redraw). The runner runs the pipeline again from stage `to`; stages in `keep` stay done
    (their outputs do not depend on the repair). The step itself limits how often it repairs."""

    def __init__(self, to: str, why: str, keep: tuple[str, ...] = ()) -> None:
        super().__init__(why)
        self.to, self.keep = to, tuple(keep)


class Ctx:
    def __init__(self, cfg: Any, video: Any, stage: Any, last_error: str | None = None) -> None:
        self.cfg, self.video, self.stage, self.last_error = cfg, video, stage, last_error
        self.st: dict[str, Any] = video.load()
        self.dir: Path = video.dir

    @property
    def job_path(self) -> Path | None:
        return Path(self.st['job']) if self.st.get('job') else None

    def job(self) -> dict[str, Any]:
        if not self.job_path or not self.job_path.exists():
            raise RuntimeError(f'job file missing: {self.job_path}')
        return cast(dict[str, Any], json.loads(self.job_path.read_text(encoding='utf-8-sig')))

    def log(self, name: str, text: str) -> None:
        r = self.dir / 'reports'
        r.mkdir(parents=True, exist_ok=True)
        (r / name).write_text(text, encoding='utf-8', errors='replace')


def _tail(s: str | None, n: int = 600) -> str:
    return (s or '').strip()[-n:]


def _pro_job(ctx: Ctx) -> dict[str, Any]:
    p = ctx.dir / 'pro_job.json'
    return cast(dict[str, Any], read_json(p)) if p.exists() else ctx.job()
