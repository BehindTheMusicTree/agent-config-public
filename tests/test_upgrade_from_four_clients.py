import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cli_traps import retired_client_traps

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sync_release', ROOT / 'scripts/sync-local-release.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def tree(root):
    """Map every path under root to its kind and content, without following symlinks."""
    found = {}
    if not os.path.lexists(root):
        return found
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(dirpath) / name
            if path.is_symlink():
                found[str(path)] = ('link', os.readlink(path))
            elif path.is_dir():
                found[str(path)] = ('dir',)
            else:
                found[str(path)] = ('file', path.read_bytes())
    return found


class UpgradeFromFourClientsTests(unittest.TestCase):
    """A v1 installation synchronized four clients; the new engine must only manage Pi and Kiro."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='upgrade four clients ')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        environment = patch.dict(os.environ, {
            'HOME': str(self.base / 'home'),
            'XDG_CONFIG_HOME': str(self.base / 'xdg'),
            'GIT_CONFIG_GLOBAL': str(self.base / 'gitconfig'),
            'GIT_CONFIG_NOSYSTEM': '1',
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        for directory in ('instructions', 'adapters', 'references'):
            shutil.copytree(ROOT / directory, self.repo / directory)
        (self.repo / 'settings').mkdir()
        (self.repo / 'scripts').mkdir()
        for script in ('graphify-fresh.sh', 'graphify-notice.txt', 'kiro-handoff-hook.py'):
            shutil.copy(ROOT / 'scripts' / script, self.repo / 'scripts' / script)
        (self.repo / 'version.json').write_text(json.dumps({'version': '1.0.0'}))
        (self.repo / 'skills/example').mkdir(parents=True)
        (self.repo / 'skills/example/SKILL.md').write_text('# example\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'release')
        self.git('tag', 'v1.0.0')
        self.releases = self.base / 'releases'
        self.kiro = self.base / 'kiro'
        self.pi = self.base / 'pi'
        self.home = self.base / 'home'
        external = patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': 'missing-graphify-for-tests'})
        external.start()
        self.addCleanup(external.stop)

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True)

    def execute(self):
        return sync.synchronize(self.repo, 'v1.0.0', self.releases, homes={'kiro': self.kiro, 'pi': self.pi})

    def legacy_four_client_state(self):
        """Artifacts a v1 synchronization left in the Claude Code and Codex homes."""
        old_snapshot = self.base / 'old-snapshot/skills/example'
        old_snapshot.mkdir(parents=True)
        (old_snapshot / 'SKILL.md').write_text('# old example\n')
        for client, instructions in (('.claude', 'CLAUDE.md'), ('.codex', 'AGENTS.md')):
            (self.home / client / 'skills').mkdir(parents=True)
            (self.home / client / 'skills/example').symlink_to(old_snapshot)
            (self.home / client / instructions).write_text('old four-client instructions\n')
        (self.home / '.claude/settings.json').write_text(json.dumps({'hooks': {'Stop': []}}))
        (self.home / '.codex/hooks.json').write_text(json.dumps({'hooks': []}))
        return tree(self.home)

    def test_upgrade_replaces_pi_and_kiro_and_leaves_retired_homes_untouched(self):
        before = self.legacy_four_client_state()
        calls = self.enterContext(retired_client_traps())
        source = self.execute()
        self.assertEqual((self.kiro / 'skills/example').resolve(), source / 'skills/example')
        self.assertEqual((self.pi / 'skills/example').resolve(), source / 'skills/example')
        self.assertIn(str(source), (self.kiro / 'steering/AGENTS.md').read_text())
        self.assertIn(str(source), (self.pi / 'AGENTS.md').read_text())
        self.assertEqual(tree(self.home), before)
        self.assertEqual(calls(), [])

    def test_check_after_upgrade_reports_no_drift_and_writes_nothing(self):
        self.legacy_four_client_state()
        source = self.execute()
        sources = {'default': source}
        managed = tree(self.kiro), tree(self.pi), tree(self.home)
        self.assertEqual(sync.kiro_drift(sources, self.kiro), [])
        self.assertEqual(sync.pi_drift(sources, self.pi), [])
        self.assertEqual((tree(self.kiro), tree(self.pi), tree(self.home)), managed)

    def test_check_rejects_kiro_drift_without_writing(self):
        self.legacy_four_client_state()
        source = self.execute()
        (self.kiro / 'steering/AGENTS.md').write_text('local edit')
        managed = tree(self.kiro), tree(self.pi), tree(self.home)
        with self.assertRaisesRegex(ValueError, 'Locally modified'):
            sync.kiro_drift({'default': source}, self.kiro)
        self.assertEqual((tree(self.kiro), tree(self.pi), tree(self.home)), managed)

    def test_fresh_install_creates_no_retired_home(self):
        calls = self.enterContext(retired_client_traps())
        self.execute()
        self.assertFalse((self.home / '.claude').exists())
        self.assertFalse((self.home / '.codex').exists())
        self.assertEqual(calls(), [])


if __name__ == '__main__':
    unittest.main()
