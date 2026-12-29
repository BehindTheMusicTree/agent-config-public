#!/usr/bin/env python3
"""Prepare a snapshot from a published GitHub release without touching the checkout."""
import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from types import ModuleType
from typing import Any, cast

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('prepare_release', ROOT / 'scripts/prepare-release.py')
if spec is None or spec.loader is None:
    raise ImportError('Cannot load prepare-release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
# Loaded now: cleanup may delete the snapshot this launcher runs from.
cleanup_spec = importlib.util.spec_from_file_location('profile_cleanup', ROOT / 'scripts/profile_cleanup.py')
if cleanup_spec is None or cleanup_spec.loader is None:
    raise ImportError('Cannot load profile_cleanup.py')
profile_cleanup = importlib.util.module_from_spec(cleanup_spec)
cleanup_spec.loader.exec_module(profile_cleanup)


def load_snapshot_sync(snapshot: Path, name: str) -> ModuleType:
    """Load the installer from the verified snapshot being installed, not from the checkout
    that launched this script: packaging and verification must match the release's own
    contents, or a release that adds plugin content is silently installed incomplete."""
    script = snapshot / 'scripts/sync-local-release.py'
    if not script.is_file():
        raise ValueError(f'Release has no installer: {script}')
    sync_spec = importlib.util.spec_from_file_location(name, script)
    if sync_spec is None or sync_spec.loader is None:
        raise ImportError(f'Cannot load {script}')
    module = importlib.util.module_from_spec(sync_spec)
    sync_spec.loader.exec_module(module)
    return module


TAG = re.compile(r'v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)')
REPOSITORY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*')


def published_tag(repo: str, version: str | None = None) -> str:
    if not REPOSITORY.fullmatch(repo):
        raise ValueError(f'Invalid GitHub repository: {repo}')
    if version is not None and not TAG.fullmatch(version):
        raise ValueError(f'Invalid stable release tag: {version}')
    command = ['gh', 'release', 'view']
    if version:
        command.append(version)
    command.extend(['--repo', repo, '--json', 'tagName,isDraft,isPrerelease'])
    output = subprocess.run(command, check=True, capture_output=True, text=True).stdout
    data = json.loads(output)
    tag = data.get('tagName')
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError('Release does not have a stable version tag')
    if data.get('isDraft') is not False or data.get('isPrerelease') is not False:
        raise ValueError(f'Release {tag} is a draft or prerelease')
    if version is not None and tag != version:
        raise ValueError(f'Release tag {tag} does not match requested version {version}')
    return tag


def fetch_tag(remote: str, tag: str, directory: Path) -> None:
    if not TAG.fullmatch(tag):
        raise ValueError(f'Invalid stable release tag: {tag}')
    subprocess.run(['git', 'init', '--bare', '-q', str(directory)], check=True, capture_output=True)
    ref = f'refs/tags/{tag}'
    subprocess.run(['git', '-C', str(directory), 'fetch', '--no-tags', '--', remote, f'{ref}:{ref}'],
                   check=True, capture_output=True)


def prepare_remote(repo: str, version: str | None, releases: Path) -> Path:
    tag = published_tag(repo, version)
    with tempfile.TemporaryDirectory(prefix='agent-config-remote-') as temp:
        checkout = Path(temp) / 'repository.git'
        fetch_tag(f'https://github.com/{repo}.git', tag, checkout)
        return cast(Path, release.prepare(checkout, tag, releases))


def verify_repository(repo: str, expected_id: object) -> None:
    if not isinstance(expected_id, str) or not re.fullmatch(r'R_[A-Za-z0-9_-]+', expected_id):
        raise ValueError(f'Invalid immutable repository id: {repo}')
    result = subprocess.run(['gh', 'repo', 'view', repo, '--json', 'id,nameWithOwner'],
                            check=True, capture_output=True, text=True)
    data = json.loads(result.stdout)
    if data.get('id') != expected_id or data.get('nameWithOwner', '').lower() != repo.lower():
        raise ValueError(f'Repository identity changed; update the profile explicitly: {repo}')


def prepare_profile(profile: object, releases: Path) -> dict[str, Path]:
    if not isinstance(profile, dict) or set(profile) != {'version', 'public', 'private'} or profile['version'] != 1:
        raise ValueError('Invalid release profile')
    public = profile['public']
    private = profile['private']
    if (not isinstance(public, dict) or set(public) != {'repo', 'id'}
            or not isinstance(public['repo'], str) or not REPOSITORY.fullmatch(public['repo'])):
        raise ValueError('Invalid public repository')
    if (not isinstance(private, dict) or set(private) - {'repo', 'id', 'version'} or not {'repo', 'id'} <= set(private)
            or not isinstance(private['repo'], str) or not REPOSITORY.fullmatch(private['repo'])
            or (private.get('version') is not None and (not isinstance(private['version'], str)
                                                        or not TAG.fullmatch(private['version'])))):
        raise ValueError('Invalid private repository')
    if public['repo'].lower() == private['repo'].lower():
        raise ValueError('Public and private repositories must be distinct')
    verify_repository(public['repo'], public['id'])
    verify_repository(private['repo'], private['id'])
    private_source = prepare_remote(private['repo'], private.get('version'), releases / 'private')
    dependency = json.loads((private_source / 'agent-config-dependency.json').read_text())
    if (not isinstance(dependency, dict) or set(dependency) != {'repo', 'tag'}
            or dependency['repo'] != public['repo'] or not isinstance(dependency['tag'], str)
            or not TAG.fullmatch(dependency['tag'])):
        raise ValueError('Private release has an invalid public dependency')
    public_source = prepare_remote(public['repo'], dependency['tag'], releases / 'public')
    return {'public': public_source, 'private': private_source}


@contextlib.contextmanager
def synchronization_lock(releases: Path) -> Iterator[None]:
    root = releases.parent
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.sync.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Another synchronization is running') from error
        yield


def require_installer(sync: ModuleType) -> None:
    """Refuse a release snapshot that predates the Pi and Kiro installer; its code must not run against these homes."""
    if 'homes' not in inspect.signature(sync.synchronize_sources).parameters:
        raise ValueError('The active release predates the Pi and Kiro-only installer; migrate it manually before synchronizing')


ALERT_STATE = 'auto-sync-alert.json'
ALERT_TITLE = 'agent-config'


def notify(message: str) -> bool:
    """Show a macOS notification; the text is an argv item, never interpolated into the script."""
    text = ' '.join(message.split())[:200]
    try:
        result = subprocess.run(['osascript', '-e', 'on run argv', '-e',
                                 'display notification (item 1 of argv) with title (item 2 of argv)', '-e', 'end run',
                                 '--', text, ALERT_TITLE], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        sys.stderr.write(f'alert not delivered: {error}\n')
        return False
    if result.returncode != 0:
        sys.stderr.write(f'alert not delivered: {result.stderr.strip()[-200:]}\n')
        return False
    return True


def update_alert(releases: Path, message: str | None) -> None:
    """Alert once per distinct problem, and once more when a run succeeds after an alerted one.

    message is None for a healthy run. The state lives next to active-sources.json, outside every repository.
    """
    state = releases.parent / ALERT_STATE
    if state.is_symlink() or (state.exists() and not state.is_file()):
        raise ValueError(f'Refusing unmanaged alert state: {state}')
    stored = None
    if state.exists():
        data = json.loads(state.read_text())
        if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('key'), str):
            raise ValueError(f'Invalid alert state: {state}')
        stored = data['key']
    if message is None:
        if stored is not None and notify('Skill synchronization restored'):
            state.unlink()
        return
    key = hashlib.sha256(message.encode('utf-8')).hexdigest()
    if key == stored or not notify(message):
        return
    fd, filename = tempfile.mkstemp(prefix='.auto-sync-alert-', dir=releases.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump({'version': 1, 'key': key}, stream)
        os.replace(filename, state)
    finally:
        Path(filename).unlink(missing_ok=True)


def record_outcome(releases: Path, message: str | None) -> None:
    try:
        update_alert(releases, message)
    except (OSError, ValueError) as error:
        sys.stderr.write(f'alert state not updated: {error}\n')


def runtime_roots(base: Path) -> dict[str, Path]:
    """Source paths that stay valid across releases; lexical on purpose, so they are never resolved."""
    return {name: base / 'runtime' / name for name in ('public', 'private')}


def runtime_pair(base: Path, sources: dict[str, Path]) -> Path:
    return base / 'runtime-pairs' / f'{sources["public"].name}-{sources["private"].name}'


def require_managed_runtime(base: Path) -> None:
    pairs = base / 'runtime-pairs'
    if pairs.is_symlink() or (pairs.exists() and not pairs.is_dir()):
        raise ValueError(f'Refusing unmanaged runtime pairs: {pairs}')
    runtime = base / 'runtime'
    if (runtime.exists() or runtime.is_symlink()) and not (runtime.is_symlink()
            and Path(os.readlink(runtime)).parent == Path(pairs.name)):
        raise ValueError(f'Refusing unmanaged runtime link: {runtime}')


def pair_matches(pair: Path, sources: dict[str, Path]) -> bool:
    return (pair.is_dir() and not pair.is_symlink()
            and sorted(path.name for path in pair.iterdir()) == sorted(sources)
            and all((pair / name).is_symlink() and os.readlink(pair / name) == str(source)
                    for name, source in sources.items()))


def checked_runtime_pair(base: Path, sources: dict[str, Path]) -> Path:
    require_managed_runtime(base)
    pair = runtime_pair(base, sources)
    if (pair.exists() or pair.is_symlink()) and not pair_matches(pair, sources):
        raise ValueError(f'Refusing modified runtime pair: {pair}')
    return pair


def publish_runtime(base: Path, sources: dict[str, Path]) -> None:
    """Point base/runtime at both sources in one atomic replace, so the two owners switch together."""
    pair = checked_runtime_pair(base, sources)
    pair.parent.mkdir(exist_ok=True)
    if not pair.exists():
        with tempfile.TemporaryDirectory(prefix='.pair-', dir=pair.parent) as temporary:
            staged = Path(temporary) / 'pair'
            staged.mkdir()
            for name, source in sources.items():
                (staged / name).symlink_to(source, target_is_directory=True)
            os.rename(staged, pair)
    with tempfile.TemporaryDirectory(prefix='.runtime-', dir=base) as temporary:
        link = Path(temporary) / 'runtime'
        link.symlink_to(pair.relative_to(base), target_is_directory=True)
        os.replace(link, base / 'runtime')


def points_to_pair(base: Path, pair: Path) -> bool:
    runtime = base / 'runtime'
    return runtime.is_symlink() and os.readlink(runtime) == str(pair.relative_to(base))


def check_runtime(base: Path, sources: dict[str, Path]) -> None:
    require_managed_runtime(base)
    pair = runtime_pair(base, sources)
    if not points_to_pair(base, pair) or not pair_matches(pair, sources):
        raise ValueError('Runtime links do not match the active sources')


def pending_reload(base: Path) -> Path:
    """Exists while Pi's files may have changed without open sessions having been told to reload."""
    return base / '.pi-reload-pending'


def require_managed_pending_reload(base: Path) -> None:
    path = pending_reload(base)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'Refusing unmanaged pending reload notice: {path}')


def require_pi_reload(base: Path) -> None:
    """Record the notice before installing: a run that dies after it no longer shows drift on retry."""
    require_managed_pending_reload(base)
    pending_reload(base).touch()


def send_pi_reload(base: Path, sync: ModuleType, pi_home: Path | None) -> None:
    path = pending_reload(base)
    if pi_home and path.exists():
        sync.publish_pi_reload(pi_home, [path])
        path.unlink()


def runtime_arguments(sync: ModuleType, releases: Path) -> dict[str, Any]:
    return {'runtime_roots': runtime_roots(releases.parent.absolute())} if getattr(sync, 'SUPPORTS_RUNTIME_ROOTS', False) else {}


def settings_path(releases: Path) -> Path:
    return releases.parent / 'local-settings.json'


def require_local_support(sync: ModuleType) -> None:
    if 'local' not in inspect.signature(sync.synchronize_sources).parameters:
        raise ValueError('The release to install predates local settings; reset them with scripts/local-settings.py reset')


def local_arguments(sync: ModuleType, releases: Path) -> dict[str, Any]:
    """Return the installer's keyword arguments for the machine's local settings; none when there is no file."""
    path = settings_path(releases)
    if not (path.exists() or path.is_symlink()):
        return {}
    require_local_support(sync)
    return {'local': sync.local_settings.read(path)}


def active_sources(releases: Path) -> dict[str, Path]:
    """Return the validated snapshots recorded in the active profile state."""
    state_path = releases.parent / 'active-sources.json'
    if state_path.is_symlink():
        raise ValueError(f'Refusing symlinked profile state: {state_path}')
    state = json.loads(state_path.read_text())
    if state.get('version') != 1 or set(state.get('sources', {})) != {'public', 'private'}:
        raise ValueError('Invalid active profile state')
    sources = {}
    for name, path in state['sources'].items():
        source = Path(path)
        expected_parent = (releases / 'sources' / name).resolve()
        if not source.is_absolute() or source.is_symlink() or source.resolve().parent != expected_parent:
            raise ValueError(f'Invalid active source: {name}')
        sources[name] = source.resolve()
    return sources


def apply_local_settings(releases: Path, homes: dict[str, Path], change: Callable[[dict[str, Any]], dict[str, Any]], *, replace: bool = False) -> dict[str, Any]:
    """Change the local settings and reinstall the active sources with them, without contacting GitHub.

    change maps the current settings to the new ones; replace starts from an empty file, so an unreadable one can
    still be reset. A failed installation restores the previous file.
    """
    with synchronization_lock(releases):
        profile_cleanup.require_registered_homes(releases.parent, homes)
        sources = active_sources(releases)
        sync = load_snapshot_sync(sources['public'], 'sync_local_settings')
        require_installer(sync)
        require_local_support(sync)
        runtime = runtime_arguments(sync, releases)
        if runtime:
            # Unmanaged paths and modified pairs get no remedy below: a synchronization refuses them too.
            checked_runtime_pair(releases.parent, sources)
            try:
                check_runtime(releases.parent, sources)
            except ValueError as error:
                raise ValueError(f'{error}: synchronize the profile first (if the synchronization rejects the '
                                 f'local settings, remove {settings_path(releases)})') from error
        path = settings_path(releases)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f'Refusing unmanaged local settings: {path}')
        before = path.read_text(encoding='utf-8') if path.exists() else None
        current = {'version': 1} if replace else sync.local_settings.read(path) or {'version': 1}
        candidate = sync.local_settings.validate(change(current), path)
        local = candidate if len(candidate) > 1 else None
        # Validates the candidate and every write before the file changes.
        sync.plan_sources(sources, homes=homes, local=local, **runtime)
        drift = sync.pi_drift(sources, homes['pi'], local=local, **runtime) if 'pi' in homes else []
        if drift:
            require_pi_reload(releases.parent)
        sync.local_settings.write(path, candidate)
        try:
            sync.synchronize_sources(sources, homes=homes, local=local, **runtime)
        except BaseException:
            sync.local_settings.write_text(path, before)
            raise
        send_pi_reload(releases.parent, sync, homes.get('pi'))
        return cast(dict[str, Any], candidate)


