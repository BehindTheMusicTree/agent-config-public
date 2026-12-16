import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WRITER = ROOT / 'scripts/write-pi-handoff.py'
META = 'agent-config-launch-v1: '
INSTRUCTION = "Reprends depuis le récap d'hier."
GIT = ['-c', 'user.name=test', '-c', 'user.email=test@example.invalid']


class WritePiHandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='write pi handoff ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.repo = self.root / "repo a'b"
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'feature/271-x')
        self.git('commit', '-q', '--allow-empty', '-m', 'init')

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), *GIT, *args], check=True, capture_output=True)

    def write(self, recap, *, task='271', dir=None, thinking='xhigh', extra=()):
        argv = [sys.executable, str(WRITER), '--dir', str(dir or self.repo), '--task', task,
                '--provider', 'anthropic', '--model', 'claude-haiku-5-5', '--instruction', INSTRUCTION, *extra]
        if thinking is not None:
            argv += ['--thinking', thinking]
        return subprocess.run(argv, input=recap, capture_output=True, text=True,
                              env={**os.environ, 'HOME': str(self.home)})

    def recap(self, task='271', body='Body without any command.\n'):
        return f'# Handoff \u2014 agent-config-public, task: {task}\n{body}'

    def store(self):
        dirs = list((self.home / '.local/share/agent-config/repos').iterdir())
        self.assertEqual(len(dirs), 1)
        return dirs[0]

    def test_writes_the_branch_path_with_metadata_and_a_round_trip_command(self):
        result = self.write(self.recap())
        self.assertEqual(result.returncode, 0, result.stderr)
        written, command = result.stdout.splitlines()
        path = Path(written.removeprefix('written: '))
        self.assertEqual(path.parent, self.store())
        self.assertEqual(path.name, 'agent-handoff-repo-a-b-feature-271-x.md')
        lines = path.read_text().splitlines()
        self.assertTrue(lines[0].endswith('task: 271'))
        metadata = json.loads(lines[1].removeprefix(META))
        self.assertEqual(metadata, {'client': 'pi', 'dir': str(self.repo), 'provider': 'anthropic',
                                    'model': 'claude-haiku-5-5', 'thinking': 'xhigh',
                                    'recapPath': str(path), 'instruction': INSTRUCTION})
        argv = shlex.split(command.split(' && ', 1)[1])
        self.assertEqual(argv, ['pi', '--provider', 'anthropic', '--model', 'claude-haiku-5-5', '--thinking', 'xhigh',
                                '@' + str(path), INSTRUCTION])
        self.assertEqual(shlex.split(command)[:2], ['cd', str(self.repo)])

    def test_phase_is_recorded_and_printed_as_the_agent_config_phase_flag(self):
        result = self.write(self.recap(), extra=['--phase', 'plan-complex'])
        self.assertEqual(result.returncode, 0, result.stderr)
        written, command = result.stdout.splitlines()
        path = Path(written.removeprefix('written: '))
        metadata = json.loads(path.read_text().splitlines()[1].removeprefix(META))
        self.assertEqual(metadata['phase'], 'plan-complex')
        argv = shlex.split(command.split(' && ', 1)[1])
        self.assertEqual(argv, ['pi', '--provider', 'anthropic', '--model', 'claude-haiku-5-5', '--thinking', 'xhigh',
                                '--agent-config-phase', 'plan-complex', '@' + str(path), INSTRUCTION])

    def test_pr_bump_release_phase_is_accepted_by_the_writer(self):
        result = self.write(self.recap(), extra=['--phase', 'pr-bump-release'])
        self.assertEqual(result.returncode, 0, result.stderr)
        written, command = result.stdout.splitlines()
        path = Path(written.removeprefix('written: '))
        metadata = json.loads(path.read_text().splitlines()[1].removeprefix(META))
        self.assertEqual(metadata['phase'], 'pr-bump-release')
        self.assertIn('--agent-config-phase pr-bump-release', command)

    def test_placeholder_is_replaced_by_the_written_path(self):
        result = self.write(self.recap(body='Resume with `__RECAP_PATH__`.\n'))
        path = Path(result.stdout.splitlines()[0].removeprefix('written: '))
        self.assertIn(f'Resume with `{path}`.', path.read_text())

    def test_integration_branch_goes_to_the_task_path(self):
        self.git('switch', '-q', '-c', 'main')
        result = self.write(self.recap())
        self.assertTrue(result.stdout.startswith('written: '), result.stderr)
        self.assertTrue(result.stdout.splitlines()[0].endswith('.task-271.md'))

    def test_detached_head_goes_to_the_task_path(self):
        self.git('switch', '-q', '--detach')
        result = self.write(self.recap())
        self.assertIn('.task-271.md', result.stdout)
        self.assertIn('detached-', result.stdout)

    def test_branch_path_held_by_another_task_is_diverted(self):
        first = self.write(self.recap(task='100'), task='100')
        second = self.write(self.recap(task='271'))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertTrue(second.stdout.splitlines()[0].endswith('.task-271.md'))
        self.assertTrue(first.stdout.splitlines()[0].endswith('agent-handoff-repo-a-b-feature-271-x.md'))

    def test_same_task_replaces_its_own_recap(self):
        self.write(self.recap(body='old\n'))
        result = self.write(self.recap(body='new\n'))
        path = Path(result.stdout.splitlines()[0].removeprefix('written: '))
        self.assertIn('new', path.read_text())
        self.assertNotIn('\nold\n', path.read_text())

    def test_invalid_input_fails_and_keeps_the_previous_bytes(self):
        first = self.write(self.recap(body='kept\n'))
        path = Path(first.stdout.splitlines()[0].removeprefix('written: '))
        before = path.read_bytes()
        cases = [
            ('relative dir', self.recap(), dict(dir='relative/dir')),
            ('unknown thinking', self.recap(), dict(thinking='turbo')),
            ('unknown phase', self.recap(), dict(extra=['--phase', 'review'])),
            ('bad task slug', self.recap(), dict(task='Bad Task!')),
            ('multi-line instruction', self.recap(), dict(extra=['--instruction', 'two\nlines'])),
            ('no task on first line', 'no task line\n', dict()),
            ('reserved metadata in prose', self.recap(body=f'{META}{{}}\n'), dict()),
            ('other launch-prefixed line in prose', self.recap(body='agent-config-launch-v2: x\n'), dict()),
        ]
        for name, recap, options in cases:
            with self.subTest(name):
                result = self.write(recap, **options)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn('write-pi-handoff:', result.stderr)
                self.assertEqual(path.read_bytes(), before)

    def test_placeholder_in_the_instruction_stays_literal_in_record_and_command(self):
        result = self.write(self.recap(), extra=['--instruction', 'read __RECAP_PATH__ first'])
        self.assertEqual(result.returncode, 0, result.stderr)
        written, command = result.stdout.splitlines()
        lines = Path(written.removeprefix('written: ')).read_text().splitlines()
        self.assertEqual(json.loads(lines[1].removeprefix(META))['instruction'], 'read __RECAP_PATH__ first')
        self.assertEqual(shlex.split(command)[-1], 'read __RECAP_PATH__ first')

    def test_non_git_directory_fails_with_an_actionable_message(self):
        plain = self.root / 'plain'
        plain.mkdir()
        result = self.write(self.recap(), dir=plain)
        self.assertEqual(result.returncode, 1)
        self.assertIn('git', result.stderr)


if __name__ == '__main__':
    unittest.main()
