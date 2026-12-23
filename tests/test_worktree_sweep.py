import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

from test_clean_repos import FAKE_GH, bash_major, git

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'worktree-sweep.sh'


@unittest.skipIf(bash_major() < 4, 'worktree-sweep.sh runs clean-repos.sh, which needs Bash 4+')
class WorktreeSweepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'git'
        self.repo = self.root / 'repo'
        self.origin = self.base / 'origin.git'
        self.bin = self.base / 'bin'
        self.root.mkdir()
        self.bin.mkdir()
        self.stub('gh', FAKE_GH)
        git(self.base, 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        git(self.base, 'clone', '-q', str(self.origin), str(self.repo))
        git(self.repo, 'checkout', '-q', '-b', 'main')
        (self.repo / '.git' / 'info').mkdir(exist_ok=True)
        (self.repo / '.git' / 'info' / 'exclude').write_text('.claude/\n.codex/\n.agent-tmp/\n')
        (self.repo / 'README.md').write_text('hello\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'initial')
        git(self.repo, 'push', '-q', '-u', 'origin', 'main')
        self.procs = []
        self.addCleanup(self.stop_processes)

    def stop_processes(self):
        for proc in self.procs:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()

    def stub(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)
        return path

    def start(self, *args, cwd):
        proc = subprocess.Popen(args, cwd=cwd, start_new_session=True)
        self.procs.append(proc)
        time.sleep(0.3)
        return proc

    def merged_worktree(self, relative, branch='feat/x'):
        path = self.repo / relative
        git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(path), 'main')
        (path / 'work.txt').write_text(f'{branch}\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', 'work')
        git(self.repo, 'merge', '-q', '--ff-only', branch)
        git(self.repo, 'push', '-q', 'origin', 'main')
        return path

    def sweep(self, *args, min_idle='0', extra_env=None):
        result = subprocess.run(
            [shutil.which('bash'), str(SCRIPT), '--git-root', str(self.root), '--min-idle-minutes', min_idle, *args],
            cwd=self.base, text=True, capture_output=True,
            env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', **(extra_env or {})})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def branch_exists(self, branch):
        return bool(git(self.repo, 'branch', '--list', branch).strip())

    def mark_managed(self, path, content='v1\n'):
        git_dir = git(path, 'rev-parse', '--absolute-git-dir').strip()
        Path(git_dir, 'agent-config-managed').write_text(content)

    def assert_swept(self, relative, managed=False):
        path = self.merged_worktree(relative)
        if managed:
            self.mark_managed(path)
        output = self.sweep()
        self.assertIn(f'removed-worktree={path}', output)
        self.assertNotIn('summary:', output)
        self.assertFalse(path.exists())
        self.assertFalse(self.branch_exists('feat/x'))

    def test_removes_a_merged_managed_worktree(self):
        self.assert_swept('.worktrees/feat-x', managed=True)

    def test_keeps_manual_or_unrecognised_worktrees_in_worktrees_directory(self):
        manual = self.merged_worktree('.worktrees/manual')
        unknown = self.merged_worktree('.worktrees/unknown', branch='feat/y')
        self.mark_managed(unknown, content='v2\n')
        output = self.sweep()
        self.assertNotIn('removed-worktree=', output)
        self.assertIn(f'keep-worktree={manual} branch=feat/x reason=managed-marker-missing', output)
        self.assertIn(f'skip-worktree={unknown} reason=managed-marker-invalid', output)
        self.assertTrue(manual.exists())
        self.assertTrue(unknown.exists())

    def merged_pr(self, path, branch='feat/x'):
        head = git(path, 'rev-parse', 'HEAD').strip()
        return {'GH_MERGED_PRS': f'{branch}\x1f{head}\x1f{head}\x1f1\x1ffeat: work'}

    def test_removes_an_unmarked_worktree_whose_merged_pull_request_matches_its_head(self):
        path = self.merged_worktree('.worktrees/manual')
        output = self.sweep(extra_env=self.merged_pr(path))
        self.assertIn(f'removed-worktree={path}', output)
        self.assertFalse(path.exists())
        self.assertFalse(self.branch_exists('feat/x'))

    def test_keeps_an_unmarked_worktree_whose_branch_moved_past_the_merged_head(self):
        path = self.merged_worktree('.worktrees/manual')
        env = self.merged_pr(path)
        git(path, 'commit', '-q', '--allow-empty', '-m', 'more')
        output = self.sweep(extra_env=env)
        self.assertIn(f'keep-worktree={path} branch=feat/x reason=managed-marker-missing', output)
        self.assertNotIn('removed-worktree=', output)
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feat/x'))

    def test_keeps_a_detached_unmarked_worktree(self):
        path = self.merged_worktree('.worktrees/manual')
        env = self.merged_pr(path)
        git(path, 'checkout', '-q', '--detach')
        output = self.sweep(extra_env=env)
        self.assertRegex(output, f'keep-worktree={re.escape(str(path))} .*reason=managed-marker-missing')
        self.assertTrue(path.exists())

    def test_keeps_an_invalid_marker_despite_a_matching_merged_pull_request(self):
        path = self.merged_worktree('.worktrees/unknown')
        self.mark_managed(path, content='v2\n')
        output = self.sweep(extra_env=self.merged_pr(path))
        self.assertIn(f'skip-worktree={path} reason=managed-marker-invalid', output)
        self.assertTrue(path.exists())

    def test_keeps_trunk_recaps_of_a_kept_unmarked_trunk_worktree(self):
        git(self.repo, 'checkout', '-q', '-b', 'feat/a')
        path = self.repo / '.worktrees/main'
        git(self.repo, 'worktree', 'add', '-q', str(path), 'main')
        recap = self.repo / '.git/agent-handoff-repo-main.md'
        recap.write_text('recap\n')
        os.utime(recap, (0, 0))
        output = self.sweep()
        self.assertIn(f'keep-worktree={path} branch=main reason=managed-marker-missing', output)
        self.assertTrue(recap.exists())

    def test_keeps_the_branch_an_unmarked_worktree_leaves_during_the_sweep(self):
        path = self.merged_worktree('.worktrees/manual')
        self.stub('gh', FAKE_GH.replace(
            'case "$1 $2" in', f'[[ "$*" != *"--state merged"* ]] || git -C "{path}" checkout -q --detach\ncase "$1 $2" in'))
        self.sweep()
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feat/x'))

    def test_squash_merged_managed_worktree_with_ignored_dependencies_is_removed(self):
        path = self.repo / '.worktrees/feat-x'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feat/x', str(path), 'main')
        for name in ('a.txt', 'b.txt'):
            (path / name).write_text(f'{name}\n')
            git(path, 'add', '.')
            git(path, 'commit', '-q', '-m', name)
        tip = git(path, 'rev-parse', 'HEAD').strip()
        self.mark_managed(path)
        Path(self.repo, '.git/info/exclude').write_text(
            '.claude/\n.codex/\n.agent-tmp/\nnode_modules/\n.next/\n', encoding='utf-8')
        (path / 'node_modules/pkg').mkdir(parents=True)
        (path / 'node_modules/pkg/index.js').write_text('module.exports = 1\n')
        (path / '.next').mkdir()
        (path / '.next/build.txt').write_text('built\n')
        self.assertEqual(git(path, 'status', '--porcelain').strip(), '')
        git(self.repo, 'merge', '-q', '--squash', 'feat/x')
        git(self.repo, 'commit', '-q', '-m', 'feat: squash feat/x (#346)')
        git(self.repo, 'push', '-q', 'origin', 'main')
        merge = git(self.repo, 'rev-parse', 'HEAD').strip()
        output = self.sweep(extra_env={'GH_MERGED_PRS': f'feat/x\x1f{tip}\x1f{merge}\x1f346\x1ffeat: squash feat/x'})
        self.assertIn(f'removed-worktree={path}', output)
        self.assertIn('deleted-local=feat/x reason=squash-merged-verified', output)
        self.assertFalse(path.exists())
        self.assertFalse(self.branch_exists('feat/x'))

    def test_leaves_worktrees_outside_the_agent_directories(self):
        inside = self.merged_worktree('.worktrees/feat-x')
        self.mark_managed(inside)
        claude = self.merged_worktree('.claude/worktrees/feat-c', branch='feat/c')
        codex = self.merged_worktree('.codex/worktrees/feat-d', branch='feat/d')
        elsewhere = self.merged_worktree('.agent-tmp/wt', branch='feat/y')
        sibling = self.merged_worktree('../repo-wt', branch='feat/z')
        self.sweep()
        self.assertFalse(inside.exists())
        for path in (claude, codex, elsewhere, sibling):
            self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feat/y'))
        self.assertTrue(self.branch_exists('feat/z'))

    def test_recently_active_worktree_is_kept_and_logged(self):
        path = self.merged_worktree('.worktrees/feat-x')
        self.mark_managed(path)
        output = self.sweep(min_idle='60')
        self.assertIn(f'keep-worktree={path} branch=feat/x reason=recent', output)
        self.assertTrue(path.exists())

    def test_unmerged_worktree_is_kept_silently(self):
        path = self.repo / '.worktrees/feat-wip'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feat/wip', str(path), 'main')
        self.mark_managed(path)
        (path / 'work.txt').write_text('wip\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', 'wip')
        self.assertEqual(self.sweep(), '')
        self.assertTrue(path.exists())

    def test_worktree_of_a_running_agent_is_kept(self):
        path = self.merged_worktree('.worktrees/feat-x')
        self.mark_managed(path)
        agent = self.start(str(self.stub('claude', '#!/usr/bin/env bash\nsleep 300; true\n')), cwd=path)
        output = self.sweep()
        self.assertRegex(output, f'keep-worktree={re.escape(str(path))} branch=feat/x reason=agent-session')
        self.assertIsNone(agent.poll())
        self.assertTrue(path.exists())

    def test_repository_without_agent_worktrees_is_not_fetched(self):
        git(self.repo, 'remote', 'set-url', 'origin', str(self.base / 'missing.git'))
        self.assertEqual(self.sweep(), '')

    def test_legacy_runners_are_stopped_and_their_markers_removed(self):
        runner = self.start('sleep', '300', cwd=self.base)
        legacy = self.repo / '.git' / 'agent-worktree-reaper'
        marker = legacy / 'key'
        marker.mkdir(parents=True)
        (marker / 'pid').write_text(f'{runner.pid}\n')
        (marker / 'lstart').write_text(subprocess.run(
            ['ps', '-o', 'lstart=', '-p', str(runner.pid)], text=True, capture_output=True,
            env={**os.environ, 'LC_ALL': 'C'}).stdout)
        output = self.sweep()
        self.assertIn(f'legacy-reaper-removed={legacy}', output)
        self.assertIsNotNone(runner.wait(timeout=10))
        self.assertFalse(legacy.exists())

    def test_oversized_log_is_truncated(self):
        log = self.base / 'sweep.log'
        log.write_text('x' * (1048576 + 1))
        self.assertIn('log-truncated', self.sweep('--log', str(log)))
        self.assertEqual(log.stat().st_size, 0)

    def test_missing_arguments_are_rejected(self):
        for args in ([], ['--git-root', str(self.root)], ['--min-idle-minutes', '0']):
            result = subprocess.run([shutil.which('bash'), str(SCRIPT), *args], text=True, capture_output=True)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn('usage:', result.stderr)


if __name__ == '__main__':
    unittest.main()
