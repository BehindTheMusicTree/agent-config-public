"""Pi packages, per-model thinking levels, enabled models and retry delays that a source requires in ~/.pi/agent/settings.json.

A source may ship settings/pi-packages.json with {"required": ["npm:name", "npm:@scope/name"]}. The
declarations are unversioned, so the user's own pins and filtered object sources stay as they are.
Requiring a package declares it in settings.json; Pi installs it on the next start or /reload, and
a failed download is reported by Pi, not by this synchronization. The package runs with Pi's
privileges, so only require packages you trust.

One source may ship settings/pi-thinking-levels.json with {"models": {"provider/model-id": "level"}}. Pi
starts a model on its level (modelThinkingLevels). Every profile synchronization rewrites the listed models and
keeps the others; an explicit effort still applies for the session.

One source may ship settings/pi-enabled-models.json with {"models": ["provider/model-id"]}. Pi scopes /model and
model cycling to them (enabledModels). Every profile synchronization replaces the whole list.

One source may ship settings/pi-retry.json with {"maxRetries": n, "baseDelayMs": n, "maxAgentDelayMs": n}. Pi retries a
transient error with a delay that doubles from baseDelayMs up to maxAgentDelayMs (retry). Every profile synchronization
rewrites these three keys and keeps the other retry settings.
"""
import importlib.util
import json
import re
from collections.abc import Iterable
from typing import Any
from pathlib import Path

FRAGMENT = 'settings/pi-packages.json'
THINKING_FRAGMENT = 'settings/pi-thinking-levels.json'
ENABLED_FRAGMENT = 'settings/pi-enabled-models.json'
RETRY_FRAGMENT = 'settings/pi-retry.json'
RETRY_KEYS = ('maxRetries', 'baseDelayMs', 'maxAgentDelayMs')
_CAP_SPEC = importlib.util.spec_from_file_location('effort_cap', Path(__file__).resolve().parent / 'effort_cap.py')
if _CAP_SPEC is None or _CAP_SPEC.loader is None:
    raise ImportError('Cannot load effort_cap.py')
effort_cap = importlib.util.module_from_spec(_CAP_SPEC)
_CAP_SPEC.loader.exec_module(effort_cap)
THINKING_LEVELS = effort_cap.EFFORTS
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


def load_fragment(roots: Iterable[Path], fragment: str, keys: Iterable[str]) -> tuple[Path, dict[str, Any]] | None:
    """Return the path and object, holding exactly these keys, of the one source that ships the fragment (none: None)."""
    paths = [root / fragment for root in roots]
    paths = [path for path in paths if path.exists() or path.is_symlink()]
    if not paths:
        return None
    if len(paths) > 1:
        raise ValueError(f'{fragment}: shipped by more than one source: {", ".join(map(str, paths))}')
    path = paths[0]
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'{path}: must be a regular file')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    if not isinstance(data, dict) or set(data) != set(keys):
        raise ValueError(f'{path}: expected only the keys {", ".join(keys)}')
    return path, data


def is_model_key(model: Any) -> bool:
    if not isinstance(model, str):
        return False
    provider, _, name = model.partition('/')
    return bool(provider and name)


def load_thinking_levels(roots: Iterable[Path]) -> dict[str, str]:
    """Return the thinking level of each model, from the one source that ships the fragment (none: empty)."""
    loaded = load_fragment(roots, THINKING_FRAGMENT, ('models',))
    if loaded is None:
        return {}
    path, models = loaded[0], loaded[1]['models']
    if not isinstance(models, dict):
        raise ValueError(f'{path}: models must be an object')
    for model, level in models.items():
        if not is_model_key(model):
            raise ValueError(f'{path}: {model!r} is not a provider/model-id key')
        if level not in THINKING_LEVELS:
            raise ValueError(f'{path}: {model}: {level!r} is not one of {", ".join(THINKING_LEVELS)}')
        effort_cap.check(model.partition('/')[2], level, str(path))
    return models


def load_enabled_models(roots: Iterable[Path]) -> list[str]:
    """Return the enabled models, from the one source that ships the fragment (none: empty)."""
    loaded = load_fragment(roots, ENABLED_FRAGMENT, ('models',))
    if loaded is None:
        return []
    path, models = loaded[0], loaded[1]['models']
    if not isinstance(models, list) or not models:
        raise ValueError(f'{path}: models must be a non-empty list')
    for model in models:
        # Exact ids only: a glob or a ":level" suffix would widen the scope or compete with pi-thinking-levels.json.
        # Other colons belong to real ids, such as "name:free".
        if (not is_model_key(model) or any(char in model for char in '*?[]{}')
                or (':' in model and model.rsplit(':', 1)[1] in THINKING_LEVELS)):
            raise ValueError(f'{path}: {model!r} is not an exact provider/model-id')
    if len(set(models)) != len(models):
        raise ValueError(f'{path}: duplicate models')
    return models


def load_retry(roots: Iterable[Path]) -> dict[str, int]:
    """Return the retry settings, from the one source that ships the fragment (none: empty)."""
    loaded = load_fragment(roots, RETRY_FRAGMENT, RETRY_KEYS)
    if loaded is None:
        return {}
    path, retry = loaded
    for key in RETRY_KEYS:
        value = retry[key]
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f'{path}: {key} must be a positive integer')
    if retry['baseDelayMs'] > retry['maxAgentDelayMs']:
        raise ValueError(f'{path}: baseDelayMs must not exceed maxAgentDelayMs')
    return retry


def merge_retry(data: dict[str, Any], retry: dict[str, int], path: Path) -> None:
    """Set the declared keys in retry, keeping the other ones; mutates data (the settings object)."""
    if not retry:
        return
    current = data.setdefault('retry', {})
    if not isinstance(current, dict):
        raise ValueError(f'{path}: retry must be an object')
    current.update(retry)


def merge_thinking_levels(data: dict[str, Any], levels: dict[str, str], path: Path) -> None:
    """Set the declared levels in modelThinkingLevels, keeping other models; mutates data (the settings object)."""
    if not levels:
        return
    current = data.setdefault('modelThinkingLevels', {})
    if not isinstance(current, dict):
        raise ValueError(f'{path}: modelThinkingLevels must be an object')
    current.update(levels)
