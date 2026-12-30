#!/usr/bin/env python3
"""Synchronize the Pi and Kiro skills, global instructions, the compaction settings, the Pi packages a source requires, the graphify hooks and Pi extension, and the graphify skill from a local release tag.

Every enabled home (kiro, pi) gets its own skill links and state file. All targets are planned before the first write,
then applied together: a failure restores every completed skill target and the instruction files.
"""
import argparse
import importlib.util
import os
from pathlib import Path
import sys
from collections.abc import Iterable
from types import ModuleType
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
AGENTS = ('kiro', 'pi')
SUPPORTS_RUNTIME_ROOTS = True


def load(name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load {filename}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


releases = load('release_snapshot', 'prepare-release.py')
skills = load('agent_skills', 'sync-skills.py')
instructions = load('global_instructions', 'install-instructions.py')
compact = load('compact_limit', 'sync-compact-limit.py')
pi_packages = load('pi_packages', 'pi_packages.py')
pi_extension = load('pi_extension', 'sync-pi-extension.py')
kiro_hooks = load('kiro_hooks', 'sync-kiro-hooks.py')
external_skills = load('external_skills', 'sync-external-skills.py')
local_settings = load('local_settings', 'local_settings.py')


def selected_homes(homes: dict[str, Path]) -> dict[str, Path]:
    """Return the enabled agent homes as resolved paths; None disables an agent, unknown agents and empty selections fail."""
    unknown = sorted(set(homes) - set(AGENTS))
    if unknown:
        raise ValueError(f'Unknown agent home: {", ".join(unknown)}; supported homes are kiro and pi')
    enabled = {agent: Path(home).expanduser().resolve() for agent, home in homes.items() if home is not None}
    if not enabled:
        raise ValueError('Select at least one agent home: kiro or pi')
    destinations: dict[Path, str] = {}
    for agent in AGENTS:
        if agent not in enabled:
            continue
        destination = (enabled[agent] / 'skills').resolve()
        if destination in destinations:
            raise ValueError(f'{destinations[destination]} and {agent} skill directories must be distinct')
        destinations[destination] = agent
    return {agent: enabled[agent] for agent in AGENTS if agent in enabled}


def hook_roots(sources: dict[str, Path], runtime_roots: dict[str, Path] | None = None) -> tuple[Path, Path | None]:
    """Find the common hook owner and return its content and optional runtime roots."""
    if runtime_roots is not None and (runtime_roots.keys() != sources.keys()
                                      or not all(path.is_absolute() for path in runtime_roots.values())):
        raise ValueError('Runtime roots must be absolute paths for exactly the selected source owners')
    owners = [name for name, root in sources.items() if (root / pi_extension.SCRIPT).is_file()]
    if len(owners) != 1:
        raise ValueError(f'Exactly one source must provide {pi_extension.SCRIPT}, found {len(owners)}')
    owner = owners[0]
    root = sources[owner]
    if not (root / kiro_hooks.SCRIPT).is_file():
        raise ValueError(f'Missing Kiro handoff hook: {root / kiro_hooks.SCRIPT}')
    return root, runtime_roots[owner] if runtime_roots is not None else None


def external_paths(home: Path, agent: str) -> list[Path]:
    return [path for path, _, _ in external_skills.prepare({agent: home})] if home else []


def kiro_compaction_paths(roots: Iterable[Path], kiro_home: Path) -> list[Path]:
    policy = compact.load_policy(roots)
    return [path for path, _, _ in compact.prepare_kiro(policy, kiro_home)] if policy else []


def pi_settings_paths(roots: Iterable[Path], pi_home: Path) -> list[Path]:
    roots = list(roots)
    policy = compact.load_policy(roots)
    return [path for path, _, _ in compact.prepare_pi(policy, pi_home, pi_packages.load_required(roots),
                                                    pi_packages.load_thinking_levels(roots), pi_packages.load_enabled_models(roots),
                                                    pi_packages.load_retry(roots))]


def plan_sources(sources: dict[str, Path], *, homes: dict[str, Path], adopt_from: str | None = None, remove_sources: Iterable[Path] = (), legacy: bool = False, local: dict[str, Any] | None = None, runtime_roots: dict[str, Path] | None = None) -> tuple[Any, list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]]:
    """Plan every write without touching disk: (targets, changes).

    targets is a list of (skills directory, desired links, link changes) per enabled home; changes is the flat list of
    instruction, settings, hook and external skill snapshots (path, before, after).
    """
    homes = selected_homes(homes)
    root, runtime_root = hook_roots(sources, runtime_roots)
    targets = []
    for agent, home in homes.items():
        desired, links = skills.plan_sources(sources, home / 'skills', adopt_from, legacy=legacy,
                                             remove_sources=remove_sources, runtime_roots=runtime_roots)
        targets.append((home / 'skills', desired, links))
    changes = []
    for agent, home in homes.items():
        outputs = instructions.render_sources(sources, agent, runtime_roots=runtime_roots)
        changes.extend(instructions.prepare(home, outputs, agent=agent))
    policy = compact.load_policy(sources.values())
    if policy is not None and 'kiro' in homes:
        changes.extend(compact.prepare_kiro(policy, homes['kiro']))
    if 'pi' in homes:
        changes.extend(compact.prepare_pi(policy, homes['pi'], pi_packages.load_required(sources.values()),
                                          pi_packages.load_thinking_levels(sources.values()),
                                          pi_packages.load_enabled_models(sources.values()),
                                          pi_packages.load_retry(sources.values())))
    if 'pi' in homes:
        changes.extend(pi_extension.prepare(homes['pi'], root, list(sources.values()), local, runtime_root=runtime_root))
    if 'kiro' in homes:
        changes.extend(kiro_hooks.prepare(homes['kiro'], root, runtime_root=runtime_root))
    changes.extend(external_skills.prepare({agent: homes.get(agent) for agent in AGENTS}))
    changes.extend(instructions.prepare_git_ignore())
    if len({path for path, _, _ in changes}) != len(changes):
        raise ValueError('Agent home directories must be distinct')
    return targets, changes


