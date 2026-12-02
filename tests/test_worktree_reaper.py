import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest

from test_clean_repos import FAKE_GH, bash_major, git

REAPER = Path(__file__).resolve().parents[1] / 'scripts' / 'worktree-reaper.sh'


@unittest.skipIf(bash_major() < 4, 'clean-repos.sh needs Bash 4+ (mapfile)')
class WorktreeReaperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.repo = base / 'git' / 'repo'
        self.origin = base / 'origin.git'
        self.bin = base / 'bin'
        self.repo.parent.mkdir()
        self.bin.mkdir()
        gh = self.bin / 'gh'
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'GH_OPEN_BRANCHES': ''}
        git(base, 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        git(base, 'clone', '-q', str(self.origin), str(self.repo))
        git(self.repo, 'checkout', '-q', '-b', 'main')
        (self.repo / 'README.md').write_text('hello\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'initial')
        git(self.repo, 'push', '-q', '-u', 'origin', 'main')
        self.procs = []
        self.addCleanup(self.stop_processes)

    def stop_processes(self):
        markers = self.repo / '.git' / 'agent-worktree-reaper'
        pids = [int(p.read_text()) for p in markers.glob('*/pid')] if markers.exists() else []
        for pid in pids:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for proc in self.procs:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()

    def add_worktree(self, branch, merged):
        path = self.repo / '.claude' / 'worktrees' / branch.replace('/', '-')
        git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(path), 'main')
        (path / 'work.txt').write_text(f'{branch}\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', f'work on {branch}')
        git(self.repo, 'push', '-q', 'origin', branch)
        if merged:
            git(self.repo, 'merge', '-q', '--ff-only', branch)
            git(self.repo, 'push', '-q', 'origin', 'main')
        return path

    def ensure(self, path, *args):
        result = subprocess.run(['bash', str(REAPER), 'ensure', str(path), *args],
                                env=self.env, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def started(self, path, *args):
        line = self.ensure(path, *args)
        self.assertTrue(line.startswith('reaper=started marker='), line)
        return Path(line.split('marker=', 1)[1])

    def wait_for(self, condition, what, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if condition():
                return
            time.sleep(0.2)
        self.fail(f'timed out waiting for {what}')

    def log_has(self, marker, text):
        log = marker / 'log'
        return log.exists() and text in log.read_text()

    def test_ensure_rejects_invalid_targets(self):
        self.assertEqual(self.ensure(self.repo), 'reaper=failed reason=main-checkout')
        self.assertEqual(self.ensure('relative/path'), 'reaper=failed reason=path-not-absolute')
        path = self.add_worktree('feature/a', merged=False)
        self.assertEqual(self.ensure(path, '--interval', '0'), 'reaper=failed reason=invalid-interval')

    def test_ensure_is_idempotent_and_runner_argv_omits_path(self):
        path = self.add_worktree('feature/open', merged=False)
        marker = self.started(path, '--interval', '3600')
        self.assertEqual(self.ensure(path, '--interval', '3600'), f'reaper=already-running marker={marker}')
        self.wait_for(lambda: self.log_has(marker, 'kept reason=unmerged-worktree'), 'unmerged kept')
        pid = (marker / 'pid').read_text().strip()
        argv = subprocess.run(['ps', '-ww', '-o', 'command=', '-p', pid], text=True, capture_output=True).stdout
        self.assertIn('worktree-reaper.sh run', argv)
        self.assertNotIn(str(path), argv)
        self.assertEqual(os.getpgid(int(pid)), int(pid))
        self.assertTrue(path.exists())

    def test_runner_waits_for_the_agent_then_removes_the_worktree(self):
        path = self.add_worktree('feature/done', merged=True)
        stub = self.bin / 'claude'
        stub.write_text('#!/usr/bin/env bash\nsleep 300; true\n')
        stub.chmod(0o755)
        agent = subprocess.Popen([str(stub)], cwd=path, start_new_session=True)
        self.procs.append(agent)
        time.sleep(0.3)
        marker = self.started(path, '--interval', '1')
        self.wait_for(lambda: self.log_has(marker, 'kept reason=agent-session'), 'agent-session kept')
        self.assertTrue(path.exists())
        os.killpg(agent.pid, signal.SIGKILL)
        agent.wait()
        self.wait_for(lambda: not path.exists() and not marker.exists(), 'worktree removal')
        self.assertFalse(git(self.repo, 'branch', '--list', 'feature/done').strip())
        self.assertFalse(git(self.repo, 'ls-remote', '--heads', 'origin', 'feature/done').strip())

    def test_reaper_finds_a_worktree_listed_before_others(self):
        path = self.add_worktree('feature/a-target', merged=False)
        self.add_worktree('feature/b-other', merged=False)
        # `| grep -q` membership checks under pipefail only matched the last listed worktree.
        listed = [line[len('worktree '):] for line in git(self.repo, 'worktree', 'list', '--porcelain').splitlines()
                  if line.startswith('worktree ')]
        self.assertNotEqual(listed[-1], str(path))
        marker = self.started(path, '--interval', '1')
        self.wait_for(lambda: self.log_has(marker, 'kept reason=unmerged-worktree'), 'unmerged kept')
        self.add_worktree('feature/c-later', merged=False)
        self.wait_for(lambda: marker.exists() and (marker / 'log').read_text().count('kept reason=') >= 3,
                      'runner still checking after a later worktree')
        self.assertFalse(self.log_has(marker, 'done reason=gone'))

    def test_runner_gives_up_after_the_deadline(self):
        path = self.add_worktree('feature/open', merged=False)
        marker = self.started(path, '--max-days', '0')
        self.wait_for(lambda: (marker / 'gave-up').exists(), 'gave-up')
        self.assertEqual((marker / 'gave-up').read_text().strip(), 'unmerged-worktree')
        self.wait_for(lambda: self.log_has(marker, 'gave-up reason=unmerged-worktree'), 'gave-up log')
        self.assertTrue(path.exists())
        line = self.ensure(path, '--interval', '3600')
        self.assertTrue(line.startswith('reaper=started'), line)
        self.assertFalse((marker / 'gave-up').exists())

    def test_runner_stops_when_the_worktree_is_removed_by_hand(self):
        path = self.add_worktree('feature/open', merged=False)
        marker = self.started(path, '--interval', '1')
        self.wait_for(lambda: self.log_has(marker, 'kept reason=unmerged-worktree'), 'unmerged kept')
        git(self.repo, 'worktree', 'remove', '--force', str(path))
        self.wait_for(lambda: not marker.exists(), 'marker removal')
        self.assertTrue(git(self.repo, 'branch', '--list', 'feature/open').strip())


if __name__ == '__main__':
    unittest.main()
