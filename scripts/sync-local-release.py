#!/usr/bin/env python3
"""Synchronize Codex and optional Kiro and Pi skills, global instructions, the canonical compaction policy, the Pi packages a source requires, managed Claude and Codex permissions, the Codex graphify hook and the Pi graphify extension from a local release tag."""
import argparse
import importlib.util
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


releases = load('release_snapshot', 'prepare-release.py')
skills = load('codex_skills', 'sync-codex-skills.py')
instructions = load('global_instructions', 'install-instructions.py')
plugins = load('claude_plugin', 'sync-claude-plugin.py')
compact = load('compact_limit', 'sync-compact-limit.py')
pi_packages = load('pi_packages', 'pi_packages.py')
permissions = load('claude_permissions', 'sync-claude-permissions.py')
codex_hooks = load('codex_hooks', 'sync-codex-hooks.py')
codex_permissions = load('codex_permissions', 'sync-codex-permissions.py')
pi_extension = load('pi_extension', 'sync-pi-extension.py')
kiro_hooks = load('kiro_hooks', 'sync-kiro-hooks.py')
external_skills = load('external_skills', 'sync-external-skills.py')


def external_changes(claude_home, codex_home, kiro_home, pi_home):
    # Third-party skills (graphify) for every synchronized home; a failed generation raises and blocks the sync.
    return external_skills.prepare({'claude': claude_home, 'codex': codex_home, 'kiro': kiro_home, 'pi': pi_home})


def external_paths(home, agent):
    return [path for path, _, _ in external_skills.prepare({agent: home})] if home else []


def plan_sources(sources, claude_home, codex_home, adopt_from=None, remove_sources=(), include_permissions=True,
                 kiro_home=None, pi_home=None):
    destination = codex_home / 'skills'
    desired, link_changes = skills.plan_sources(sources, destination, adopt_from, remove_sources=remove_sources)
    override = codex_home / 'AGENTS.override.md'
    if override.is_file() and override.read_text().strip():
        raise ValueError(f'Active override masks generated AGENTS.md: {override}')
    changes = []
    for agent, home in (('claude', claude_home), ('codex', codex_home), *extra_agents(kiro_home, pi_home)):
        changes.extend(instructions.prepare(home, instructions.render_sources(sources, agent), agent=agent))
    policy = compact.load_policy(sources.values())
    if policy is not None:
        changes.extend(compact.prepare_codex(policy, codex_home))
        if kiro_home:
            changes.extend(compact.prepare_kiro(policy, kiro_home))
    if pi_home:
        changes.extend(compact.prepare_pi(policy, pi_home, pi_packages.load_required(sources.values())))
    # Always prepared, so malformed settings fail before any side effect; applied later when excluded here.
    permission_changes = permissions.prepare(claude_home, list(sources.values()))
    claude_changes = compact.compose_claude(policy, claude_home, permission_changes) if policy else permission_changes
    if include_permissions:
        changes.extend(claude_changes)
    changes.extend(codex_permissions.prepare(codex_home, list(sources.values())))
    changes.extend(codex_hooks.prepare(codex_home, hooks_root(sources)))
    if pi_home:
        changes.extend(pi_extension.prepare(pi_home, hooks_root(sources), list(sources.values())))
    if kiro_home:
        changes.extend(kiro_hooks.prepare(kiro_home, hooks_root(sources)))
    changes.extend(external_changes(claude_home, codex_home, kiro_home, pi_home))
    changes.extend(instructions.prepare_git_ignore())
    if len({path for path, _, _ in changes}) != len(changes):
        raise ValueError('Agent home directories must be distinct')
    return desired, link_changes, changes


def extra_agents(kiro_home, pi_home):
    """Kiro and Pi are synchronized only when a home is given."""
    return tuple((agent, home) for agent, home in (('kiro', kiro_home), ('pi', pi_home)) if home)


def ensure_distinct_skills(codex_home, kiro_home=None, pi_home=None):
    seen = {(codex_home / 'skills').resolve(): 'Codex'}
    for agent, home in extra_agents(kiro_home, pi_home):
        directory = (home / 'skills').resolve()
        if directory in seen:
            raise ValueError(f'{seen[directory]} and {agent.capitalize()} skill directories must be distinct')
        seen[directory] = agent.capitalize()


def plan_extra_skills(sources, kiro_home, pi_home, remove_sources=()):
    """Plan the Kiro and Pi skill links, kept apart from the Codex plan so each state file stays separate."""
    plans = []
    for _, home in extra_agents(kiro_home, pi_home):
        desired, changes = skills.plan_sources(sources, home / 'skills', remove_sources=remove_sources)
        plans.append((home / 'skills', desired, changes))
    return plans


def target_drift(sources, agent, home):
    """Return the skill links and instruction files of one target that differ from composed sources."""
    links = skills.plan_sources(sources, home / 'skills')[1]
    files = instructions.prepare(home, instructions.render_sources(sources, agent), agent=agent)
    return [link for link, _, _ in links] + [path for path, _, _ in files]