def kiro_drift(sources: dict[str, Path], kiro_home: Path, *, local: dict[str, Any] | None = None, runtime_roots: dict[str, Path] | None = None) -> list[Path]:
    """Return the Kiro paths that differ from the composed sources; an empty list means no drift."""
    root, runtime_root = hook_roots(sources, runtime_roots)
    links = skills.plan_sources(sources, kiro_home / 'skills', runtime_roots=runtime_roots)[1]
    outputs = instructions.render_sources(sources, 'kiro', runtime_roots=runtime_roots)
    files = instructions.prepare(kiro_home, outputs, agent='kiro')
    return ([link for link, _, _ in links] + [path for path, _, _ in files]
            + kiro_compaction_paths(sources.values(), kiro_home)
            + [path for path, _, _ in kiro_hooks.prepare(kiro_home, root, runtime_root=runtime_root)]
            + external_paths(kiro_home, 'kiro'))


def pi_drift(sources: dict[str, Path], pi_home: Path, *, local: dict[str, Any] | None = None, runtime_roots: dict[str, Path] | None = None) -> list[Path]:
    """Return the Pi paths that differ from the composed sources; an empty list means no drift."""
    root, runtime_root = hook_roots(sources, runtime_roots)
    links = skills.plan_sources(sources, pi_home / 'skills', runtime_roots=runtime_roots)[1]
    outputs = instructions.render_sources(sources, 'pi', runtime_roots=runtime_roots)
    files = instructions.prepare(pi_home, outputs, agent='pi')
    return ([link for link, _, _ in links] + [path for path, _, _ in files]
            + pi_settings_paths(sources.values(), pi_home)
            + [path for path, _, _ in pi_extension.prepare(pi_home, root, list(sources.values()), local,
                                                          runtime_root=runtime_root)]
            + external_paths(pi_home, 'pi'))


