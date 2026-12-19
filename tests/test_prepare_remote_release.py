import contextlib
import importlib.util
import io
import json
import shutil
import sys
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cli_traps import retired_client_traps

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('remote_release', ROOT / 'scripts/prepare-remote-release.py')
remote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote)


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

    def test_kiro_home_reaches_only_snapshots_that_support_it(self):
        home = Path('/kiro')
        self.assertEqual(remote.target_arguments(lambda a, kiro_home=None: None, kiro_home=home), {'kiro_home': home})
        self.assertEqual(remote.target_arguments(lambda a: None, kiro_home=home), {})
        self.assertEqual(remote.target_arguments(lambda a, kiro_home=None: None, kiro_home=None), {})

    def test_pi_home_reaches_only_snapshots_that_support_it(self):
        home = Path('/pi')
        self.assertEqual(remote.target_arguments(lambda a, pi_home=None: None, kiro_home=Path('/k'), pi_home=home), {'pi_home': home})
        self.assertEqual(remote.target_arguments(lambda a, kiro_home=None, pi_home=None: None, kiro_home=Path('/k'), pi_home=home),
                         {'kiro_home': Path('/k'), 'pi_home': home})

    def test_pi_drift_fails_the_check_only_when_the_snapshot_can_report_it(self):
        class Fake: pass
        fake = Fake()
        remote.target_drift(fake, 'source', None, Path('/pi'))
        fake.pi_drift = lambda *args: []
        remote.target_drift(fake, 'source', None, Path('/pi'))
        fake.pi_drift = lambda *args: [Path('/pi/AGENTS.md')]
        remote.target_drift(fake, 'source', None, None)
        with self.assertRaisesRegex(ValueError, 'Pi skills or instructions differ from active sources'):
            remote.target_drift(fake, 'source', None, Path('/pi'))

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
            sources = {}
            for name, commit in [('public', 'a' * 40), ('private', 'b' * 40)]:
                source = releases / 'sources' / name / commit
                source.mkdir(parents=True)
                (source / 'scripts').mkdir()
                (source / 'scripts/sync-local-release.py').write_text('')
                sources[name] = source
            signals = []
            fake = SimpleNamespace(
                synchronize_sources=lambda *args: None,
                pi_drift=lambda sources, pi_home: ['changed'],
                publish_pi_reload=lambda pi_home, drift: signals.append((pi_home, drift)),
                plan_sources=lambda *args: ({}, [], []),
                plugins=SimpleNamespace(prepare_sources=lambda *args: {}, verify_sources=lambda *args: None),
            )
            fake_spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
            with patch.object(remote, 'prepare_profile', return_value=sources), patch.object(
                    remote.importlib.util, 'spec_from_file_location', return_value=fake_spec), patch.object(
                    remote.importlib.util, 'module_from_spec', return_value=fake):
                with patch.object(fake, 'synchronize_sources', side_effect=RuntimeError('install failed')):
                    with self.assertRaisesRegex(RuntimeError, 'install failed'):
                        remote.synchronize_profile({}, releases, root / 'claude', root / 'codex', pi_home=root / 'pi')
                self.assertEqual(signals, [])
                remote.synchronize_profile({}, releases, root / 'claude', root / 'codex', pi_home=root / 'pi')
                self.assertEqual(signals, [(root / 'pi', ['changed'])])

    def test_profile_activation_and_check_use_same_snapshot_pair(self):
        retired_calls = self.enterContext(retired_client_traps())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            releases = root / 'releases'
            sources = {}
            for name, commit in [('public', 'a' * 40), ('private', 'b' * 40)]:
                source = releases / 'sources' / name / commit
                source.mkdir(parents=True)
                (source / 'content').write_text(name)
                (source / 'scripts').mkdir()
                (source / 'scripts/sync-local-release.py').write_text('')
                sources[name] = source
            fake = SimpleNamespace(
                synchronize_sources=lambda *args: None,
                plan_sources=lambda *args: ({}, [], []),
                plugins=SimpleNamespace(prepare_sources=lambda *args: {}, verify_sources=lambda *args: None),
            )
            fake_spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
            with patch.object(remote, 'prepare_profile', return_value=sources), patch.object(
                    remote.importlib.util, 'spec_from_file_location', return_value=fake_spec), patch.object(
                    remote.importlib.util, 'module_from_spec', return_value=fake):
                result = remote.synchronize_profile({}, releases, root / 'claude', root / 'codex')
                self.assertEqual(result, sources)
                self.assertEqual((root / 'current-profile').resolve(), sources['public'])
                self.assertEqual(remote.check_profile({}, releases, root / 'claude', root / 'codex'), sources)
                with patch.object(fake, 'synchronize_sources', side_effect=AssertionError('unnecessary reinstall')):
                    self.assertEqual(remote.synchronize_profile({}, releases, root / 'claude', root / 'codex'), sources)
                # Kiro is checked only when requested and supported by the snapshot.
                self.assertEqual(remote.check_profile({}, releases, root / 'claude', root / 'codex', root / 'kiro'), sources)
                fake.kiro_drift = lambda *args: [root / 'kiro/skills/review']
                with self.assertRaisesRegex(ValueError, 'Kiro skills or instructions differ'):
                    remote.check_profile({}, releases, root / 'claude', root / 'codex', root / 'kiro')
                self.assertEqual(remote.check_profile({}, releases, root / 'claude', root / 'codex'), sources)
                calls = []
                fake.synchronize_sources = lambda *args, kiro_home=None: calls.append(kiro_home)
                remote.synchronize_profile({}, releases, root / 'claude', root / 'codex', kiro_home=root / 'kiro')
                self.assertEqual(calls, [root / 'kiro'])
                # A missing CLI fails the check, but a scheduled run keeps its fast path; only --install-missing-cli reinstalls.
                installs = []
                fake.external_skills = SimpleNamespace(cli_gaps=lambda homes: ['graphify CLI is missing'],
                                                       install_cli=lambda: installs.append(1))
                with self.assertRaisesRegex(ValueError, 'graphify CLI is missing'):
                    remote.check_profile({}, releases, root / 'claude', root / 'codex')
                with patch.object(fake, 'synchronize_sources', side_effect=AssertionError('unnecessary reinstall')):
                    self.assertEqual(remote.synchronize_profile({}, releases, root / 'claude', root / 'codex'), sources)
                self.assertEqual(installs, [])
                remote.synchronize_profile({}, releases, root / 'claude', root / 'codex', install_cli=True)
                self.assertEqual(installs, [1])
        self.assertEqual(retired_calls(), [])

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
                         'install-instructions.py', 'render-project-rules.py', 'check-project-agents.py'):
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
            (source / '.claude-plugin').mkdir()
            (source / '.claude-plugin/plugin.json').write_text('{"version":"1.0.0"}')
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
