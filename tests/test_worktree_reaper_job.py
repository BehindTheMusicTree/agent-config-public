import importlib.util
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

from launchctl_fake import FakeLaunchctl

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reaper = load('worktree_reaper_job', 'manage-worktree-reaper.py')
auto = load('auto_sync', 'manage-auto-sync.py')


class WorktreeReaperJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='worktree reaper ')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.active = self.root / 'current'
        (self.active / 'scripts').mkdir(parents=True)
        # The macOS sync job passes --alert, so the active runner must advertise it.
        for script in ('worktree-sweep.sh', 'prepare-remote-release.py'):
            (self.active / 'scripts' / script).write_text('# script --alert\n')
        self.state = self.root / 'state'
        self.agents = self.root / 'agents'
        self.git_root = self.root / 'git'
        self.git_root.mkdir()
        self.profile = self.root / 'profile.json'
        self.profile.write_text('{}')
        self.path = str(self.tools('tools', '5'))

    def tools(self, name, bash_version):
        directory = self.root / name
        directory.mkdir()
        for tool in ('bash', 'git', 'gh', 'lsof'):
            stub = directory / tool
            stub.write_text(f'#!/bin/sh\necho {bash_version}\n')
            stub.chmod(0o755)
        return directory

    def build(self, **overrides):
        values = dict(active=self.active, state=self.state, git_root=self.git_root,
                      interval=900, min_idle_minutes=60, path=self.path)
        values.update(overrides)
        return reaper.build_plist(**values)

    def install(self, interval=900):
        return reaper.install(self.active, self.state, self.agents, self.git_root, interval, 60, self.path)

    def test_plist_runs_the_sweep_of_the_active_release(self):
        config = self.build()
        self.assertEqual(plistlib.loads(plistlib.dumps(config)), config)
        self.assertEqual(config['Label'], reaper.LABEL)
        arguments = config['ProgramArguments']
        self.assertEqual(arguments[1], str(self.active / 'scripts/worktree-sweep.sh'))
        self.assertEqual(arguments[2:], [
            '--git-root', str(self.git_root), '--min-idle-minutes', '60',
            '--log', str(self.state / 'worktree-reaper.log'),
        ])
        self.assertEqual(config['StartInterval'], 900)
        self.assertTrue(config['RunAtLoad'])

    def test_rejects_invalid_configuration(self):
        for overrides in (
            {'interval': 5},
            {'min_idle_minutes': -1},
            {'active': self.root / 'missing'},
            {'git_root': self.root / 'missing'},
            {'path': str(self.tools('old', '3'))},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.build(**overrides)

    def test_rejects_a_missing_tool(self):
        (Path(self.path) / 'gh').unlink()
        with self.assertRaisesRegex(ValueError, 'gh is required'):
            self.build()

    def test_install_refuses_unmanaged_file(self):
        self.agents.mkdir()
        target = self.agents / (reaper.LABEL + '.plist')
        target.write_text('personal')
        with patch.object(reaper.sys, 'platform', 'darwin'):
            with self.assertRaisesRegex(ValueError, 'unmanaged'):
                self.install()
        self.assertEqual(target.read_text(), 'personal')

    def test_uninstall_refuses_reaper_loaded_from_another_file(self):
        fake = FakeLaunchctl()
        fake.loaded[reaper.LABEL] = '/elsewhere/reaper.plist'
        with patch.object(reaper.subprocess, 'run', fake):
            with self.assertRaisesRegex(ValueError, 'loaded from'):
                reaper.uninstall(self.root / 'missing-state', self.root / 'missing-agents')
        self.assertEqual(fake.commands('bootout'), [])
        self.assertIn(reaper.LABEL, fake.loaded)

    def test_install_and_remove_managed_job(self):
        fake = FakeLaunchctl()
        with patch.object(reaper.sys, 'platform', 'darwin'), patch.object(reaper, 'bash_major', return_value=5), \
                patch.object(reaper.subprocess, 'run', fake):
            target = self.install()
            self.assertTrue(target.exists())
            self.assertTrue((self.state / reaper.MARKER).exists())
            self.assertEqual(fake.loaded[reaper.LABEL], str(target))
            reaper.uninstall(self.state, self.agents)
            self.assertFalse(target.exists())
            self.assertFalse((self.state / reaper.MARKER).exists())
            self.assertNotIn(reaper.LABEL, fake.loaded)

    def test_failed_bootstrap_restores_old_configuration(self):
        fake = FakeLaunchctl()
        with patch.object(reaper.sys, 'platform', 'darwin'), patch.object(reaper, 'bash_major', return_value=5), \
                patch.object(reaper.subprocess, 'run', fake):
            target = self.install()
            original = target.read_bytes()
            fake.failing_bootstraps = 1
            with self.assertRaisesRegex(RuntimeError, 'Failed to start'):
                self.install(interval=1800)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual((self.state / reaper.MARKER).read_bytes(), original)
            self.assertEqual(fake.loaded[reaper.LABEL], str(target))

    def test_sync_and_reaper_jobs_coexist(self):
        fake = FakeLaunchctl()
        with patch.object(reaper.sys, 'platform', 'darwin'), patch.object(reaper, 'bash_major', return_value=5), \
                patch.object(reaper.subprocess, 'run', fake):
            sync = auto.install(self.active, self.state, self.agents, 3600, '/bin:/usr/bin', self.profile)
            sweep = self.install()
            self.assertNotEqual(sync, sweep)
            self.assertEqual((self.state / 'launchd-installed.plist').read_bytes(), sync.read_bytes())
            self.assertEqual((self.state / reaper.MARKER).read_bytes(), sweep.read_bytes())


if __name__ == '__main__':
    unittest.main()
