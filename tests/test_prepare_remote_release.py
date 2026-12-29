import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('remote_release', ROOT / 'scripts/prepare-remote-release.py')
remote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote)


class FakeSync:
    """Stands in for a snapshot's installer with the homes-based API."""

    def __init__(self, drift=(), fail=False, reload_fail=False):
        self.drift, self.fail, self.reload_fail = list(drift), fail, reload_fail
        self.gaps, self.changes = [], []
        self.synced, self.installs, self.reloads, self.homes_seen = 0, 0, [], []
        self.external_skills = SimpleNamespace(cli_gaps=lambda homes: list(self.gaps), install_cli=self.install_cli)

    def install_cli(self):
        self.installs += 1
        self.gaps = []

    def synchronize_sources(self, sources, *, homes, adopt_from=None, remove_sources=()):
        if self.fail:
            raise RuntimeError('install failed')
        self.synced += 1
        self.homes_seen.append(homes)
        self.changes = []
        return sources

    def plan_sources(self, sources, *, homes, adopt_from=None, remove_sources=()):
        return [], list(self.changes)

    def pi_drift(self, sources, pi_home):
        return list(self.drift)

    def publish_pi_reload(self, pi_home, drift):
        if self.reload_fail:
            raise RuntimeError('Pi configuration installed, but open sessions were not notified; run /reload in them: disk full')
        self.reloads.append((pi_home, drift))


class LocalSync(FakeSync):
    """An installer that takes local settings, recording what it receives."""

    def __init__(self):
        super().__init__()
        self.locals = []
        real = remote.load_snapshot_sync(ROOT, 'local_sync_fixture').local_settings
        self.local_settings = SimpleNamespace(read=lambda path: {'version': 1, 'boost': {'mode': 'max'}}, validate=real.validate,
                                              write=real.write, write_text=real.write_text)

    def synchronize_sources(self, sources, *, homes, adopt_from=None, remove_sources=(), local=None):
        self.locals.append(local)
        return super().synchronize_sources(sources, homes=homes, adopt_from=adopt_from)

    def plan_sources(self, sources, *, homes, adopt_from=None, remove_sources=(), local=None):
        self.locals.append(local)
        return super().plan_sources(sources, homes=homes)

    def pi_drift(self, sources, pi_home, *, local=None):
        self.locals.append(local)
        return super().pi_drift(sources, pi_home)


