import importlib.util
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('auto_sync', ROOT / 'scripts/manage-auto-sync.py')
auto = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auto)


class AutoSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='auto sync ')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.active = self.root / 'current-profile'
        (self.active / 'scripts').mkdir(parents=True)
        (self.active / 'scripts/prepare-remote-release.py').write_text('# updater\n')
        self.profile = self.root / 'profile.json'
        self.profile.write_text('{}')
        self.state = self.root / 'state'
        self.agents = self.root / 'agents'

    def test_plist_points_to_active_profile_and_is_valid(self):
        config = auto.build_plist(self.active, self.state, 3600, '/bin:/usr/bin', self.profile)
        self.assertEqual(plistlib.loads(plistlib.dumps(config)), config)
        self.assertEqual(config['ProgramArguments'][1], str(self.active / 'scripts/prepare-remote-release.py'))
        self.assertIn('--sync-local', config['ProgramArguments'])
        self.assertEqual(config['ProgramArguments'][-4:], [
            '--releases', str(self.state / 'releases'), '--profile', str(self.profile),
        ])
        self.assertEqual(config['StartInterval'], 3600)

    def test_rejects_too_short_interval_and_missing_updater(self):
        with self.assertRaises(ValueError):
            auto.build_plist(self.active, self.state, 5, '/bin', self.profile)
        with self.assertRaises(ValueError):
            auto.build_plist(self.root / 'missing', self.state, 3600, '/bin', self.profile)

    def test_profile_is_required_and_must_exist(self):
        with self.assertRaisesRegex(ValueError, 'profile is required'):
            auto.build_plist(self.active, self.state, 3600, '/bin', None)
        with self.assertRaisesRegex(ValueError, 'Profile not found'):
            auto.build_plist(self.active, self.state, 3600, '/bin', self.root / 'missing.json')
        (self.active / 'scripts/prepare-remote-release.py').unlink()
        with self.assertRaisesRegex(ValueError, 'profile is required'):
            auto.build_plist(self.active, self.state, 3600, '/bin', None)

    def test_kiro_is_opt_in_and_requires_a_supporting_release(self):
        config = auto.build_plist(self.active, self.state, 3600, '/bin', self.profile)
        self.assertNotIn('--kiro-home', config['ProgramArguments'])
        with self.assertRaisesRegex(ValueError, 'predates Kiro'):
            auto.build_plist(self.active, self.state, 3600, '/bin', self.profile, kiro_home=self.root / 'kiro')
        (self.active / 'scripts/prepare-remote-release.py').write_text("parser.add_argument('--kiro-home')\n")
        config = auto.build_plist(self.active, self.state, 3600, '/bin', self.profile, kiro_home=self.root / 'kiro')
        self.assertEqual(config['ProgramArguments'][-2:], ['--kiro-home', str(self.root / 'kiro')])

    def test_pi_is_opt_in_and_requires_a_supporting_release(self):
        (self.active / 'scripts/prepare-remote-release.py').write_text("parser.add_argument('--kiro-home')\n")
        with self.assertRaisesRegex(ValueError, 'predates Pi'):
            auto.build_plist(self.active, self.state, 3600, '/bin', self.profile, pi_home=self.root / 'pi')
        (self.active / 'scripts/prepare-remote-release.py').write_text("'--kiro-home' '--pi-home'\n")
        config = auto.build_plist(self.active, self.state, 3600, '/bin', self.profile,
                                  kiro_home=self.root / 'kiro', pi_home=self.root / 'pi')
        self.assertEqual(config['ProgramArguments'][-4:], ['--kiro-home', str(self.root / 'kiro'), '--pi-home', str(self.root / 'pi')])

    def test_install_refuses_unmanaged_file(self):
        self.agents.mkdir()
        target = self.agents / (auto.LABEL + '.plist')
        target.write_text('personal')
        with patch.object(auto.sys, 'platform', 'darwin'):
            with self.assertRaisesRegex(ValueError, 'unmanaged'):
                auto.install(self.active, self.state, self.agents, 3600, '/bin', self.profile)
        self.assertEqual(target.read_text(), 'personal')

    def test_failed_bootstrap_restores_old_configuration(self):
        with patch.object(auto.sys, 'platform', 'darwin'), patch.object(auto.subprocess, 'run') as run:
            run.return_value.returncode = 0
            target = auto.install(self.active, self.state, self.agents, 3600, '/bin', self.profile)
            original = target.read_bytes()
            marker = (self.state / 'launchd-installed.plist').read_bytes()
            failure = type('Result', (), {'returncode': 1, 'stderr': 'failure'})()
            success = type('Result', (), {'returncode': 0, 'stderr': ''})()
            run.side_effect = [success, failure, success, success]
            with self.assertRaisesRegex(RuntimeError, 'Failed to start'):
                auto.install(self.active, self.state, self.agents, 7200, '/bin', self.profile)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual((self.state / 'launchd-installed.plist').read_bytes(), marker)

    def test_install_and_remove_managed_job(self):
        with patch.object(auto.sys, 'platform', 'darwin'), patch.object(auto.subprocess, 'run') as run:
            run.return_value.returncode = 0
            target = auto.install(self.active, self.state, self.agents, 3600, '/bin', self.profile)
            self.assertTrue(target.exists())
            self.assertTrue((self.state / 'launchd-installed.plist').exists())
            auto.uninstall(self.state, self.agents)
            self.assertFalse(target.exists())


if __name__ == '__main__':
    unittest.main()
