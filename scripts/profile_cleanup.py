"""Delete the release snapshots and runtime pairs that the active profile no longer uses.

Nothing is deleted until the operator confirms the migration once. Every candidate is validated before the
first removal, and each removal is journaled so that an interrupted one can be finished safely.
"""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tempfile
from typing import Any

STATE = 'profile-cleanup.json'
OWNERS = ('public', 'private')
COMMIT = '[0-9a-f]{40}'
KEYS = {'public': re.compile(COMMIT), 'private': re.compile(COMMIT), 'pair': re.compile(f'{COMMIT}-{COMMIT}')}
# Hook files of clients that are no longer managed, which can still run a script from a snapshot.
CLIENT_HOOKS = ('.codex/hooks.json', '.claude/settings.json', '.claude/settings.local.json')
TAG = re.compile(r'v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)')
PENDING = ('Cleanup disabled: verify that these homes are used only by this profile and restart the sessions opened '
           'before the runtime migration or before the release that changed how skills locate their scripts, then run '
           '--sync-local --confirm-prune-migration.\n')


def read_state(base: Path) -> dict[str, Any] | None:
    path = base / STATE
    if not (path.exists() or path.is_symlink()):
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Refusing unmanaged cleanup state: {path}')
    invalid = (f'Invalid cleanup state: {path}; delete it to register the homes again with cleanup disabled, '
               'then remove any .prune-* directory left under releases/sources and runtime-pairs')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as error:
        raise ValueError(invalid) from error
    if not (isinstance(data, dict) and set(data) == {'version', 'homes', 'confirmed', 'quarantine'}
            and data['version'] == 1 and isinstance(data['confirmed'], bool)
            and isinstance(data['homes'], dict) and all(isinstance(home, str) for home in data['homes'].values())
            and isinstance(data['quarantine'], list) and all(valid_entry(entry) for entry in data['quarantine'])):
        raise ValueError(invalid)
    return data


def valid_entry(entry: object) -> bool:
    if not isinstance(entry, dict) or set(entry) != {'kind', 'key', 'name', 'device', 'inode'}:
        return False
    kind, key, name = entry['kind'], entry['key'], entry['name']
    return (kind in KEYS and isinstance(key, str) and bool(KEYS[kind].fullmatch(key)) and isinstance(name, str)
            and bool(re.fullmatch(f'\\.prune-{key}-[0-9a-f]{{16}}', name))
            and isinstance(entry['device'], int) and isinstance(entry['inode'], int))


def write_state(base: Path, state: dict[str, Any]) -> None:
    fd, filename = tempfile.mkstemp(prefix='.profile-cleanup-', dir=base)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(state, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(filename, base / STATE)
    finally:
        Path(filename).unlink(missing_ok=True)


def resolved_homes(homes: dict[str, Path]) -> dict[str, str]:
    return {name: str(home.resolve()) for name, home in homes.items()}


def require_registered_homes(base: Path, homes: dict[str, Path]) -> None:
    """Cleanup only protects the homes it knows, so a profile keeps the ones it registered."""
    state = read_state(base)
    if state is not None and state['homes'] != resolved_homes(homes):
        raise ValueError('Profile homes differ from registered homes; use a separate state directory')


def require_separate_homes(releases: Path, homes: dict[str, Path]) -> None:
    pruned = [releases.resolve(), releases.resolve().parent / 'runtime-pairs']
    paths = [Path(home) for home in resolved_homes(homes).values()]
    for index, home in enumerate(paths):
        others = paths[index + 1:] + pruned
        if any(home.is_relative_to(other) or other.is_relative_to(home) for other in others):
            raise ValueError(f'Profile homes must be separate from each other and from the pruned directories: {home}')


def revoke(base: Path) -> None:
    """A release without runtime links renders snapshot paths again, so the confirmation no longer holds."""
    state = read_state(base)
    if state is not None and state['confirmed']:
        write_state(base, state | {'confirmed': False})


def location(releases: Path, kind: str, key: str) -> Path:
    return releases.parent / 'runtime-pairs' / key if kind == 'pair' else releases / 'sources' / kind / key


def require_directory(path: Path) -> os.stat_result:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_dev != path.parent.stat().st_dev:
        raise ValueError(f'Refusing to prune, not a plain directory: {path}')
    return info


def require_snapshot(path: Path) -> None:
    require_directory(path)
    manifest = path / '.agent-config-release.json'
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f'Refusing to prune a snapshot without a release manifest: {path}')
    data = json.loads(manifest.read_text(encoding='utf-8'))
    if not (isinstance(data, dict) and set(data) == {'tag', 'commit'} and data['commit'] == path.name
            and isinstance(data['tag'], str) and TAG.fullmatch(data['tag'])):
        raise ValueError(f'Refusing to prune a snapshot with a mismatched release manifest: {path}')


