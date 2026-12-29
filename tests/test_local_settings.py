import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('local_settings', ROOT / 'scripts/local_settings.py')
local_settings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_settings)

ROUTES = {
    'routes': {'plan': ['openai-codex/gpt-6.3-astra:medium', 'anthropic/claude-opus-5-6:medium'],
               'implement': ['anthropic/claude-haiku-5-5:high', 'openai-codex/gpt-6.2-sol:medium']},
    'boostRoutes': {
        'anthropic': {'max': {'implement': ['anthropic/claude-sonnet-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']},
                      'medium': {'plan': ['anthropic/claude-opus-5-6:medium', 'openai-codex/gpt-6.3-astra:medium']}},
        'openai-codex': {'max': {'implement': ['openai-codex/gpt-6.2-sol:medium', 'anthropic/claude-haiku-5-5:high']}},
    },
}
MATRIX = {'maxEffort': 'medium', 'models': {
    'anthropic': {'standard': 'claude-sonnet-5-6/medium', 'deep': 'claude-opus-5-6/medium'}}}
MODELS = ['openai-codex/gpt-6.3-astra', 'openai-codex/gpt-6.2-sol', 'anthropic/claude-opus-5-6',
          'anthropic/claude-sonnet-5-6', 'anthropic/claude-haiku-5-5']


class FileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / local_settings.FILE

    def test_absent_file_reads_as_none(self):
        self.assertIsNone(local_settings.read(self.path))

    def test_written_settings_are_read_back_and_an_empty_file_is_removed(self):
        data = {'version': 1, 'boost': {'provider': 'anthropic'}}
        local_settings.write(self.path, data)
        self.assertEqual(local_settings.read(self.path), data)
        local_settings.write(self.path, {'version': 1})
        self.assertFalse(self.path.exists())

    def test_invalid_shapes_and_links_are_refused(self):
        for text in ('{', '[]', '{"version": 2}', '{"version": 1, "extra": 1}', '{"version": 1, "boost": "max"}'):
            with self.subTest(text):
                self.path.write_text(text)
                with self.assertRaises(ValueError):
                    local_settings.read(self.path)
        self.path.unlink()
        self.path.symlink_to(self.path.with_name('elsewhere'))
        with self.assertRaisesRegex(ValueError, 'unmanaged'):
            local_settings.read(self.path)


    def test_permanent_overrides_are_refused_with_the_recovery(self):
        boost = '"boost": {"provider": "anthropic", "mode": "max", "until": "2999-01-01T00:00:00+00:00"}'
        for text in ('{"version": 1, "boost": null}',
                     '{"version": 1, "routes": {"plan": ["a", "b"]}, ' + boost + '}',
                     '{"version": 1, "reviewModels": {"anthropic": {"standard": "claude-opus-5-6/low"}}}'):
            with self.subTest(text):
                self.path.write_text(text)
                with self.assertRaisesRegex(ValueError, 'permanent local overrides are no longer supported; use the '
                                            'previous local-settings.py reset route, reset review or reset boost'):
                    local_settings.read(self.path)


