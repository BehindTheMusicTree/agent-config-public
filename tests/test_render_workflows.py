import json
import hashlib
import subprocess
import sys
import tempfile
import unittest
import importlib.util
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/render-workflows.py'


class RenderTests(unittest.TestCase):
    def test_create_pr_policy_in_both_clients(self):
        for path in ('commands/create-pr.md', 'skills/create-pr/SKILL.md'):
            with self.subTest(path=path):
                content = (ROOT / path).read_text()
                changelog = content.partition('## Step 3 — Changelog')[2].partition('## Step 4')[0]
                self.assertIn('Reuse an existing category heading under `[Unreleased]`', changelog)
                self.assertIn('create one only if that category is missing', changelog)
                self.assertIn('git rev-parse --path-format=absolute --git-path pr-description.md', content)
                self.assertIn('Report the absolute path after writing', content)
                self.assertNotIn('.github/pr-descriptions/', content)

    def test_refresh_worktree_indexes_the_new_branch_in_both_clients(self):
        expected = {
            'commands/refresh-worktree.md': '"${CLAUDE_PLUGIN_ROOT}/scripts/graphify-fresh.sh"',
            'skills/refresh-worktree/SKILL.md': '"$SKILL_REPO_ROOT/scripts/graphify-fresh.sh"',
        }
        for path, script in expected.items():
            with self.subTest(path=path):
                content = (ROOT / path).read_text()
                step8 = content.partition('## Step 8 — Switch branches')[2].partition('## Step 9')[0]
                switch = step8.index('git switch -c <new-branch> <base_sha>')
                ensure = step8.index(f'{script} --ensure "$(git rev-parse --show-toplevel)"')
                self.assertGreater(ensure, switch)
                output = content.partition('## Output format')[2]
                self.assertIn('graph_status=', output)
                self.assertIn('awaits stale-lock recovery', step8)
                self.assertIn('the repository does not use Graphify, or the CLI or python3 is missing', step8)

    def test_write_failure_restores_previous_outputs(self):
        spec = importlib.util.spec_from_file_location('render_workflows', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / 'workflows').mkdir()
            (root / 'commands').mkdir()
            (root / 'skills/example').mkdir(parents=True)
            (root / 'workflows/example.json').write_text(json.dumps({'blocks': [{'shared': 'new'}]}))
            first = root / 'commands/example.md'
            second = root / 'skills/example/SKILL.md'
            first.write_text('original')
            second.write_text('original')
            digest = hashlib.sha256(b'original').hexdigest()
            (root / '.workflow-generated.json').write_text(json.dumps({'commands/example.md': digest, 'skills/example/SKILL.md': digest}))
            original_write = Path.write_text
            def failing_write(path, *args, **kwargs):
                if path == second:
                    raise PermissionError('read-only')
                return original_write(path, *args, **kwargs)
            with patch.object(Path, 'write_text', failing_write):
                with self.assertRaises(OSError):
                    module.render(root, True)
            self.assertEqual(first.read_text(), 'original')
            self.assertEqual(second.read_text(), 'original')

    def test_invalid_output_does_not_change_other_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'commands').mkdir()
            (root / 'skills/example/SKILL.md').mkdir(parents=True)
            (root / 'commands/example.md').write_text('original')
            (root / 'workflows/example.json').write_text(json.dumps({'blocks': [{'shared': 'new'}]}))
            result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), '--apply'], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((root / 'commands/example.md').read_text(), 'original')

    def test_creates_new_workflow_and_rejects_orphan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'workflows/example.json').write_text(json.dumps({'blocks': [{'shared': 'content\n'}]}))
            command = [sys.executable, str(SCRIPT), '--root', str(root)]
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(subprocess.run(command + ['--apply'], capture_output=True).returncode, 0)
            self.assertEqual((root / 'skills/example/SKILL.md').read_text(), 'content\n')
            (root / 'workflows/example.json').unlink()
            self.assertNotEqual(subprocess.run(command + ['--apply'], capture_output=True).returncode, 0)
            self.assertTrue((root / 'commands/example.md').exists())

    def test_drift_and_regeneration(self):
        with tempfile.TemporaryDirectory(prefix='workflow project ') as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'commands').mkdir()
            (root / 'skills/example').mkdir(parents=True)
            (root / 'workflows/example.json').write_text(json.dumps({'blocks': [
                {'shared': 'common\n'}, {'claude': 'claude\n', 'codex': 'codex\n'}
            ]}))
            (root / 'commands/example.md').write_text('common\nclaude\n')
            (root / 'skills/example/SKILL.md').write_text('common\ncodex\n')
            def run(*args):
                return subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), *args], capture_output=True, text=True)
            self.assertEqual(run('--apply').returncode, 0)
            self.assertEqual(run().returncode, 0)
            (root / 'commands/example.md').write_text('changed')
            self.assertNotEqual(run().returncode, 0)
            self.assertNotEqual(run('--apply').returncode, 0)
            self.assertEqual((root / 'commands/example.md').read_text(), 'changed')
            (root / 'commands/example.md').write_text('common\nclaude\n')
            self.assertEqual(run().returncode, 0)

    def test_invalid_source_does_not_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'workflows/example.json').write_text('{"blocks": [{"bad": "x"}]}')
            result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), '--apply'], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / 'commands').exists())