def target_drift_source(source, agent, home):
    """Return the skill links and instruction files of one target that differ from a single release."""
    links = skills.plan(source, home / 'skills')[1]
    files = instructions.prepare(home, instructions.render(source, agent), agent=agent)
    return [link for link, _, _ in links] + [path for path, _, _ in files]


def kiro_compaction_paths(roots, kiro_home):
    policy = compact.load_policy(roots)
    return [path for path, _, _ in compact.prepare_kiro(policy, kiro_home)] if policy else []


def kiro_hook_paths(source, kiro_home):
    return [path for path, _, _ in kiro_hooks.prepare(kiro_home, source)]


def kiro_drift(sources, kiro_home):
    return (target_drift(sources, 'kiro', kiro_home) + kiro_compaction_paths(sources.values(), kiro_home)
            + kiro_hook_paths(hooks_root(sources), kiro_home) + external_paths(kiro_home, 'kiro'))


def kiro_drift_source(source, kiro_home):
    return (target_drift_source(source, 'kiro', kiro_home) + kiro_compaction_paths([source], kiro_home)
            + kiro_hook_paths(source, kiro_home) + external_paths(kiro_home, 'kiro'))


def pi_settings_paths(roots, pi_home):
    roots = list(roots)
    policy = compact.load_policy(roots)
    return [path for path, _, _ in compact.prepare_pi(policy, pi_home, pi_packages.load_required(roots))]


def pi_extension_paths(source, pi_home, table_roots=None):
    return [path for path, _, _ in pi_extension.prepare(pi_home, source, table_roots)]


def pi_drift(sources, pi_home):
    return (target_drift(sources, 'pi', pi_home) + pi_settings_paths(sources.values(), pi_home)
            + pi_extension_paths(hooks_root(sources), pi_home, list(sources.values())) + external_paths(pi_home, 'pi'))


def pi_drift_source(source, pi_home):
    return (target_drift_source(source, 'pi', pi_home) + pi_settings_paths([source], pi_home)
            + pi_extension_paths(source, pi_home) + external_paths(pi_home, 'pi'))


def compaction_changes_source(source, claude_home, codex_home):
    """Return the Claude and Codex compaction changes of a single release; empty without a policy."""
    policy = compact.load_policy([source])
    if policy is None:
        return []
    return compact.compose_claude(policy, claude_home) + compact.prepare_codex(policy, codex_home)


def hooks_root(sources):
    """Return the single source that ships the graphify freshness hook."""
    roots = [root for root in sources.values() if (root / codex_hooks.SCRIPT).is_file()]
    if len(roots) != 1:
        raise ValueError(f'Exactly one source must provide {codex_hooks.SCRIPT}, found {len(roots)}')
    return roots[0]


def publish_pi_reload(pi_home, drift):
    """Tell open Pi sessions to reload after a sync that changed Pi's files; a sync without drift signals nothing."""
    if not pi_home or not drift:
        return
    try:
        pi_extension.publish_reload(pi_home)
    except (OSError, ValueError) as error:
        raise RuntimeError(f'Pi configuration installed, but open sessions were not notified; run /reload in them: {error}') from error


def synchronize_source(source, claude_home, codex_home, adopt_from=None, kiro_home=None, pi_home=None):
    ensure_distinct_skills(codex_home, kiro_home, pi_home)
    destination = codex_home / 'skills'
    desired, link_changes = skills.plan(source, destination, adopt_from)
    override = codex_home / 'AGENTS.override.md'
    if override.is_file() and override.read_text().strip():
        raise ValueError(f'Active override masks generated AGENTS.md: {override}')
    changes = []
    for agent, home in (('claude', claude_home), ('codex', codex_home), *extra_agents(kiro_home, pi_home)):
        changes.extend(instructions.prepare(home, instructions.render(source, agent), agent=agent))
    policy = compact.load_policy([source])
    if policy is not None:
        changes.extend(compact.prepare_codex(policy, codex_home))
        if kiro_home:
            changes.extend(compact.prepare_kiro(policy, kiro_home))
        compact.compose_claude(policy, claude_home)  # fail before any side effect; written after the plugin install
    if pi_home:
        changes.extend(compact.prepare_pi(policy, pi_home, pi_packages.load_required([source])))
    changes.extend(codex_permissions.prepare(codex_home, [source]))
    changes.extend(codex_hooks.prepare(codex_home, source))
    if pi_home:
        changes.extend(pi_extension.prepare(pi_home, source, [source]))
    if kiro_home:
        changes.extend(kiro_hooks.prepare(kiro_home, source))
    changes.extend(external_changes(claude_home, codex_home, kiro_home, pi_home))
    changes.extend(instructions.prepare_git_ignore())
    if len({path for path, _, _ in changes}) != len(changes):
        raise ValueError('Agent home directories must be distinct')
    extra = []
    for _, home in extra_agents(kiro_home, pi_home):
        extra_desired, extra_changes = skills.plan(source, home / 'skills')
        extra.append((home / 'skills', extra_desired, extra_changes))
    pi_drift_before = pi_drift_source(source, pi_home) if pi_home else []
    _apply_plan(destination, desired, link_changes, changes,
                lambda: plugins.install(source, claude_home, source.parent.parent / 'marketplaces'),
                (lambda: compact.compose_claude(policy, claude_home)) if policy else None, extra)
    publish_pi_reload(pi_home, pi_drift_before)
    return source