class RemoteReleaseTests(unittest.TestCase):
    def test_repository_reuse_and_redirect_are_rejected(self):
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps({'id': 'R_replaced', 'nameWithOwner': 'org/public'}))
        with patch.object(remote.subprocess, 'run', return_value=response):
            with self.assertRaisesRegex(ValueError, 'identity changed'):
                remote.verify_repository('org/public', 'R_original')
        response.stdout = json.dumps({'id': 'R_original', 'nameWithOwner': 'org/renamed'})
        with patch.object(remote.subprocess, 'run', return_value=response):
            with self.assertRaisesRegex(ValueError, 'identity changed'):
                remote.verify_repository('org/public', 'R_original')

    def test_requires_a_profile_and_no_longer_installs_a_single_release(self):
        self.assertFalse(hasattr(remote, 'synchronize_remote'))
        self.assertFalse(hasattr(remote, 'check_remote'))
        self.assertFalse(hasattr(remote, 'activate'))
        with patch.object(sys, 'argv', ['prepare-remote-release.py', '--check']):
            with patch('sys.stderr'), self.assertRaises(SystemExit):
                remote.main()
        with patch.object(sys, 'argv', ['prepare-remote-release.py', '--profile', '/x.json', '--version', 'v1.0.0']):
            with patch('sys.stderr'), self.assertRaises(SystemExit):
                remote.main()

    def test_profile_uses_dependency_pinned_by_private_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / 'private-snapshot'
            private.mkdir()
            (private / 'agent-config-dependency.json').write_text(json.dumps({'repo': 'org/public', 'tag': 'v1.2.3'}))
            profile = {'version': 1, 'public': {'repo': 'org/public', 'id': 'R_public'}, 'private': {'repo': 'org/private', 'id': 'R_private'}}
            with patch.object(remote, 'verify_repository'), patch.object(remote, 'prepare_remote', side_effect=[private, root / 'public-snapshot']) as prepare:
                result = remote.prepare_profile(profile, root / 'releases')
            self.assertEqual(result['private'], private)
            self.assertEqual(prepare.call_args_list[0].args, ('org/private', None, root / 'releases/private'))
            self.assertEqual(prepare.call_args_list[1].args, ('org/public', 'v1.2.3', root / 'releases/public'))

    def test_profile_rejects_wrong_public_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'agent-config-dependency.json').write_text(json.dumps({'repo': 'other/repo', 'tag': 'v1.2.3'}))
            profile = {'version': 1, 'public': {'repo': 'org/public', 'id': 'R_public'}, 'private': {'repo': 'org/private', 'id': 'R_private'}}
            with patch.object(remote, 'verify_repository'), patch.object(remote, 'prepare_remote', return_value=root) as prepare:
                with self.assertRaisesRegex(ValueError, 'dependency'):
                    remote.prepare_profile(profile, root / 'releases')
            self.assertEqual(prepare.call_count, 1)

    def test_profile_sync_signals_pi_only_after_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            releases = root / 'releases'
            sources = {name: releases / 'sources' / name / commit for name, commit in [('public', 'a' * 40), ('private', 'b' * 40)]}
            for source in sources.values():
                (source / 'scripts').mkdir(parents=True)
                (source / 'scripts/sync-local-release.py').write_text('')
            homes = {'kiro': root / 'kiro', 'pi': root / 'pi'}
            sync = FakeSync(drift=['changed'], fail=True)
            with patch.object(remote, 'prepare_profile', return_value=sources), patch.object(remote, 'load_snapshot_sync', return_value=sync):
                with self.assertRaisesRegex(RuntimeError, 'install failed'):
                    remote.synchronize_profile({}, releases, homes)
                self.assertEqual(sync.reloads, [])
                sync.fail = False
                remote.synchronize_profile({}, releases, homes)
                self.assertEqual(sync.reloads, [(root / 'pi', [remote.pending_reload(root)])])
                self.assertEqual(sync.homes_seen, [homes])

    def test_local_settings_reach_the_installer_on_sync_and_check(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        (root / 'local-settings.json').write_text('{}')
        sync = LocalSync()
        self.synchronize(root, sources, sync)
        with patch.object(remote, 'prepare_profile', return_value=sources), \
                patch.object(remote, 'load_snapshot_sync', return_value=sync):
            remote.check_profile({}, root / 'releases', {'kiro': root / 'kiro', 'pi': root / 'pi'})
        self.assertEqual(sync.locals, [{'version': 1, 'boost': {'mode': 'max'}}] * len(sync.locals))
        self.assertGreaterEqual(len(sync.locals), 3)

    def test_a_snapshot_without_local_settings_support_is_refused(self):
        root, pair = self.runtime_fixture()
        (root / 'local-settings.json').write_text('{}')
        sync = FakeSync()
        with self.assertRaisesRegex(ValueError, 'predates local settings'):
            self.synchronize(root, pair('a', 'b'), sync)
        self.assertEqual(sync.synced, 0)

    def test_a_failed_local_change_restores_the_file_and_signals_nothing(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        homes = {'kiro': root / 'kiro', 'pi': root / 'pi'}
        sync = LocalSync()
        self.synchronize(root, sources, sync)
        sync.fail, sync.reloads = True, []
        with patch.object(remote, 'load_snapshot_sync', return_value=sync):
            with self.assertRaisesRegex(RuntimeError, 'install failed'):
                remote.apply_local_settings(root / 'releases', homes, lambda data: {**data, 'boost': {'mode': 'max'}})
        self.assertFalse((root / 'local-settings.json').exists())
        self.assertEqual(sync.reloads, [])
        with patch.object(remote, 'load_snapshot_sync', return_value=sync), remote.synchronization_lock(root / 'releases'):
            with self.assertRaisesRegex(ValueError, 'Another synchronization is running'):
                remote.apply_local_settings(root / 'releases', homes, lambda data: data)

    def test_profile_activation_and_check_use_same_snapshot_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            releases = root / 'releases'
            sources = {name: releases / 'sources' / name / commit for name, commit in [('public', 'a' * 40), ('private', 'b' * 40)]}
            for name, source in sources.items():
                (source / 'scripts').mkdir(parents=True)
                (source / 'content').write_text(name)
                (source / 'scripts/sync-local-release.py').write_text('')
            homes = {'kiro': root / 'kiro', 'pi': root / 'pi'}
            sync = FakeSync()
            with patch.object(remote, 'prepare_profile', return_value=sources), patch.object(remote, 'load_snapshot_sync', return_value=sync):
                self.assertEqual(remote.synchronize_profile({}, releases, homes), sources)
                self.assertEqual((root / 'current-profile').resolve(), sources['public'])
                self.assertEqual(sync.synced, 1)
                # An active, unchanged pair is checked, not reinstalled.
                self.assertEqual(remote.synchronize_profile({}, releases, homes), sources)
                self.assertEqual(sync.synced, 1)
                self.assertEqual(remote.check_profile({}, releases, homes), sources)
                sync.changes = [(root / 'kiro/steering/agent-config-default-rule.md', None, 'x')]
                with self.assertRaisesRegex(ValueError, 'differ from active sources'):
                    remote.check_profile({}, releases, homes)
                self.assertEqual(remote.synchronize_profile({}, releases, homes), sources)
                self.assertEqual(sync.synced, 2)
                # A missing graphify CLI fails the check, but a scheduled run keeps its fast path; only --install-missing-cli installs it.
                sync.gaps = ['graphify CLI is missing']
                with self.assertRaisesRegex(ValueError, 'graphify CLI is missing'):
                    remote.check_profile({}, releases, homes)
                self.assertEqual(remote.synchronize_profile({}, releases, homes), sources)
                self.assertEqual((sync.synced, sync.installs), (2, 0))
                self.assertEqual(remote.synchronize_profile({}, releases, homes, install_cli=True), sources)
                self.assertEqual((sync.synced, sync.installs), (3, 1))

    def runtime_fixture(self):
        directory = tempfile.TemporaryDirectory(prefix='runtime pair ')
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()

        def pair(public, private):
            sources = {name: root / 'releases/sources' / name / (digit * 40)
                       for name, digit in [('public', public), ('private', private)]}
            for name, source in sources.items():
                (source / 'scripts').mkdir(parents=True, exist_ok=True)
                (source / 'scripts/sync-local-release.py').write_text('')
                (source / 'content').write_text(f'{name} {source.name}')
            return sources

        return root, pair

    def synchronize(self, root, sources, sync=None):
        with patch.object(remote, 'prepare_profile', return_value=sources), \
                patch.object(remote, 'load_snapshot_sync', return_value=sync or FakeSync()):
            return remote.synchronize_profile({}, root / 'releases', {'kiro': root / 'kiro', 'pi': root / 'pi'})

    def runtime_content(self, root):
        return [(path / 'content').read_text() for path in remote.runtime_roots(root).values()]

    def cleanup_fixture(self):
        root, pair = self.runtime_fixture()

        def released(public, private):
            sources = pair(public, private)
            for source in sources.values():
                (source / '.agent-config-release.json').write_text(json.dumps({'tag': 'v1.0.0', 'commit': source.name}))
            return sources

        sync = FakeSync()
        sync.SUPPORTS_RUNTIME_ROOTS = True
        sync.synchronize_sources = lambda sources, *, homes, **kwargs: sources
        sync.plan_sources = lambda sources, **kwargs: ([], list(sync.changes))
        sync.pi_drift = lambda sources, pi_home, **kwargs: []
        patcher = patch.object(remote.profile_cleanup.Path, 'home', return_value=root)
        patcher.start()
        self.addCleanup(patcher.stop)

        def synchronize(sources, confirm=False):
            with patch.object(remote, 'prepare_profile', return_value=sources), \
                    patch.object(remote, 'load_snapshot_sync', return_value=sync), \
                    contextlib.redirect_stderr(io.StringIO()):
                return remote.synchronize_profile({}, root / 'releases', {'kiro': root / 'kiro', 'pi': root / 'pi'},
                                                  confirm_prune_migration=confirm)

        def snapshots():
            return sorted(path.name[0] for path in (root / 'releases/sources').glob('*/*'))

        return root, released, sync, synchronize, snapshots

    def test_prune_follows_a_confirmed_activation_and_the_fast_path(self):
        root, released, _, synchronize, snapshots = self.cleanup_fixture()
        first = released('a', 'e')
        synchronize(first)
        second = released('b', 'e')
        synchronize(second)
        self.assertEqual(snapshots(), ['a', 'b', 'e'])
        synchronize(second, confirm=True)
        self.assertEqual(snapshots(), ['b', 'e'])
        third = released('c', 'f')
        synchronize(third)
        self.assertEqual(snapshots(), ['c', 'f'])
        released('d', 'f')
        synchronize(third)
        self.assertEqual(snapshots(), ['c', 'f'], 'an unchanged profile is pruned on the fast path')

    def test_prune_refusal_is_reported_and_keeps_the_installation(self):
        root, released, sync, synchronize, snapshots = self.cleanup_fixture()
        synchronize(released('a', 'e'))
        stray = root / 'releases/sources/public/notes'
        stray.mkdir()
        with self.assertRaisesRegex(RuntimeError, 'superseded copies were not pruned'):
            synchronize(released('a', 'e'), confirm=True)
        stray.rmdir()
        sync.SUPPORTS_RUNTIME_ROOTS = False
        synchronize(released('a', 'e'))
        self.assertFalse(remote.profile_cleanup.read_state(root)['confirmed'])

    def test_prune_confirmation_is_only_accepted_from_a_manual_sync(self):
        for arguments in (['--check'], ['--sync-local', '--alert', 'macos']):
            argv = ['prepare', '--profile', 'profile.json', *arguments, '--confirm-prune-migration']
            with patch.object(sys, 'argv', argv), patch.object(sys, 'platform', 'darwin'), \
                    contextlib.redirect_stderr(io.StringIO()) as output, self.assertRaises(SystemExit):
                remote.main()
            self.assertIn('--confirm-prune-migration requires --sync-local', output.getvalue())

    def test_runtime_links_switch_both_sources_and_keep_earlier_pairs(self):
        root, pair = self.runtime_fixture()
        first, second = pair('a', 'b'), pair('c', 'd')
        self.synchronize(root, first)
        self.assertEqual(self.runtime_content(root), [f'public {"a" * 40}', f'private {"b" * 40}'])
        self.synchronize(root, second)
        self.assertEqual(self.runtime_content(root), [f'public {"c" * 40}', f'private {"d" * 40}'])
        self.assertTrue(remote.pair_matches(remote.runtime_pair(root, first), first))
        self.assertFalse(Path(os.readlink(root / 'runtime')).is_absolute())

    def test_check_reports_a_missing_runtime_link_and_the_next_sync_repairs_it(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        self.synchronize(root, sources)
        (root / 'runtime').unlink()
        with patch.object(remote, 'prepare_profile', return_value=sources), \
                patch.object(remote, 'load_snapshot_sync', return_value=FakeSync()):
            with self.assertRaisesRegex(ValueError, 'Runtime links'):
                remote.check_profile({}, root / 'releases', {})
        self.assertFalse((root / 'runtime').exists(), 'a check must not repair')
        self.synchronize(root, sources)
        self.assertEqual(len(self.runtime_content(root)), 2)

    def test_an_interrupted_publication_is_repaired_by_the_next_sync(self):
        root, pair = self.runtime_fixture()
        first, second = pair('a', 'b'), pair('c', 'd')
        self.synchronize(root, first)
        replace = os.replace

        def fail_on_runtime(source, target):
            if Path(target) == root / 'runtime':
                raise OSError('interrupted')
            replace(source, target)

        with patch.object(remote.os, 'replace', side_effect=fail_on_runtime):
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                self.synchronize(root, second)
        self.assertEqual(self.runtime_content(root)[0], f'public {"a" * 40}')
        self.synchronize(root, second)
        self.assertEqual(self.runtime_content(root)[0], f'public {"c" * 40}')

    def test_a_failed_runtime_publication_keeps_the_pi_reload_notice_pending(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        sync = FakeSync(drift=['extension'])
        with patch.object(remote, 'publish_runtime', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(RuntimeError, 'runtime links could not be published'):
                self.synchronize(root, sources, sync)
        self.assertEqual(sync.reloads, [])
        sync.drift = []
        self.synchronize(root, sources, sync)
        self.assertEqual(sync.reloads, [(root / 'pi', [remote.pending_reload(root)])])

    def test_a_failed_profile_recording_keeps_the_pi_reload_notice_pending(self):
        replace, mkstemp = os.replace, tempfile.mkstemp

        def fail_replacing(name):
            def fake(source, target):
                if Path(target).name == name:
                    raise OSError('disk full')
                replace(source, target)
            return patch.object(remote.os, 'replace', side_effect=fake)

        def fail_temporary_state():
            def fake(*args, **kwargs):
                if kwargs.get('prefix') == '.active-sources-':
                    raise OSError('disk full')
                return mkstemp(*args, **kwargs)
            return patch.object(remote.tempfile, 'mkstemp', side_effect=fake)

        for name, fail in [('temporary state', fail_temporary_state),
                           ('active-sources.json', lambda: fail_replacing('active-sources.json')),
                           ('current-profile', lambda: fail_replacing('current-profile'))]:
            with self.subTest(failure=name):
                root, pair = self.runtime_fixture()
                sources = pair('a', 'b')
                sync = FakeSync(drift=['extension'])
                with fail():
                    with self.assertRaisesRegex(RuntimeError, 'active profile could not be recorded: disk full'):
                        self.synchronize(root, sources, sync)
                self.assertEqual(sync.reloads, [])
                sync.drift = []
                self.synchronize(root, sources, sync)
                self.assertEqual((root / 'current-profile').resolve(), sources['public'])
                self.assertEqual(sync.reloads, [(root / 'pi', [remote.pending_reload(root)])])

    def test_an_interrupted_pi_reload_notice_is_sent_once_by_the_next_run(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        homes = {'kiro': root / 'kiro', 'pi': root / 'pi'}
        sync = FakeSync(drift=['extension'], reload_fail=True)
        with self.assertRaisesRegex(RuntimeError, 'run /reload'):
            self.synchronize(root, sources, sync)
        sync.drift, sync.reload_fail = [], False
        with patch.object(remote, 'prepare_profile', return_value=sources), \
                patch.object(remote, 'load_snapshot_sync', return_value=sync):
            with self.assertRaisesRegex(ValueError, 'reload notice is still pending'):
                remote.check_profile({}, root / 'releases', homes)
        self.assertEqual(sync.reloads, [])
        self.assertTrue(remote.pending_reload(root).is_file())
        self.synchronize(root, sources, sync)
        self.assertEqual(sync.reloads, [(root / 'pi', [remote.pending_reload(root)])])
        self.assertFalse(remote.pending_reload(root).exists())
        self.synchronize(root, sources, sync)
        self.assertEqual(len(sync.reloads), 1)
        self.assertEqual(sync.synced, 2)

    def test_the_next_sync_sends_a_notice_interrupted_during_a_local_change(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        homes = {'kiro': root / 'kiro', 'pi': root / 'pi'}
        sync = LocalSync()
        self.synchronize(root, sources, sync)
        sync.drift, sync.reload_fail = ['extension'], True
        with patch.object(remote, 'load_snapshot_sync', return_value=sync):
            with self.assertRaisesRegex(RuntimeError, 'run /reload'):
                remote.apply_local_settings(root / 'releases', homes, lambda data: data)
        sync.drift, sync.reload_fail = [], False
        self.synchronize(root, sources, sync)
        self.assertEqual(sync.reloads, [(root / 'pi', [remote.pending_reload(root)])])
        self.assertFalse(remote.pending_reload(root).exists())

    def test_an_unmanaged_pending_reload_path_is_refused_before_installing(self):
        for create in (lambda path: path.mkdir(), lambda path: path.symlink_to(path.parent / 'elsewhere')):
            root, pair = self.runtime_fixture()
            create(remote.pending_reload(root))
            sync = FakeSync(drift=['extension'])
            with self.assertRaisesRegex(ValueError, 'unmanaged pending reload'):
                self.synchronize(root, pair('a', 'b'), sync)
            self.assertEqual(sync.synced, 0)

    def test_unmanaged_runtime_paths_are_refused_before_installing(self):
        for create in (lambda root: (root / 'runtime').mkdir(),
                       lambda root: (root / 'runtime').symlink_to(root),
                       lambda root: (root / 'runtime-pairs').symlink_to(root)):
            root, pair = self.runtime_fixture()
            create(root)
            with patch.object(remote, 'prepare_profile', side_effect=AssertionError('installed')):
                with self.assertRaisesRegex(ValueError, 'unmanaged runtime'):
                    remote.synchronize_profile({}, root / 'releases', {})

    def test_a_modified_runtime_pair_is_refused(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        self.synchronize(root, sources)
        (remote.runtime_pair(root, sources) / 'extra').write_text('')
        with self.assertRaisesRegex(RuntimeError, 'modified runtime pair'):
            self.synchronize(root, sources)

    def test_local_settings_suggest_a_sync_only_for_runtime_states_it_repairs(self):
        root, pair = self.runtime_fixture()
        sources = pair('a', 'b')
        sync = LocalSync()
        self.synchronize(root, sources, sync)
        sync.SUPPORTS_RUNTIME_ROOTS = True

        def refusal():
            with patch.object(remote, 'load_snapshot_sync', return_value=sync), self.assertRaises(ValueError) as caught:
                remote.apply_local_settings(root / 'releases', {'pi': root / 'pi'}, lambda data: data)
            return str(caught.exception)

        (remote.runtime_pair(root, sources) / 'extra').write_text('')
        self.assertIn('modified runtime pair', refusal())
        self.assertNotIn('synchronize the profile first', refusal())
        (remote.runtime_pair(root, sources) / 'extra').unlink()
        (root / 'runtime').unlink()
        self.assertIn('synchronize the profile first', refusal())
        self.assertFalse((root / 'local-settings.json').exists())

    def test_installer_is_loaded_from_the_snapshot_not_the_checkout(self):
        with tempfile.TemporaryDirectory(prefix='snapshot-test-') as directory:
            snapshot = Path(directory)
            (snapshot / 'scripts').mkdir()
            (snapshot / 'scripts/sync-local-release.py').write_text('ORIGIN = "snapshot"\n')
            self.assertEqual(remote.load_snapshot_sync(snapshot, 'snapshot_sync').ORIGIN, 'snapshot')
            (snapshot / 'scripts/sync-local-release.py').unlink()
            with self.assertRaises(ValueError):
                remote.load_snapshot_sync(snapshot, 'snapshot_sync')

    def test_updater_does_not_write_bytecode_to_snapshot(self):
        with tempfile.TemporaryDirectory(prefix='snapshot-test-') as directory:
            scripts = Path(directory) / 'scripts'
            shutil.copytree(ROOT / 'scripts', scripts, ignore=shutil.ignore_patterns('__pycache__'))
            # -E ignores PYTHONDONTWRITEBYTECODE so the scripts must disable bytecode writes themselves.
            for name in ('prepare-remote-release.py', 'sync-local-release.py', 'sync-compact-limit.py',
                         'install-instructions.py'):
                subprocess.run([sys.executable, '-E', str(scripts / name), '--help'], check=True, capture_output=True)
            self.assertEqual(list(scripts.rglob('*.pyc')), [])
            self.assertFalse((scripts / '__pycache__').exists())

    def test_only_accepts_published_stable_release(self):
        def response(tag='v1.0.0', draft=False, prerelease=False):
            return subprocess.CompletedProcess([], 0, stdout=json.dumps({
                'tagName': tag, 'isDraft': draft, 'isPrerelease': prerelease,
            }))
        with patch.object(remote.subprocess, 'run', return_value=response()):
            self.assertEqual(remote.published_tag('org/repo', 'v1.0.0'), 'v1.0.0')
        for result in (response(draft=True), response(prerelease=True), response(tag='v1.0.0-rc.1')):
            with patch.object(remote.subprocess, 'run', return_value=result):
                with self.assertRaises(ValueError):
                    remote.published_tag('org/repo')
        with patch.object(remote.subprocess, 'run', return_value=response()):
            with self.assertRaises(ValueError):
                remote.published_tag('org/repo', 'v2.0.0')

    def test_fetches_exact_tag_from_isolated_repository(self):
        with tempfile.TemporaryDirectory(prefix='remote test ') as directory:
            root = Path(directory).resolve()
            source = root / 'source'
            source.mkdir()
            def git(*args):
                return subprocess.run(['git', '-C', str(source), *args], check=True, capture_output=True)
            git('init', '-q')
            git('config', 'user.name', 'Test')
            git('config', 'user.email', 'test@example.invalid')
            (source / 'version.json').write_text('{"version":"1.0.0"}')
            (source / 'code').write_text('published')
            git('add', '.')
            git('commit', '-qm', 'release')
            git('tag', 'v1.0.0')
            (source / 'code').write_text('uncommitted')
            cache = root / 'isolated.git'
            remote.fetch_tag(str(source), 'v1.0.0', cache)
            snapshot = remote.release.prepare(cache, 'v1.0.0', root / 'releases')
            self.assertEqual((snapshot / 'code').read_text(), 'published')
            self.assertEqual((source / 'code').read_text(), 'uncommitted')

    def test_concurrent_synchronization_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='sync-lock-') as directory:
            releases = Path(directory) / 'releases'
            with remote.synchronization_lock(releases):
                with self.assertRaisesRegex(ValueError, 'Another synchronization'):
                    with remote.synchronization_lock(releases):
                        pass
            with remote.synchronization_lock(releases):
                pass

    def test_alert_is_sent_once_per_distinct_problem_and_restored_once(self):
        with tempfile.TemporaryDirectory(prefix='alert-') as directory:
            releases = Path(directory) / 'releases'
            sent = []
            with patch.object(remote, 'notify', side_effect=lambda message: sent.append(message) or True):
                remote.update_alert(releases, 'failed: boom')
                remote.update_alert(releases, 'failed: boom')
                remote.update_alert(releases, 'failed: other')
                remote.update_alert(releases, None)
                remote.update_alert(releases, None)
            self.assertEqual(sent, ['failed: boom', 'failed: other', 'Skill synchronization restored'])
            self.assertFalse((Path(directory) / 'auto-sync-alert.json').exists())

    def test_undelivered_alert_is_reported_and_not_recorded(self):
        with tempfile.TemporaryDirectory(prefix='alert-') as directory:
            releases = Path(directory) / 'releases'
            stderr = io.StringIO()
            failed = subprocess.CompletedProcess([], 1, '', 'not allowed')
            with patch.object(remote.subprocess, 'run', return_value=failed), contextlib.redirect_stderr(stderr):
                remote.record_outcome(releases, 'failed: boom')
            self.assertIn('alert not delivered: not allowed', stderr.getvalue())
            self.assertFalse((Path(directory) / 'auto-sync-alert.json').exists())

    def test_notification_text_is_one_line_argument_never_script_source(self):
        ok = subprocess.CompletedProcess([], 0, '', '')
        with patch.object(remote.subprocess, 'run', return_value=ok) as run:
            self.assertTrue(remote.notify('line one\n"quoted" $x ' + 'a' * 300))
        arguments = run.call_args.args[0]
        self.assertEqual(arguments[-1], 'agent-config')
        self.assertEqual(arguments[-2], ('line one "quoted" $x ' + 'a' * 300)[:200])
        self.assertNotIn('quoted', ' '.join(arguments[:-2]))

    def test_rejects_invalid_input_before_running_commands(self):
        with patch.object(remote.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                remote.published_tag('org/repo', '--bad')
            with self.assertRaises(ValueError):
                remote.published_tag('--bad/repo')
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
