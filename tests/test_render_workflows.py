import json
import hashlib
import re
import subprocess
import sys
import tempfile
import unittest
import importlib.util
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/render-workflows.py'


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class RenderTests(unittest.TestCase):
    def test_create_pr_policy_is_rendered_as_skill(self):
        content = (ROOT / 'skills/create-pr/SKILL.md').read_text()
        changelog = content.partition('## Step 3 — Changelog')[2].partition('## Step 4')[0]
        self.assertIn('Reuse an existing category heading under `[Unreleased]`', changelog)
        self.assertIn('create one only if that category is missing', changelog)
        self.assertIn('git rev-parse --path-format=absolute --git-path pr-description.md', content)
        self.assertIn('Report the absolute path after writing', content)
        self.assertNotIn('.github/pr-descriptions/', content)

    def test_create_pr_opens_the_pull_request_through_the_checked_script(self):
        content = (ROOT / 'skills/create-pr/SKILL.md').read_text()
        self.assertIn('python3 "$SKILL_REPO_ROOT/scripts/open-pr.py" --base <base-branch>', content)
        self.assertIsNone(re.search(r'^\s*gh pr create', content, re.M))
        spec = importlib.util.spec_from_file_location('open_pr', ROOT / 'scripts' / 'open-pr.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        step_six = content.partition('## Step 6')[2].partition('## Step 7')[0]
        built_in = re.search(r'For `none`, use the built-in one:\n```\n(.*?)```', step_six, re.S)
        self.assertIsNotNone(built_in)
        self.assertEqual([line[3:] for line in built_in.group(1).splitlines()], list(module.BUILTIN_SECTIONS))

    def test_refresh_worktree_indexes_the_new_branch(self):
        content = (ROOT / 'skills/refresh-worktree/SKILL.md').read_text()
        script = '"$SKILL_REPO_ROOT/scripts/graphify-fresh.sh"'
        step8 = content.partition('## Step 8 — Switch branches')[2].partition('## Step 9')[0]
        switch = step8.index('git switch -c <new-branch> <base_sha>')
        ensure = step8.index(f'{script} --ensure "$(git rev-parse --show-toplevel)"')
        self.assertGreater(ensure, switch)
        output = content.partition('## Output format')[2]
        self.assertIn('graph_status=', output)
        self.assertIn('awaits stale-lock recovery', step8)
        self.assertIn('the repository does not use Graphify, or the CLI or python3 is missing', step8)

    def test_no_retired_command_files_or_client_split_remain(self):
        self.assertFalse((ROOT / 'commands').exists())
        for path in (ROOT / 'workflows').glob('*.json'):
            for block in json.loads(path.read_text())['blocks']:
                self.assertEqual(set(block), {'shared'}, path)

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
            command = root / 'commands/example.md'
            skill = root / 'skills/example/SKILL.md'
            command.write_text('original')
            skill.write_text('original')
            manifest = root / '.workflow-generated.json'
            manifest.write_text(json.dumps({'commands/example.md': digest('original'), 'skills/example/SKILL.md': digest('original')}))
            original_write = Path.write_text

            def failing_write(path, *args, **kwargs):
                if path == manifest:
                    raise PermissionError('read-only')
                return original_write(path, *args, **kwargs)
            with patch.object(Path, 'write_text', failing_write):
                with self.assertRaises(OSError):
                    module.render(root, True)
            self.assertEqual(command.read_text(), 'original')
            self.assertEqual(skill.read_text(), 'original')
            self.assertEqual(manifest.read_text(), json.dumps({'commands/example.md': digest('original'), 'skills/example/SKILL.md': digest('original')}))

    def test_invalid_output_does_not_remove_retired_command(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'commands').mkdir()
            (root / 'skills/example/SKILL.md').mkdir(parents=True)
            (root / 'commands/example.md').write_text('original')
            (root / '.workflow-generated.json').write_text(json.dumps({'commands/example.md': digest('original')}))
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
            self.assertTrue((root / 'skills/example/SKILL.md').exists())

    def test_migrates_verified_commands_and_detects_drift(self):
        with tempfile.TemporaryDirectory(prefix='workflow project ') as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'commands').mkdir()
            (root / 'skills/example').mkdir(parents=True)
            (root / 'workflows/example.json').write_text(json.dumps({'blocks': [
                {'shared': 'common\n'}, {'shared': 'skill\n'}
            ]}))
            (root / 'commands/example.md').write_text('common\nclaude\n')
            (root / '.workflow-generated.json').write_text(json.dumps({'commands/example.md': digest('common\nclaude\n')}))

            def run(*args):
                return subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), *args], capture_output=True, text=True)
            self.assertNotEqual(run().returncode, 0)
            self.assertEqual(run('--apply').returncode, 0)
            self.assertEqual(list((root / 'commands').iterdir()), [])
            self.assertEqual((root / 'skills/example/SKILL.md').read_text(), 'common\nskill\n')
            self.assertEqual(run().returncode, 0)
            (root / 'skills/example/SKILL.md').write_text('changed')
            self.assertNotEqual(run().returncode, 0)
            self.assertNotEqual(run('--apply').returncode, 0)
            self.assertEqual((root / 'skills/example/SKILL.md').read_text(), 'changed')
            (root / 'skills/example/SKILL.md').write_text('common\nskill\n')
            self.assertEqual(run().returncode, 0)

    def test_edited_or_unknown_command_files_are_rejected_before_writing(self):
        cases = {
            'edited': ('commands/example.md', 'edited', digest('original')),
            'unknown': ('commands/other.md', 'content', None),
        }
        for name, (path, content, expected) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'workflows').mkdir()
                (root / 'commands').mkdir()
                (root / 'workflows/example.json').write_text(json.dumps({'blocks': [{'shared': 'new'}]}))
                (root / 'commands/example.md').write_text('original')
                (root / path).write_text(content)
                if expected is not None:
                    (root / '.workflow-generated.json').write_text(json.dumps({'commands/example.md': expected}))
                result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), '--apply'], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue((root / path).exists())
                self.assertFalse((root / 'skills/example/SKILL.md').exists())

    def test_symlinked_command_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'commands').mkdir()
            (root / 'workflows/example.json').write_text(json.dumps({'blocks': [{'shared': 'new'}]}))
            target = root / 'outside.md'
            target.write_text('original')
            (root / 'commands/example.md').symlink_to(target)
            (root / '.workflow-generated.json').write_text(json.dumps({'commands/example.md': digest('original')}))
            result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), '--apply'], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue((root / 'commands/example.md').is_symlink())
            self.assertEqual(target.read_text(), 'original')

    def test_invalid_source_does_not_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'workflows').mkdir()
            (root / 'workflows/example.json').write_text('{"blocks": [{"claude": "x", "codex": "y"}]}')
            result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), '--apply'], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / 'skills').exists())


if __name__ == '__main__':
    unittest.main()
