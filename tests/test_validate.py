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
        (self.root / '.claude-plugin').mkdir()
        (self.root / '.claude-plugin/plugin.json').write_text(json.dumps({'name': 'agent-config', 'version': '1.0.0'}))
        (self.root / '.claude-plugin/marketplace.json').write_text(json.dumps({'plugins': [{'name': 'agent-config'}]}))
        (self.root / 'version.json').write_text(json.dumps({'version': '1.0.0'}))
        (self.root / 'commands').mkdir()
        (self.root / 'commands/example.md').write_text('example')
        (self.root / 'skills/example').mkdir(parents=True)
        self.skill = self.root / 'skills/example/SKILL.md'
        self.skill.write_text('---\nname: example\ndescription: An example skill\n---\n\nDo work.\n')

    def validate(self):
        return subprocess.run([sys.executable, str(ROOT / 'scripts/validate.py'), str(self.root)], capture_output=True, text=True)

    def test_validation_does_not_write_bytecode_to_engine_snapshot(self):
        scripts = self.root / '.engine/scripts'
        scripts.mkdir(parents=True)
        for filename in ('validate.py', 'sync-claude-plugin.py', 'sync-claude-permissions.py', 'sync-codex-permissions.py', 'sync-compact-limit.py', 'pi_packages.py', 'pi_routes.py', 'context-size.py', 'handoff_models.py', 'review_models.py'):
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

    def test_missing_counterpart_and_dependency_are_reported(self):
        self.assertEqual(self.validate().returncode, 0)
        self.skill.write_text(self.skill.read_text() + '\nInvoke `$missing`.\n')
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing skill missing', result.stderr)
        (self.root / 'commands/example.md').unlink()
        result = self.validate()
        self.assertIn('Command/skill mismatch', result.stderr)

    def test_hook_path_and_unpackaged_directory_are_reported(self):
        (self.root / 'hooks').mkdir()
        (self.root / 'hooks/hooks.json').write_text('{"command": "${CLAUDE_PLUGIN_ROOT}/scripts/missing.sh"}')
        self.assertIn('hook path scripts/missing.sh', self.validate().stderr)
        (self.root / 'scripts').mkdir()
        (self.root / 'scripts/missing.sh').write_text('#!/bin/sh\n')
        self.assertEqual(self.validate().returncode, 0)
        (self.root / 'newdir').mkdir()
        self.assertIn('newdir/ is neither packaged', self.validate().stderr)

    def test_evaluations_directory_is_accepted_without_packaging(self):
        (self.root / 'evaluations/model-bench').mkdir(parents=True)
        (self.root / 'evaluations/model-bench/results.md').write_text('results')
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_plugin_version_and_frontmatter_fail(self):
        (self.root / 'version.json').write_text('{"version":"latest"}')
        self.skill.write_text('---\nname: example\ndescription: Example\nunknown: value\n---\n')
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('semantic version', result.stderr)
        self.assertIn('unsupported frontmatter', result.stderr)

    def test_shared_reference_must_exist_for_both_clients(self):
        self.skill.write_text(self.skill.read_text() + '\nRead `$SKILL_REPO_ROOT/references/pr-policy.md`.\n')
        (self.root / 'commands/example.md').write_text('Read `${CLAUDE_PLUGIN_ROOT}/references/pr-policy.md`.')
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