def require_pair(releases: Path, path: Path) -> None:
    require_directory(path)
    targets = dict(zip(OWNERS, path.name.split('-'), strict=True))
    if sorted(entry.name for entry in path.iterdir()) != sorted(OWNERS) or not all(
            (path / owner).is_symlink() and os.readlink(path / owner) == str(location(releases, owner, commit))
            for owner, commit in targets.items()):
        raise ValueError(f'Refusing to prune a modified runtime pair: {path}')


def candidates(releases: Path, protected: set[tuple[str, str]]) -> list[tuple[str, Path]]:
    """Validate everything that would be removed; pairs come first, as they link to the snapshots."""
    found = []
    for kind in ('pair', *OWNERS):
        parent = location(releases, kind, 'x').parent
        require_directory(parent)
        for path in sorted(parent.iterdir()):
            # Dot names are temporaries and quarantines of unknown origin: never swept.
            if path.name.startswith('.'):
                continue
            if not KEYS[kind].fullmatch(path.name):
                raise ValueError(f'Refusing to prune around an unexpected entry: {path}')
            if (kind, path.name) in protected:
                continue
            if kind == 'pair':
                require_pair(releases, path)
            else:
                require_snapshot(path)
            found.append((kind, path))
    return found


def require_unreferenced(found: list[tuple[str, Path]], homes: dict[str, Path]) -> None:
    """Refuse while a skill link or hook, including those of clients no longer managed, still needs a candidate."""
    doomed = [path.resolve() for kind, path in found if kind != 'pair']
    directories = [home / 'skills' for home in homes.values()]
    directories += [Path.home() / client / 'skills' for client in ('.codex', '.claude')]
    for directory in directories:
        if not directory.is_dir():
            continue
        for entry in sorted(directory.iterdir()):
            if entry.is_symlink() and any(Path(os.path.realpath(entry)).is_relative_to(path) for path in doomed):
                raise ValueError(f'{entry} still points to a superseded release; remove it first')
    for name in CLIENT_HOOKS:
        hooks = Path.home() / name
        if not hooks.is_file():
            continue
        content = hooks.read_text(encoding='utf-8')
        if any(f'sources/{path.parent.name}/{path.name}' in content for path in doomed):
            raise ValueError(f'{hooks} still runs a superseded release; remove that hook first')


def resume(releases: Path, state: dict[str, Any], protected: set[tuple[str, str]]) -> None:
    """Finish the removals that an earlier run journaled."""
    for entry in list(state['quarantine']):
        original = location(releases, entry['kind'], entry['key'])
        quarantine = original.parent / entry['name']
        if quarantine.exists() or quarantine.is_symlink():
            info = require_directory(quarantine)
            if (info.st_dev, info.st_ino) != (entry['device'], entry['inode']):
                raise ValueError(f'Refusing to prune a substituted quarantine: {quarantine}')
            # A removal may have stopped halfway, so a quarantine is never safe to reinstate.
            if (entry['kind'], entry['key']) in protected and not original.exists():
                raise ValueError(f'Refusing to prune, the active copy is only in quarantine: {quarantine}')
            shutil.rmtree(quarantine)
        state['quarantine'].remove(entry)
        write_state(releases.parent, state)


def remove(releases: Path, state: dict[str, Any], kind: str, path: Path) -> None:
    info = require_directory(path)
    name = f'.prune-{path.name}-{secrets.token_hex(8)}'
    entry = {'kind': kind, 'key': path.name, 'name': name, 'device': info.st_dev, 'inode': info.st_ino}
    state['quarantine'].append(entry)
    write_state(releases.parent, state)
    quarantine = path.parent / name
    os.rename(path, quarantine)
    shutil.rmtree(quarantine)
    state['quarantine'].remove(entry)
    write_state(releases.parent, state)


def run(releases: Path, homes: dict[str, Path], sources: dict[str, Path], *, confirm: bool) -> None:
    """Keep only the active sources and their pair. The caller holds the lock and has verified the installation."""
    base = releases.parent
    state = read_state(base)
    if state is None:
        require_separate_homes(releases, homes)
        write_state(base, {'version': 1, 'homes': resolved_homes(homes), 'confirmed': False, 'quarantine': []})
        sys.stderr.write(PENDING)
        return
    require_registered_homes(base, homes)
    if confirm and not state['confirmed']:
        state['confirmed'] = True
        write_state(base, state)
    if not state['confirmed']:
        return
    commits = {owner: sources[owner].name for owner in OWNERS}
    protected = {*commits.items(), ('pair', f'{commits["public"]}-{commits["private"]}')}
    resume(releases, state, protected)
    found = candidates(releases, protected)
    require_unreferenced(found, homes)
    for kind, path in found:
        remove(releases, state, kind, path)
