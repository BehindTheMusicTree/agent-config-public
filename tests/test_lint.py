import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

LINT = Path(__file__).resolve().parents[1] / 'scripts' / 'lint.sh'


class LintInterpreterTests(unittest.TestCase):
    def run_lint(self, with_venv, mode='unittest'):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            (root / 'scripts').mkdir(parents=True)
            (root / 'tests').mkdir()
            shutil.copy(LINT, root / 'scripts' / 'lint.sh')
            stubs = Path(directory) / 'bin'
            stubs.mkdir()
            calls = Path(directory) / 'calls'
            interpreters = {'python3': stubs / 'python3'}
            if with_venv:
                interpreters['venv'] = root / '.venv' / 'bin' / 'python'
            for label, path in interpreters.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f'#!/bin/sh\necho "{label} $*" >> "{calls}"\n')
                path.chmod(path.stat().st_mode | stat.S_IXUSR)
            env = {**os.environ, 'PATH': f'{stubs}:/usr/bin:/bin:/usr/sbin:/sbin'}
            subprocess.run(['bash', str(root / 'scripts' / 'lint.sh'), mode],
                           cwd=root, env=env, text=True, capture_output=True, check=True)
            return calls.read_text().splitlines() if calls.exists() else []

    def test_static_checks_linux_and_macos(self):
        calls = self.run_lint(with_venv=False, mode='static')
        self.assertIn('python3 -m mypy --platform linux', calls)
        self.assertIn('python3 -m mypy --platform darwin', calls)

    def test_uses_worktree_venv_when_present(self):
        self.assertEqual(self.run_lint(with_venv=True),
                         ['venv -m unittest discover -s tests -v'])

    def test_falls_back_to_python3_without_venv(self):
        self.assertEqual(self.run_lint(with_venv=False),
                         ['python3 -m unittest discover -s tests -v'])


if __name__ == '__main__':
    unittest.main()