def publish_pi_reload(pi_home: Path | None, drift: list[Path]) -> None:
    """Tell open Pi sessions to reload after a sync that changed Pi's files; a sync without drift signals nothing."""
    if not pi_home or not drift:
        return
    try:
        pi_extension.publish_reload(pi_home)
    except (OSError, ValueError) as error:
        raise RuntimeError(f'Pi configuration installed, but open sessions were not notified; run /reload in them: {error}') from error


def _undo_skills(targets: Any, snapshots: list[Any]) -> None:
    for (target, _, links), old_state in reversed(list(zip(targets, snapshots))):
        for link, old, new in reversed(links):
            if new is None:
                if link.is_symlink() or link.exists():
                    raise ValueError(f'Cannot safely roll back changed link: {link}')
            elif not link.is_symlink() or os.readlink(link) != new:
                raise ValueError(f'Cannot safely roll back changed link: {link}')
            skills.replace_link(link, old)
        instructions.write_snapshot(target / skills.STATE, old_state)


def _apply_plan(targets: Any, changes: list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]) -> None:
    """Apply every skill target, then the instruction files; on failure, restore the completed skill targets."""
    snapshots = [instructions.snapshot(target / skills.STATE) for target, _, _ in targets]
    done = 0
    try:
        for target, wanted, links in targets:
            skills.apply(target, wanted, links)
            done += 1
        instructions.apply(changes)
    except Exception as error:
        try:
            _undo_skills(targets[:done], snapshots[:done])
        except Exception as rollback_error:
            raise RuntimeError(f'Synchronization failed ({error}); local rollback also failed: {rollback_error}') from error
        raise


def synchronize_sources(sources: dict[str, Path], *, homes: dict[str, Path], adopt_from: str | None = None, remove_sources: Iterable[Path] = (), local: dict[str, Any] | None = None, runtime_roots: dict[str, Path] | None = None) -> dict[str, Path]:
    targets, changes = plan_sources(sources, homes=homes, adopt_from=adopt_from, remove_sources=remove_sources,
                                    local=local, runtime_roots=runtime_roots)
    _apply_plan(targets, changes)
    return sources


def synchronize_source(source: Path, *, homes: dict[str, Path], adopt_from: str | None = None) -> Path:
    """Install one release with the same planner as a profile, keeping the legacy skill state semantics."""
    homes = selected_homes(homes)
    pi_drift_before = pi_drift({'default': source}, homes['pi']) if 'pi' in homes else []
    targets, changes = plan_sources({'default': source}, homes=homes, adopt_from=adopt_from, legacy=True)
    _apply_plan(targets, changes)
    publish_pi_reload(homes.get('pi'), pi_drift_before)
    return source


def synchronize(repo: Path, tag: str, release_dir: Path, *, homes: dict[str, Path], adopt_from: str | None = None) -> Path:
    source = releases.prepare(repo, tag, release_dir)
    return synchronize_source(source, homes=homes, adopt_from=adopt_from)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    parser.add_argument('--repo', type=Path, default=ROOT)
    parser.add_argument('--releases', type=Path, default=Path.home() / '.local/share/agent-config/releases')
    parser.add_argument('--kiro-home', type=Path, default=Path.home() / '.kiro', help='Kiro home for skills and steering files')
    parser.add_argument('--pi-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.pi/agent')), help='Pi home for skills, AGENTS.md and extensions')
    parser.add_argument('--adopt-from', type=Path)
    args = parser.parse_args()
    homes = {'kiro': args.kiro_home, 'pi': args.pi_home}
    try:
        source = synchronize(args.repo.resolve(), args.tag, args.releases.expanduser().resolve(), homes=homes,
                             adopt_from=args.adopt_from)
    except Exception as error:
        print(f'Synchronization failed: {error}', file=sys.stderr)
        return 1
    print(f'Installed Pi and Kiro skills and global instructions from {source}')
    print("Open Pi sessions reload themselves once idle if Pi's files changed; restart Kiro to activate the release.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
