import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='validate agent ')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'version.json').write_text(json.dumps({'version': '1.0.0'}))
        (self.root / 'skills/example').mkdir(parents=True)
        self.skill = self.root / 'skills/example/SKILL.md'
        self.skill.write_text('---\nname: example\ndescription: An example skill\n---\n\nDo work.\n')

    def validate(self):
        return subprocess.run([sys.executable, str(ROOT / 'scripts/validate.py'), str(self.root)], capture_output=True, text=True)

    def test_validation_does_not_write_bytecode_to_engine_snapshot(self):
        scripts = self.root / '.engine/scripts'
        scripts.mkdir(parents=True)
        for filename in ('validate.py', 'sync-compact-limit.py', 'pi_packages.py', 'pi_routes.py', 'context-size.py', 'handoff_models.py', 'review_models.py'):
            shutil.copyfile(ROOT / 'scripts' / filename, scripts / filename)

        env = os.environ.copy()
        env.pop('PYTHONDONTWRITEBYTECODE', None)
        env.pop('PYTHONPYCACHEPREFIX', None)
        result = subprocess.run(
            [sys.executable, str(scripts / 'validate.py'), str(self.root)],
            capture_output=True, text=True, env=env,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((scripts / '__pycache__').exists())

    def test_missing_skill_dependency_is_reported(self):
        self.assertEqual(self.validate().returncode, 0)
        self.skill.write_text(self.skill.read_text() + '\nInvoke `$missing`.\n')
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing skill missing', result.stderr)

    def test_retired_command_files_are_reported(self):
        (self.root / 'commands').mkdir()
        (self.root / 'commands/example.md').write_text('example')
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('command files are retired', result.stderr)

    def test_retired_plugin_and_hook_files_are_not_validated(self):
        (self.root / '.claude-plugin').mkdir()
        (self.root / '.claude-plugin/plugin.json').write_text('{not json')
        (self.root / 'hooks').mkdir()
        (self.root / 'hooks/hooks.json').write_text('{"command": "${CLAUDE_PLUGIN_ROOT}/scripts/missing.sh"}')
        (self.root / 'newdir').mkdir()
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_evaluations_directory_is_accepted_without_packaging(self):
        (self.root / 'evaluations/model-bench').mkdir(parents=True)
        (self.root / 'evaluations/model-bench/results.md').write_text('results')
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_version_and_frontmatter_fail(self):
        (self.root / 'version.json').write_text('{"version":"latest"}')
        self.skill.write_text('---\nname: example\ndescription: Example\nunknown: value\n---\n')
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('semantic version', result.stderr)
        self.assertIn('unsupported frontmatter', result.stderr)

    def test_skill_reference_must_exist(self):
        self.skill.write_text(self.skill.read_text() + '\nRead `$SKILL_REPO_ROOT/references/pr-policy.md`.\n')
        self.assertNotEqual(self.validate().returncode, 0)
        (self.root / 'references').mkdir()
        (self.root / 'references/pr-policy.md').write_text('Policy')
        self.assertEqual(self.validate().returncode, 0)

    def test_workflow_policies_are_rejected(self):
        (self.root / 'instructions/workflows').mkdir(parents=True)
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('workflow policies are no longer supported', result.stderr)


if __name__ == '__main__':
    unittest.main()
