"""The dashboard's workspace: the same effective configuration and data folders the engine uses.

The engine starts the dashboard with ``STUDIO_CONFIG`` (its config file) and ``FACTORY_DATA`` (its data root), see
``sections/engine/chores.dashboard_tick``; started by hand, the dashboard reads the default ``studio/studio.json``
(``--config`` or ``STUDIO_CONFIG`` choose another, e.g. the shadow config). Every dashboard path to videos, jobs,
TikTok copies and engine files comes from here, never from a hard-coded ``<repo>/outputs``.

The configuration is re-read when its file changes (its revision is the file's size and modification time). An
unreadable or invalid configuration raises ``WorkspaceError``: the dashboard reports it instead of silently falling
back to the production folders.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import threading
from typing import Any

from studio import config as studio_config   # loaded before serving: request threads never import it


class WorkspaceError(RuntimeError):
    """The effective configuration cannot be loaded."""


@dataclass(frozen=True)
class Workspace:
    config_path: Path
    revision: str
    root: Path               # cfg.root: Daily/, Extra/, _studio/, onboarding/ ...
    tiktok: Path             # cfg.tiktok_root
    shadow: bool
    cfg: Any = None

    @property
    def daily(self) -> Path:
        return self.root / 'Daily'

    @property
    def extra(self) -> Path:
        return self.root / 'Extra'

    @property
    def studio_dir(self) -> Path:
        return self.root / '_studio'


_lock = threading.Lock()
_cached: Workspace | None = None
_override: Workspace | None = None


def _config_file() -> Path:
    return Path(os.environ.get('STUDIO_CONFIG') or studio_config.DEFAULT)


def _revision(path: Path) -> str:
    try:
        st = path.stat()
    except OSError as exc:
        raise WorkspaceError(f'configuration file {path.name} cannot be read: {exc.strerror or exc}') from exc
    return f'{st.st_size}-{st.st_mtime_ns}'


def current() -> Workspace:
    """The workspace for this request (cached; reloaded when the configuration file changes)."""
    global _cached
    if _override is not None:
        return _override
    path = _config_file()
    rev = _revision(path) + '|' + os.environ.get('FACTORY_DATA', '')     # FACTORY_DATA moves all data (config.load)
    with _lock:
        if _cached is not None and _cached.config_path == path and _cached.revision == rev:
            return _cached
        try:
            cfg = studio_config.load(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise WorkspaceError(f'configuration file {path.name} is invalid: {exc}') from exc
        _cached = Workspace(config_path=path, revision=rev, root=Path(cfg.root), tiktok=Path(cfg.tiktok_root),
                            shadow=path.resolve() != Path(studio_config.DEFAULT).resolve(), cfg=cfg)
        return _cached


def use(workspace: Workspace | None) -> None:
    """Tests: serve this workspace (None returns to the configured one)."""
    global _override, _cached
    _override, _cached = workspace, None


def for_root(root: Path, tiktok: Path | None = None) -> Workspace:
    """A workspace for a fixture data root (tests)."""
    root = Path(root)
    return Workspace(config_path=root / 'studio.json', revision='fixture', root=root,
                     tiktok=Path(tiktok) if tiktok else root / 'TikTok', shadow=False, cfg=None)


# short helpers for the route modules
def config() -> Any:
    """The engine's effective configuration object (studio.config.Config) for this workspace."""
    ws = current()
    if ws.cfg is not None:
        return ws.cfg
    cfg = studio_config.load()                           # a fixture workspace: the default config, moved to its root
    cfg['root'], cfg['tiktok_root'] = ws.root, ws.tiktok
    return cfg


def data() -> Path:
    return current().root


def daily() -> Path:
    return current().daily


def extra() -> Path:
    return current().extra


def tiktok() -> Path:
    return current().tiktok
