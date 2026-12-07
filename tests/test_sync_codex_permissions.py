import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


perms = load('codex_permissions', 'sync-codex-permissions.py')
instructions = load('global_instructions', 'install-instructions.py')
HEADER = perms.HEADER


class CodexPermissionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='codex permissions ')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.home = self.base / 'codex'
        self.home.mkdir()
        self.n = 0

    def source(self, fragment):
        self.n += 1
        root = self.base / f'source{self.n}'
        (root / 'settings').mkdir(parents=True)
        (root / 'settings/permissions.json').write_text(json.dumps(fragment))
        return root

    def sync(self, *fragments):
        roots = [self.source(f) for f in fragments]
        instructions.apply(perms.prepare(self.home, roots))
        return roots

    @property
    def rules(self):
        return self.home / 'rules/agent-config.rules'

    def test_translates_prefix_rules(self):
        self.assertEqual(perms.translate('Bash(ssh 207.180.249.29-read *)', 'allow'), ['ssh', '207.180.249.29-read'])
        self.assertEqual(perms.translate('Bash(~/git/x/vps-read.sh *)', 'allow'), ['~/git/x/vps-read.sh'])
        self.assertEqual(perms.translate('Bash(ssh vps-read:*)', 'ask'), ['ssh', 'vps-read'])
        self.assertIsNone(perms.translate('WebFetch(domain:example.com)', 'allow'))
        self.assertIsNone(perms.translate('mcp__server__tool', 'allow'))

    def test_untranslatable_bash_rules_fail(self):
        for rule in ('Bash(ls)', 'Bash(git * main)', 'Bash(echo "a b" *)', 'Bash', 'Bash(*)', 'Bash( *)'):
            with self.subTest(rule=rule), self.assertRaisesRegex(
                    ValueError, rf"cannot express {__import__('re').escape(repr(rule))} \(allow\): only prefix rules ending"):
                perms.translate(rule, 'allow')

    def test_renders_merged_sources_by_decision(self):
        self.sync({'allow': ['Bash(a *)', 'WebFetch(x)'], 'deny': ['Bash(rm -rf *)'], 'retire': ['Bash(old)']},
                  {'ask': ['Bash(git push *)'], 'allow': ['Bash(b:*)']})
        self.assertEqual(self.rules.read_text(), HEADER + ''.join([
            'prefix_rule(pattern=["a"], decision="allow")\n',
            'prefix_rule(pattern=["b"], decision="allow")\n',
            'prefix_rule(pattern=["git", "push"], decision="prompt")\n',
            'prefix_rule(pattern=["rm", "-rf"], decision="forbidden")\n']))

    def test_second_sync_changes_nothing(self):
        roots = self.sync({'allow': ['Bash(a *)']})
        self.assertEqual(perms.prepare(self.home, roots), [])

    def test_dropping_every_rule_removes_the_file(self):
        self.sync({'allow': ['Bash(a *)']})
        self.sync({'allow': ['WebFetch(x)']})
        self.assertFalse(self.rules.exists())

    def test_nothing_to_write_changes_nothing(self):
        self.assertEqual(perms.prepare(self.home, [self.source({'allow': ['WebFetch(x)']})]), [])
        self.assertFalse((self.home / 'rules').exists())

    def test_default_rules_are_untouched(self):
        (self.home / 'rules').mkdir()
        (self.home / 'rules/default.rules').write_text('prefix_rule(pattern=["x"], decision="allow")\n')
        self.sync({'allow': ['Bash(a *)']})
        self.assertEqual((self.home / 'rules/default.rules').read_text(), 'prefix_rule(pattern=["x"], decision="allow")\n')

    def test_unmanaged_file_and_symlinks_are_refused(self):
        (self.home / 'rules').mkdir()
        self.rules.write_text('prefix_rule(pattern=["x"], decision="allow")\n')
        root = self.source({'allow': ['Bash(a *)']})
        with self.assertRaisesRegex(ValueError, 'unmanaged Codex rules'):
            perms.prepare(self.home, [root])
        self.rules.unlink()
        target = self.base / 'elsewhere.rules'
        target.write_text(HEADER)
        self.rules.symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'symlinked Codex rules'):
            perms.prepare(self.home, [root])

    def test_rollback_restores_the_file(self):
        self.sync({'allow': ['Bash(a *)']})
        before = self.rules.read_text()
        [change] = perms.prepare(self.home, [self.source({'allow': ['Bash(b *)']})])
        instructions.apply([change])
        instructions.apply([(change[0], change[2], change[1])])
        self.assertEqual(self.rules.read_text(), before)


if __name__ == '__main__':
    unittest.main()