def synchronize_sources(sources, claude_home, codex_home, stages, adopt_from=None, remove_sources=(), kiro_home=None,
                        pi_home=None):
    ensure_distinct_skills(codex_home, kiro_home, pi_home)
    desired, link_changes, changes = plan_sources(sources, claude_home, codex_home, adopt_from, remove_sources,
                                                  include_permissions=False, kiro_home=kiro_home, pi_home=pi_home)
    extra = plan_extra_skills(sources, kiro_home, pi_home, remove_sources)
    prepared = plugins.prepare_sources(sources, stages)
    policy = compact.load_policy(sources.values())

    def late_claude_changes():
        base = permissions.prepare(claude_home, list(sources.values()))
        return compact.compose_claude(policy, claude_home, base) if policy else base

    _apply_plan(codex_home / 'skills', desired, link_changes, changes,
                lambda: plugins.install_sources(prepared, claude_home), late_claude_changes, extra)
    return sources


def _apply_plan(destination, desired, link_changes, changes, install_plugins, apply_permissions=None, extra_skills=()):
    targets = [(destination, desired, link_changes), *extra_skills]
    old_states = [instructions.snapshot(target / skills.STATE) for target, _, _ in targets]

    def undo_skills(count):
        for (target, _, links), old_state in reversed(list(zip(targets, old_states))[:count]):
            for link, old, new in reversed(links):
                if new is None:
                    if link.is_symlink() or link.exists():
                        raise ValueError(f'Cannot safely roll back changed link: {link}')
                elif not link.is_symlink() or os.readlink(link) != new:
                    raise ValueError(f'Cannot safely roll back changed link: {link}')
                skills.replace_link(link, old)
            instructions.write_snapshot(target / skills.STATE, old_state)

    done = 0
    try:
        for target, wanted, links in targets:
            skills.apply(target, wanted, links)
            done += 1
    except Exception as error:
        try:
            undo_skills(done)
        except Exception as rollback_error:
            raise RuntimeError(f'Synchronization failed ({error}); local rollback also failed: {rollback_error}') from error
        raise
    instructions_applied = False
    try:
        instructions.apply(changes)
        instructions_applied = True
        install_plugins()
        if apply_permissions:
            # After the plugin install, which may rewrite settings.json, so the snapshots are current and a
            # failure never needs a rollback over the plugin's edits; instructions.apply undoes its own writes.
            instructions.apply(apply_permissions())
    except Exception as error:
        try:
            if instructions_applied:
                instructions.apply([(path, after, before) for path, before, after in reversed(changes)])
            undo_skills(done)
        except Exception as rollback_error:
            raise RuntimeError(f'Synchronization failed ({error}); local rollback also failed: {rollback_error}') from error
        if instructions_applied:
            raise RuntimeError(f'Claude plugin installation failed; local skills and instructions restored. Claude may need recovery: {error}') from error
        raise


def synchronize(repo, tag, release_dir, claude_home, codex_home, adopt_from=None, kiro_home=None, pi_home=None):
    source = releases.prepare(repo, tag, release_dir)
    return synchronize_source(source, claude_home, codex_home, adopt_from, kiro_home, pi_home)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    parser.add_argument('--repo', type=Path, default=ROOT)
    parser.add_argument('--releases', type=Path, default=Path.home() / '.local/share/agent-config/releases')
    parser.add_argument('--claude-home', type=Path, default=Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home() / '.claude')))
    parser.add_argument('--codex-home', type=Path, default=Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')))
    parser.add_argument('--kiro-home', type=Path, default=Path.home() / '.kiro', help='Kiro home for skills and steering files')
    parser.add_argument('--pi-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.pi/agent')), help='Pi home for skills, AGENTS.md and extensions')
    parser.add_argument('--adopt-from', type=Path)
    args = parser.parse_args()
    try:
        source = synchronize(args.repo.resolve(), args.tag, args.releases.expanduser().resolve(),
                             args.claude_home.expanduser().resolve(), args.codex_home.expanduser().resolve(),
                             args.adopt_from, args.kiro_home.expanduser().resolve() if args.kiro_home else None,
                             args.pi_home.expanduser().resolve() if args.pi_home else None)
    except Exception as error:
        print(f'Synchronization failed: {error}', file=sys.stderr)
        return 1
    print(f'Installed Codex skills and global instructions from {source}')
    print('Restart Codex and reload Claude plugins to activate the release.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