class CommandTests(unittest.TestCase):
    """Runs the command of an installed snapshot against isolated agent homes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='local settings ')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.releases = self.base / 'releases'
        self.public = self.releases / 'sources/public' / ('a' * 40)
        self.private = self.releases / 'sources/private' / ('b' * 40)
        for directory in ('instructions', 'adapters', 'references', 'scripts'):
            shutil.copytree(ROOT / directory, self.public / directory, ignore=shutil.ignore_patterns('__pycache__'))
        (self.public / 'skills/example').mkdir(parents=True)
        (self.public / 'skills/example/SKILL.md').write_text('# example\n')
        for name in ('instructions', 'settings', 'skills'):
            (self.private / name).mkdir(parents=True)
        (self.private / 'instructions/global.md').write_text('Private working agreements')
        (self.private / 'instructions/rules').mkdir()
        (self.private / 'instructions/rules/internal.md').write_text('Private rule')
        (self.private / 'instructions/scopes.json').write_text(json.dumps(
            {'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working on internal code'}}))
        self.write('pi-routes.json', ROUTES)
        self.write('review-models.json', MATRIX)
        self.write('compaction-policy.json', {
            'targetTokens': 145000, 'piContextWindows': {model: 272000 for model in MODELS}, 'alignPiWindows': []})
        (self.base / 'active-sources.json').write_text(json.dumps(
            {'version': 1, 'sources': {'public': str(self.public), 'private': str(self.private)}}))
        # An activated profile has its runtime links; local settings are refused without them.
        spec = importlib.util.spec_from_file_location('remote_for_local_settings', ROOT / 'scripts/prepare-remote-release.py')
        remote = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(remote)
        remote.publish_runtime(self.base, {'public': self.public, 'private': self.private})
        self.kiro, self.pi = self.base / 'kiro', self.base / 'pi'
        self.settings = self.base / local_settings.FILE
        # Without ~/.local/bin on PATH the real graphify CLI cannot write into these homes.
        self.env = {**os.environ, 'HOME': str(self.base / 'home'), 'XDG_CONFIG_HOME': str(self.base / 'xdg'),
                    'GIT_CONFIG_GLOBAL': str(self.base / 'gitconfig'), 'GIT_CONFIG_NOSYSTEM': '1',
                    'PATH': '/usr/bin:/bin'}

    def write(self, name, data):
        (self.private / 'settings' / name).write_text(json.dumps(data))

    def run_command(self, *args):
        return subprocess.run(
            [sys.executable, str(self.public / 'scripts/local-settings.py'), '--releases', str(self.releases),
             '--kiro-home', str(self.kiro), '--pi-home', str(self.pi), *args],
            capture_output=True, text=True, check=False, env=self.env)

    def succeed(self, *args):
        result = self.run_command(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def handoff_extension(self):
        return next(path for path in (self.pi / 'extensions').iterdir() if 'handoff' in path.name).read_text()

    def test_a_boost_is_installed_and_reset_restores_the_released_output(self):
        self.succeed('reset')
        released = (self.pi / 'AGENTS.md').read_text(), self.handoff_extension()
        output = self.succeed('boost', 'medium', '--until', '2999-01-01T00:00:00+00:00')
        self.assertIn('boost: anthropic medium until 2999-01-01T00:00:00+00:00 (local)', output)
        self.assertIn('route plan: openai-codex/gpt-6.3-astra:medium, anthropic/claude-opus-5-6:medium; boosted: ', output)
        self.assertIn('review anthropic standard: claude-sonnet-5-6/medium', output)
        self.assertEqual((self.pi / 'AGENTS.md').read_text(), released[0])
        self.assertIn('const LOCAL_BOOST: Boost | null = {"provider": "anthropic", "mode": "medium"',
                      self.handoff_extension())
        self.assertTrue((self.pi / '.agent-config-reload').exists())
        self.succeed('reset', 'boost')
        self.assertFalse(self.settings.exists())
        self.assertEqual(((self.pi / 'AGENTS.md').read_text(), self.handoff_extension()), released)
        self.assertEqual(list(self.releases.rglob('__pycache__')), [])

    def test_an_expired_boost_is_shown_as_such_and_boosts_nothing(self):
        output = self.succeed('boost', 'medium', '--until', '2000-01-01T00:00:00+00:00')
        self.assertIn('boost: anthropic medium until 2000-01-01T00:00:00+00:00, expired (local)', output)
        self.assertNotIn('boosted:', output)

    def test_an_expired_local_boost_leaves_the_released_one_in_effect(self):
        self.write('pi-routes.json', {**ROUTES, 'activeBoost': {
            'provider': 'anthropic', 'mode': 'medium', 'until': '2999-01-01T00:00:00+00:00'}})
        output = self.succeed('boost', 'medium', '--until', '2000-01-01T00:00:00+00:00')
        self.assertIn('boost: anthropic medium until 2000-01-01T00:00:00+00:00, expired (local)', output)
        self.assertIn('boost: anthropic medium until 2999-01-01T00:00:00+00:00 (repository)', output)
        self.assertIn('; boosted: ', output)

    def test_a_running_local_boost_replaces_the_running_released_one(self):
        self.write('pi-routes.json', {**ROUTES, 'activeBoost': {
            'provider': 'anthropic', 'mode': 'medium', 'until': '2999-01-01T00:00:00+00:00'}})
        output = self.succeed('boost', 'max', '--provider', 'openai-codex', '--until', '2999-01-01T00:00:00+00:00')
        self.assertIn('boost: anthropic medium until 2999-01-01T00:00:00+00:00, replaced by the local boost '
                      '(repository)', output)
        lines = output.splitlines()
        plan, implement = (next(line for line in lines if line.startswith(f'route {phase}:'))
                           for phase in ('plan', 'implement'))
        self.assertNotIn('boosted:', plan)
        self.assertIn('; boosted: openai-codex/gpt-6.2-sol:medium, ', implement)

    def test_permanent_override_commands_are_gone(self):
        for args in (('route', 'plan', 'a', 'b'), ('review', 'anthropic', 'deep', 'a'), ('reset', 'route')):
            with self.subTest(args):
                self.assertEqual(self.run_command(*args).returncode, 2)
                self.assertFalse(self.settings.exists())
                self.assertFalse(self.pi.exists())

    def test_permanent_override_file_blocks_changes_until_a_full_reset(self):
        self.succeed('reset')
        before = '{"version": 1, "routes": {"plan": ["a", "b"]}}'
        self.settings.write_text(before)
        installed = self.handoff_extension()
        for args in (('show',), ('boost', 'off'), ('reset', 'boost'),
                     ('boost', 'medium', '--until', '2999-01-01T00:00:00+00:00')):
            with self.subTest(args):
                result = self.run_command(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn('permanent local overrides', result.stderr)
                self.assertEqual((self.settings.read_text(), self.handoff_extension()), (before, installed))
        self.succeed('reset')
        self.assertFalse(self.settings.exists())

    def test_a_mode_of_one_provider_needs_no_provider_and_a_shared_one_does(self):
        self.succeed('boost', 'medium', '--until', '2999-01-01T00:00:00+00:00')
        self.assertEqual(json.loads(self.settings.read_text())['boost']['provider'], 'anthropic')
        result = self.run_command('boost', 'max', '--until', '2999-01-01T00:00:00+00:00')
        self.assertEqual(result.returncode, 1)
        self.assertIn('--provider is required', result.stderr)
        self.succeed('boost', 'max', '--provider', 'openai-codex', '--until', '2999-01-01T00:00:00+00:00')
        self.assertIn('boost: none', self.succeed('boost', 'off'))
        self.assertFalse(self.settings.exists())

    def test_invalid_settings_change_neither_the_file_nor_the_homes(self):
        self.succeed('boost', 'medium', '--until', '2999-01-01T00:00:00+00:00')
        before = self.settings.read_text(), self.handoff_extension()
        for args, message in (
                (('boost', 'medium', '--until', 'tomorrow'), 'ISO 8601'),
                (('boost', 'medium', '--provider', 'openai-codex', '--until', '2999-01-01T00:00:00+00:00'),
                 'no boostRoutes profile')):
            with self.subTest(args):
                result = self.run_command(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                self.assertEqual((self.settings.read_text(), self.handoff_extension()), before)

    def test_a_full_reset_removes_an_unreadable_file(self):
        self.settings.write_text('{')
        self.succeed('reset')
        self.assertFalse(self.settings.exists())


if __name__ == '__main__':
    unittest.main()