def cli_gaps(sync: ModuleType, homes: dict[str, Path]) -> list[str]:
    """Return the graphify CLI gaps; snapshots from before external skills declare none."""
    external = getattr(sync, 'external_skills', None)
    return external.cli_gaps(homes) if external else []


def external_gaps(sources: dict[str, Path], homes: dict[str, Path]) -> list[str]:
    return cli_gaps(load_snapshot_sync(sources['public'], 'external_gaps'), homes)


def record_active_profile(base: Path, sources: dict[str, Path]) -> None:
    """Record the installed sources in the profile state, then point current-profile at the public one."""
    filename = None
    try:
        fd, filename = tempfile.mkstemp(prefix='.active-sources-', dir=base)
        with os.fdopen(fd, 'w') as stream:
            json.dump({'version': 1, 'sources': {name: str(path) for name, path in sources.items()}}, stream, indent=2)
            stream.write('\n')
        os.replace(filename, base / 'active-sources.json')
        with tempfile.TemporaryDirectory(prefix='.profile-active-', dir=base) as temporary:
            link = Path(temporary) / 'current-profile'
            link.symlink_to(sources['public'], target_is_directory=True)
            os.replace(link, base / 'current-profile')
    except OSError as error:
        raise RuntimeError(f'Sources installed but active profile could not be recorded: {error}') from error
    finally:
        if filename:
            Path(filename).unlink(missing_ok=True)


