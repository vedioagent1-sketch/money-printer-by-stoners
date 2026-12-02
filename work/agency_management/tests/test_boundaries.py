"""CI architecture rules that keep section dependencies and bootstrapping explicit."""
import ast
from pathlib import Path
import re

AGENCY = Path(__file__).resolve().parents[1]
SECTIONS = AGENCY / 'sections'
HELPERS = AGENCY.parents[1] / 'plugins/video-factory/helpers'


def modules():
    return [*AGENCY.rglob('*.py'), *HELPERS.glob('*.py')]


def test_sections_call_only_declared_sections():
    violations = []
    for file in SECTIONS.glob('*/*.py'):
        section = file.parent.name
        docs = (file.parent / 'README.md').read_text(encoding='utf-8')
        may_call = next(line for line in docs.splitlines() if line.startswith('- May call:'))
        allowed = set(re.findall(r'`sections\.([a-z]+)`', may_call)) | {section, 'base', 'common'}
        tree = ast.parse(file.read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            imports = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            for name in imports:
                parts = name.split('.')
                if len(parts) > 1 and parts[0] == 'sections' and parts[1] not in allowed:
                    violations.append(f'{section}/{file.name}:{node.lineno} imports {name} without declaring it')
    assert not violations, '\n'.join(violations)


def test_import_path_is_only_modified_by_platform():
    violations = []
    for file in modules():
        if file.is_relative_to(SECTIONS / 'platform'):
            continue
        tree = ast.parse(file.read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in ('sys.path.insert', 'legacy._path'):
                violations.append(f'{file.name}:{node.lineno}')
    assert not violations, ', '.join(violations)


def test_owner_settings_are_not_loaded_at_import():
    violations = []
    for file in modules():
        tree = ast.parse(file.read_text(encoding='utf-8-sig'))
        for statement in tree.body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            for node in ast.walk(statement):
                if not isinstance(node, ast.Call):
                    continue
                call = ast.unparse(node)
                if '.read_text(' in call and any(token in call for token in ('config.local.json', 'settings.json', '_LOCAL.read_text')):
                    violations.append(f'{file.name}:{node.lineno}')
    assert not violations, ', '.join(violations)
