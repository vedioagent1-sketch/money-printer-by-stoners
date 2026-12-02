"""One subprocess entry point for the subscribed AI command-line clients."""
import subprocess
from collections.abc import Sequence
from typing import Any

from studio.legacy import _UsageShim


def run_cli(command: Sequence[str], *, runner: Any = None, **kwargs: Any) -> Any:
    return (runner if runner is not None else _UsageShim(subprocess)).run(command, **kwargs)
