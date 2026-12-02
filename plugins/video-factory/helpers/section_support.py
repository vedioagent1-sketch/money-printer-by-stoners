"""Expose the same factory settings to standalone media helper entry points."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

try:
    from sections.common import settings as settings
except ModuleNotFoundError as exc:
    if exc.name != 'sections':
        raise
    project = Path(__file__).resolve().parents[3]
    path = project / 'work/agency_management/sections/platform/paths.py'
    spec = spec_from_file_location('_factory_section_paths', path)
    if spec is None or spec.loader is None:
        raise ImportError('Could not load the factory section import paths') from exc
    paths = module_from_spec(spec)
    spec.loader.exec_module(paths)
    paths.add_import_paths()
    from sections.common import settings as settings