def synchronize_profile(profile: object, releases: Path, homes: dict[str, Path], adopt_from: str | None = None, install_cli: bool = False, *, confirm_prune_migration: bool = False) -> dict[str, Path]:
    with synchronization_lock(releases):
        profile_cleanup.require_registered_homes(releases.parent, homes)
        state = releases.parent / 'active-sources.json'
        if state.is_symlink() or (state.exists() and not state.is_file()):
            raise ValueError(f'Refusing unmanaged profile state: {state}')
        if state.exists():
            current = json.loads(state.read_text())
            if (not isinstance(current, dict) or current.get('version') != 1
                    or not isinstance(current.get('sources'), dict)):
                raise ValueError(f'Invalid active profile state: {state}')
        active = releases.parent / 'current-profile'
        if (active.exists() and not active.is_symlink()) or (active.is_symlink()
                and active.resolve().parent != (releases / 'sources/public').resolve()):
            raise ValueError(f'Refusing unmanaged active profile link: {active}')
        require_managed_runtime(releases.parent)
        require_managed_pending_reload(releases.parent)
        if state.exists() and active.is_symlink():
            # A scheduled run never installs the CLI, so a CLI gap must not force a full re-synchronization on every run.
            try:
                sources = check_profile(profile, releases, homes, require_cli=install_cli)
            except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
                pass
            else:
                sync = load_snapshot_sync(sources['public'], 'sync_profile_cleanup')
                prune_superseded(sync, releases, homes, sources, confirm=confirm_prune_migration)
                return sources
        sources = prepare_profile(profile, releases / 'sources')
        sync = load_snapshot_sync(sources['public'], 'sync_profile')
        require_installer(sync)
        runtime = runtime_arguments(sync, releases)
        base = releases.parent
        runtime_changed = False
        if runtime:
            pair = checked_runtime_pair(base, sources)
            runtime_changed = not (points_to_pair(base, pair) and pair.is_dir())
        if install_cli and sync.external_skills.cli_gaps(homes):
            sync.external_skills.install_cli()
        arguments = local_arguments(sync, releases) | runtime
        pi_home = homes.get('pi')
        pi_drift_before = sync.pi_drift(sources, pi_home, **arguments) if pi_home else []
        if pi_home and (pi_drift_before or runtime_changed):
            require_pi_reload(base)
        sync.synchronize_sources(sources, homes=homes, adopt_from=adopt_from, **arguments)
        record_active_profile(base, sources)
        activate_runtime(base, sources)
        send_pi_reload(base, sync, pi_home)
        prune_superseded(sync, releases, homes, sources, confirm=confirm_prune_migration)
        return sources


