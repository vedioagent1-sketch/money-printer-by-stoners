"""Shared, read-only artifact contracts and structured section results."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import importlib
import json
from pathlib import Path
from typing import Literal, cast

SECTIONS = (
    'writing', 'facts', 'planning', 'pictures', 'voice', 'edit', 'review',
    'publish', 'tiktok', 'engine', 'setup', 'ui', 'platform',
)
Severity = Literal['warning', 'error', 'hold', 'wait']


@dataclass(frozen=True)
class Problem:
    severity: Severity
    what: str
    fix_hint: str

    def __post_init__(self) -> None:
        if not self.what.strip() or not self.fix_hint.strip():
            raise ValueError('A section problem needs a description and a fix hint')


@dataclass(frozen=True)
class CheckResult:
    section: str
    problems: tuple[Problem, ...] = ()
    applicable: bool = True

    @property
    def ok(self) -> bool:
        return all(problem.severity == 'warning' for problem in self.problems)

    @property
    def status(self) -> str:
        if not self.applicable:
            return 'not_applicable'
        if not self.ok:
            return 'failed'
        return 'warning' if self.problems else 'passed'

    def as_dict(self) -> dict[str, object]:
        return {'section': self.section, 'ok': self.ok, 'status': self.status,
                'problems': [asdict(problem) for problem in self.problems]}


@dataclass(frozen=True)
class CheckContext:
    folder: Path
    stage: str | None = None
    declared_outputs: tuple[str, ...] = ()
    response_status: int | None = None

    def read(self, artifact: str) -> object:
        try:
            return cast(object, json.loads((self.folder / artifact).read_text(encoding='utf-8-sig')))
        except (OSError, ValueError, RecursionError):
            return None

    def record(self, artifact: str) -> dict[str, object]:
        value = self.read(artifact)
        return cast(dict[str, object], value) if isinstance(value, dict) else {}


@dataclass(frozen=True)
class Artifact:
    name: str
    shape: Literal['file', 'object', 'array'] = 'file'
    required: bool = False

    def problem(self, ctx: CheckContext) -> Problem | None:
        path = ctx.folder / self.name
        if not path.is_file():
            if self.required or self.name in ctx.declared_outputs:
                return Problem('error', f'{self.name} is missing', f'Rerun the step that writes {self.name}.')
            return None
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        data = ctx.read(self.name) if self.shape != 'file' else None
        if not size or (self.shape == 'object' and not isinstance(data, dict)) or (
                self.shape == 'array' and not isinstance(data, list)):
            return Problem('error', f'{self.name} is empty or has the wrong format',
                           f'Recreate {self.name} from the previous section’s output.')
        return None


@dataclass(frozen=True)
class Contract:
    section: str
    inputs: tuple[str, ...]
    outputs: tuple[Artifact, ...]

    def validate(self, ctx: CheckContext) -> CheckResult:
        applicable = (
            ctx.stage is not None
            or any((ctx.folder / item.name).exists() for item in self.outputs)
            or (self.section == 'ui' and ctx.response_status is not None)
            or (self.section == 'tiktok' and (ctx.folder / 'upload.json').is_file())
        )
        if not applicable:
            return CheckResult(self.section, applicable=False)
        severity: Severity = 'warning' if ctx.stage is None else 'error'
        missing = tuple(
            Problem(severity, f'{name} is missing', f'Run the step that creates {name}.')
            for name in self.inputs if not (ctx.folder / name).is_file()
        )
        problems = missing + tuple(problem for item in self.outputs if (problem := item.problem(ctx)) is not None)
        return CheckResult(self.section, problems)


def evaluate(section: str, ctx: CheckContext) -> CheckResult:
    if section not in SECTIONS:
        raise ValueError(f'Unknown section {section}')
    gate = importlib.import_module(f'sections.{section}.checks').gate
    return cast(CheckResult, gate(ctx))
