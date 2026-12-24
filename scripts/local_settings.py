"""Read, check and write the machine's local model settings (local-settings.json, next to active-sources.json).

The file is never part of a repository. Its values are applied over the released ones when instructions and
extensions are rendered, so the loaders of the released files validate their meaning; this module only checks
the file's shape.
"""
import json
import os
from pathlib import Path
import tempfile

FILE = 'local-settings.json'
KEYS = ('version', 'boost', 'routes', 'reviewModels')


def validate(data, path=FILE):
    if not isinstance(data, dict) or data.get('version') != 1:
        raise ValueError(f'{path}: expected an object with "version": 1')
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise ValueError(f'{path}: unknown key {unknown[0]!r}; expected one of {", ".join(KEYS)}')
    if 'boost' in data and data['boost'] is not None and not isinstance(data['boost'], dict):
        raise ValueError(f'{path}: "boost" must be an object or null')
    if 'routes' in data and (not isinstance(data['routes'], dict) or not data['routes'] or not all(
            isinstance(cells, list) and len(cells) == 2 and all(isinstance(cell, str) for cell in cells)
            for cells in data['routes'].values())):
        raise ValueError(f'{path}: "routes" must map phases to [preferred, fallback]')
    if 'reviewModels' in data:
        providers = data['reviewModels']
        if (not isinstance(providers, dict) or not providers
                or not all(isinstance(cells, dict) and cells and all(isinstance(cell, str) for cell in cells.values())
                           for cells in providers.values())):
            raise ValueError(f'{path}: "reviewModels" must map providers to depths')
    return data


def read(path):
    """Return the validated settings, or None when the file does not exist."""
    path = Path(path)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'Refusing unmanaged local settings: {path}')
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    return validate(data, path)


def write_text(path, text):
    """Replace the file atomically; None removes it."""
    path = Path(path)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'Refusing unmanaged local settings: {path}')
    if text is None:
        path.unlink(missing_ok=True)
        return
    fd, name = tempfile.mkstemp(prefix='.local-settings-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def write(path, data):
    """Write the settings; a file that would hold no setting is removed."""
    validate(data, path)
    write_text(path, json.dumps(data, indent=2) + '\n' if len(data) > 1 else None)