def prune_superseded(sync: ModuleType, releases: Path, homes: dict[str, Path], sources: dict[str, Path], *,
                     confirm: bool) -> None:
    """Remove superseded copies, only once the active installation is complete and free of drift."""
    base = releases.parent
    try:
        runtime = runtime_arguments(sync, releases)
        if not runtime:
            profile_cleanup.revoke(base)
            return
        if 'pi' in homes and pending_reload(base).exists():
            return
        check_runtime(base, sources)
        targets, changes = sync.plan_sources(sources, homes=homes, **(local_arguments(sync, releases) | runtime))
        if any(links for _, _, links in targets) or changes:
            raise ValueError('The installation differs from the active sources')
        profile_cleanup.run(releases, homes, sources, confirm=confirm)
    except (OSError, ValueError) as error:
        raise RuntimeError(f'Sources installed but superseded copies were not pruned: {error}') from error


def activate_runtime(base: Path, sources: dict[str, Path]) -> None:
    try:
        publish_runtime(base, sources)
    except (OSError, ValueError) as error:
        raise RuntimeError(f'Sources installed but runtime links could not be published: {error}') from error


def check_profile(profile: object, releases: Path, homes: dict[str, Path], require_cli: bool = True) -> dict[str, Path]:
    sources = active_sources(releases)
    active = releases.parent / 'current-profile'
    if not active.is_symlink() or active.resolve() != sources['public']:
        raise ValueError('Active profile updater does not match the public release')
    check_runtime(releases.parent, sources)
    if 'pi' in homes and pending_reload(releases.parent).exists():
        raise ValueError('A Pi reload notice is still pending')
    with tempfile.TemporaryDirectory(prefix='agent-profile-check-') as temporary:
        expected = prepare_profile(profile, Path(temporary) / 'releases')
        for name, source in sources.items():
            if expected[name].name != source.name or release.tree_digest(expected[name]) != release.tree_digest(source):
                raise ValueError(f'Active snapshot does not match published release: {name}')
    sync = load_snapshot_sync(sources['public'], 'sync_profile_check')
    require_installer(sync)
    arguments = local_arguments(sync, releases) | runtime_arguments(sync, releases)
    targets, changes = sync.plan_sources(sources, homes=homes, **arguments)
    if any(links for _, _, links in targets) or changes:
        raise ValueError('Skills, instructions, global Git ignores, the compaction settings, the Pi packages or the Pi and Kiro hooks differ from active sources')
    if require_cli:
        gaps = cli_gaps(sync, homes)
        if gaps:
            raise ValueError('; '.join(gaps))
    return sources


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True, help='JSON profile containing public and private repositories')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--sync-local', action='store_true', help='synchronize Kiro, Pi and global instructions')
    mode.add_argument('--check', action='store_true', help='verify installation without making changes')
    parser.add_argument('--kiro-home', type=Path, default=Path.home() / '.kiro', help='Kiro home for skills and steering')
    parser.add_argument('--pi-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.pi/agent')), help='Pi home for skills, AGENTS.md and extensions')
    parser.add_argument('--adopt-from', type=Path, default=ROOT if (ROOT / '.git').exists() else None)
    parser.add_argument('--releases', type=Path, default=Path.home() / '.local/share/agent-config/releases')
    parser.add_argument('--alert', choices=('none', 'macos'), default='none', help='with --sync-local or --check: notify failures, incomplete skill synchronization and the recovery through macOS notifications')
    parser.add_argument('--confirm-prune-migration', action='store_true', help='once, with --sync-local: confirm that the homes are exclusive to this profile and that sessions opened before the runtime migration or before the release that changed how skills locate their scripts were restarted, which enables deleting superseded releases')
    parser.add_argument('--install-missing-cli', action='store_true', help='interactive only, with --sync-local: install the pinned graphify CLI with uv when it is missing or not pinned')
    args = parser.parse_args()
    if args.alert == 'macos' and sys.platform != 'darwin':
        parser.error('--alert macos requires macOS')
    if args.alert == 'macos' and not (args.check or args.sync_local):
        parser.error('--alert macos requires --sync-local or --check')
    if args.install_missing_cli and not (args.sync_local and sys.stdin.isatty()):
        parser.error('--install-missing-cli requires --sync-local in an interactive terminal')
    if args.confirm_prune_migration and (not args.sync_local or args.alert != 'none'):
        parser.error('--confirm-prune-migration requires --sync-local without --alert macos')
    releases = args.releases.expanduser().resolve()
    homes = {'kiro': args.kiro_home.expanduser().resolve(), 'pi': args.pi_home.expanduser().resolve()}
    incomplete = []
    try:
        profile = json.loads(args.profile.expanduser().read_text())
        if args.check:
            path = check_profile(profile, releases, homes)
        elif args.sync_local:
            path = synchronize_profile(profile, releases, homes, args.adopt_from, install_cli=args.install_missing_cli,
                                       confirm_prune_migration=args.confirm_prune_migration)
            if args.alert == 'macos':
                incomplete = external_gaps(path, homes)
        else:
            path = prepare_profile(profile, releases / 'sources')
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        sys.stderr.write(f'Failed to prepare published release: {error}\n')
        if args.alert == 'macos':
            record_outcome(releases, f'Skill synchronization failed: {error}')
        return 1
    if args.alert == 'macos':
        record_outcome(releases, f'Skill synchronization incomplete: {"; ".join(incomplete)}' if incomplete else None)
    sys.stdout.write(f'{path}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
