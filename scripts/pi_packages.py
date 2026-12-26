"""Pi packages that a source requires in ~/.pi/agent/settings.json.

A source may ship settings/pi-packages.json with {"required": ["npm:name", "npm:@scope/name"]}. The
declarations are unversioned, so the user's own pins and filtered object sources stay as they are.
Requiring a package declares it in settings.json; Pi installs it on the next start or /reload, and
a failed download is reported by Pi, not by this synchronization. The package runs with Pi's
privileges, so only require packages you trust.
"""
import json
import re
from collections.abc import Iterable
from typing import Any
from pathlib import Path

FRAGMENT = 'settings/pi-packages.json'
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
