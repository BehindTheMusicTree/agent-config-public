"""Read, check and write the machine's local model settings (local-settings.json, next to active-sources.json).

The file is never part of a repository. It can only select a released boost profile until a date; default routes
and review models always come from the released sources. The loaders of the released files validate the boost's
meaning; this module only checks the file's shape.
"""
import json
import os
from pathlib import Path
import tempfile
from typing import Any

FILE = 'local-settings.json'
KEYS = ('version', 'boost')
# Keys of earlier releases; refused rather than ignored so that no setting is silently lost.
LEGACY_KEYS = ('routes', 'reviewModels')


def validate(data: Any, path: str | Path = FILE) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get('version') != 1:
        raise ValueError(f'{path}: expected an object with "version": 1')
    if any(key in data for key in LEGACY_KEYS) or ('boost' in data and data['boost'] is None):
        raise ValueError(f'{path}: permanent local overrides are no longer supported; use the previous local-settings.py '
                         'reset route, reset review or reset boost for the affected keys, then retry')
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise ValueError(f'{path}: unknown key {unknown[0]!r}; expected one of {", ".join(KEYS)}')
    if 'boost' in data and not isinstance(data['boost'], dict):
        raise ValueError(f'{path}: "boost" must be an object')
    return data


def read(path: Path) -> dict[str, Any] | None:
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


def write_text(path: Path, text: str | None) -> None:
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


def write(path: Path, data: dict[str, Any]) -> None:
    """Write the settings; a file that would hold no setting is removed."""
    validate(data, path)
    write_text(path, json.dumps(data, indent=2) + '\n' if len(data) > 1 else None)
