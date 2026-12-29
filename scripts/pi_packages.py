"""Pi packages and per-model thinking levels that a source requires in ~/.pi/agent/settings.json.

A source may ship settings/pi-packages.json with {"required": ["npm:name", "npm:@scope/name"]}. The
declarations are unversioned, so the user's own pins and filtered object sources stay as they are.
Requiring a package declares it in settings.json; Pi installs it on the next start or /reload, and
a failed download is reported by Pi, not by this synchronization. The package runs with Pi's
privileges, so only require packages you trust.

One source may ship settings/pi-thinking-levels.json with {"models": {"provider/model-id": "level"}}. Pi
starts a model on its level (modelThinkingLevels). Every profile synchronization rewrites the listed models and
keeps the others; an explicit effort still applies for the session.
"""
import importlib.util
import json
import re
from collections.abc import Iterable
from typing import Any
from pathlib import Path

FRAGMENT = 'settings/pi-packages.json'
THINKING_FRAGMENT = 'settings/pi-thinking-levels.json'
_CAP_SPEC = importlib.util.spec_from_file_location('effort_cap', Path(__file__).resolve().parent / 'effort_cap.py')
if _CAP_SPEC is None or _CAP_SPEC.loader is None:
    raise ImportError('Cannot load effort_cap.py')
effort_cap = importlib.util.module_from_spec(_CAP_SPEC)
_CAP_SPEC.loader.exec_module(effort_cap)
NPM_DECLARATION = re.compile(r'npm:(?:@[a-z0-9~][a-z0-9._~-]*/)?[a-z0-9~][a-z0-9._~-]*')


def npm_name(source: str) -> str:
    """Return the package name of an npm source, dropping a version after the name but not the scope marker."""
    spec = source[len('npm:'):]
    start = spec.find('/') + 1 if spec.startswith('@') else 0
    version = spec.find('@', start)
    return spec if version < 0 else spec[:version]


def load_required(roots: Iterable[Path]) -> list[str]:
    """Return the required declarations of the sources that ship the fragment, in source order without duplicates."""
    required = []
    for root in roots:
        path = root / FRAGMENT
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'{path}: must be a regular file')
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except json.JSONDecodeError as error:
            raise ValueError(f'{path}: invalid JSON: {error}') from error
        if not isinstance(data, dict) or set(data) != {'required'}:
            raise ValueError(f'{path}: expected only the key "required"')
        declared = data['required']
        if not isinstance(declared, list):
            raise ValueError(f'{path}: required must be a list')
        seen = set()
        for entry in declared:
            if not isinstance(entry, str) or not NPM_DECLARATION.fullmatch(entry):
                raise ValueError(f'{path}: {entry!r} is not an unversioned npm:name or npm:@scope/name declaration')
            if entry in seen:
                raise ValueError(f'{path}: duplicate {entry!r}')
            seen.add(entry)
            if entry not in required:
                required.append(entry)
    return required


def merge_required(data: dict[str, Any], required: Iterable[str], path: Path) -> None:
    """Append the required declarations that no packages entry already names; mutates data (the settings object)."""
    if not required:
        return
    if 'packages' not in data:
        data['packages'] = []
    packages = data['packages']
    if not isinstance(packages, list):
        raise ValueError(f'{path}: packages must be a list')
    declared = set()
    for index, entry in enumerate(packages):
        if isinstance(entry, str):
            source = entry
        elif isinstance(entry, dict) and isinstance(entry.get('source'), str):
            source = entry['source']
        else:
            raise ValueError(f'{path}: packages[{index}] must be a string or an object with a string source')
        if source.startswith('npm:'):
            declared.add(npm_name(source))
    for requirement in required:
        name = npm_name(requirement)
        if name not in declared:
            packages.append(requirement)
            declared.add(name)


def load_thinking_levels(roots: Iterable[Path]) -> dict[str, str]:
    """Return the thinking level of each model, from the one source that ships the fragment (none: empty)."""
    paths = [root / THINKING_FRAGMENT for root in roots]
    paths = [path for path in paths if path.exists() or path.is_symlink()]
    if not paths:
        return {}
    if len(paths) > 1:
        raise ValueError(f'{THINKING_FRAGMENT}: shipped by more than one source: {", ".join(map(str, paths))}')
    path = paths[0]
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'{path}: must be a regular file')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    if not isinstance(data, dict) or set(data) != {'models'} or not isinstance(data['models'], dict):
        raise ValueError(f'{path}: expected only the key "models", an object')
    for model, level in data['models'].items():
        provider, _, name = model.partition('/')
        if not provider or not name:
            raise ValueError(f'{path}: {model!r} is not a provider/model-id key')
        if level not in effort_cap.EFFORTS:
            raise ValueError(f'{path}: {model}: {level!r} is not one of {", ".join(effort_cap.EFFORTS)}')
        effort_cap.check(name, level, str(path))
    return data['models']


def merge_thinking_levels(data: dict[str, Any], levels: dict[str, str], path: Path) -> None:
    """Set the declared levels in modelThinkingLevels, keeping other models; mutates data (the settings object)."""
    if not levels:
        return
    current = data.setdefault('modelThinkingLevels', {})
    if not isinstance(current, dict):
        raise ValueError(f'{path}: modelThinkingLevels must be an object')
    current.update(levels)
