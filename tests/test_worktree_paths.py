import os
import re
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'


def run(*args, cwd, env=None):
    result = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f'{args}: {result.stdout}\n{result.stderr}')
    return result.stdout


LISTENER = ('import socket, time; s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(); '
            'print(s.getsockname()[1], flush=True); time.sleep(120)')


@unittest.skipUnless(shutil.which('lsof'), 'needs lsof')
class RefreshPrecheckServerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()

    def listen(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen([sys.executable, '-c', LISTENER], cwd=directory,
                                stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.addCleanup(proc.stdout.close)
        return proc, proc.stdout.readline().strip()

    def precheck(self, worktree, *args, env=None):
        return run(str(SCRIPTS / 'refresh-worktree-precheck.sh'), *args, cwd=worktree, env=env)

    def assert_only_own_servers_match(self, name, env=None, cwd=None, sibling_name=None):
        worktree = self.base / name
        own = [self.listen(worktree), self.listen(worktree / 'app')]
        sibling, sibling_port = self.listen(self.base / (sibling_name or f'{name}b'))
        run('git', 'init', '-q', '-b', 'main', cwd=worktree)
        run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
            'commit', '-q', '--allow-empty', '-m', 'initial', cwd=worktree)
        run('git', 'update-ref', 'refs/remotes/origin/main', 'HEAD', cwd=worktree)
        cwd = cwd or worktree
        for _, port in own:
            self.assertIn('status=occupied-in-worktree\n',
                          self.precheck(cwd, 'check-port', port, env=env))
        self.assertIn('status=occupied-other\n',
                      self.precheck(cwd, 'check-port', sibling_port, env=env))
        output = self.precheck(cwd, 'precheck', env=env)
        self.assertRegex(output, r'(?m)^killed_pids=')
        killed = re.search(r'^killed_pids=(.*)$', output, re.M).group(1).split()
        self.assertCountEqual(killed, [str(proc.pid) for proc, _ in own])
        for proc, _ in own:
            proc.wait(timeout=10)
        self.assertIsNone(sibling.poll())

    def test_sibling_sharing_the_name_prefix_is_left_alone(self):
        self.assert_only_own_servers_match('feature-a')

    def test_non_ascii_worktree_under_c_locale(self):
        self.assert_only_own_servers_match('feature-é', env={**os.environ, 'LC_ALL': 'C'})

    def test_worktree_reached_through_a_symlink(self):
        link = self.base / 'link'
        link.symlink_to(self.base / 'feature-a')
        self.assert_only_own_servers_match('feature-a', env={**os.environ, 'PWD': str(link)}, cwd=link)

    def ps_shim(self, body):
        shim = self.base / 'shim' / 'ps'
        shim.parent.mkdir()
        shim.write_text(f'#!/usr/bin/env bash\n{body}\nexec {shutil.which("ps")} "$@"\n')
        shim.chmod(0o755)
        return {**os.environ, 'PATH': f'{shim.parent}{os.pathsep}{os.environ["PATH"]}'}

    def committed_worktree_with_server(self):
        worktree = self.base / 'feature-a'
        proc, _ = self.listen(worktree)
        run('git', 'init', '-q', '-b', 'main', cwd=worktree)
        run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
            'commit', '-q', '--allow-empty', '-m', 'initial', cwd=worktree)
        run('git', 'update-ref', 'refs/remotes/origin/main', 'HEAD', cwd=worktree)
        return worktree, proc

    def test_reused_pid_is_not_signalled(self):
        worktree, proc = self.committed_worktree_with_server()
        # The per-PID read reports another start time than the snapshot, as for a recycled PID.
        env = self.ps_shim(f'for arg; do [[ "$arg" != {proc.pid} ]] || {{ echo "Thu Jan  1 00:00:00 1970"; exit 0; }}; done')
        output = self.precheck(worktree, 'precheck', env=env)
        self.assertIn('killed_pids=none\n', output)
        self.assertIsNone(proc.poll())

    def test_unreadable_process_table_signals_nothing(self):
        worktree, proc = self.committed_worktree_with_server()
        output = self.precheck(worktree, 'precheck', env=self.ps_shim('exit 1'))
        self.assertIn('status=blocked reason=process-table-unavailable\n', output)
        self.assertNotIn('killed_pids=', output)
        self.assertIsNone(proc.poll())

    def test_caret_escape_collision_is_not_treated_as_an_exact_path(self):
        worktree = self.base / 'feature-^A'
        own = self.listen(worktree)
        sibling = self.listen(self.base / 'feature-\x01')
        run('git', 'init', '-q', '-b', 'main', cwd=worktree)
        run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
            'commit', '-q', '--allow-empty', '-m', 'initial', cwd=worktree)
        run('git', 'update-ref', 'refs/remotes/origin/main', 'HEAD', cwd=worktree)
        rendered_cwds = []
        for proc, port in (own, sibling):
            output = run('lsof', '-a', '-p', str(proc.pid), '-d', 'cwd', '-Fn', cwd=worktree)
            rendered_cwds.append(next(line[1:] for line in output.splitlines() if line.startswith('n')))
        self.assertEqual(rendered_cwds[0], rendered_cwds[1])
        for _, port in (own, sibling):
            self.assertIn('status=occupied-other\n', self.precheck(worktree, 'check-port', port))
        output = self.precheck(worktree, 'precheck')
        self.assertIn('killed_pids=none\n', output)
        self.assertIsNone(own[0].poll())
        self.assertIsNone(sibling[0].poll())


class WorktreePathsTests(unittest.TestCase):
    def test_creation_from_linked_worktree_and_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            root.mkdir()
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'initial', cwd=root)
            script = str(SCRIPTS / 'new-worktree-setup.sh')
            output = run(script, 'feature/one', 'main', cwd=root)
            self.assertIn(f'worktree_path={root.resolve()}/.worktrees/feature-one', output)
            self.assertNotIn('reaper=', output)
            linked = root / '.worktrees/feature-one'
            git_dir = run('git', 'rev-parse', '--absolute-git-dir', cwd=linked).strip()
            self.assertEqual(Path(git_dir, 'agent-config-managed').read_text(), 'v1\n')
            output = run(script, 'feature/two', 'main', cwd=linked)
            self.assertIn(f'worktree_path={root.resolve()}/.worktrees/feature-two', output)
            self.assertEqual(run('git', 'status', '--porcelain', cwd=root), '')
            output = run(script, 'feature/one', 'main', cwd=root)
            self.assertIn('status=blocked reason=worktree-path-exists', output)
            output = run(script, 'codex', 'feature/three', 'main', cwd=root)
            self.assertIn('status=blocked reason=legacy-client-argument', output)
            output = run(script, 'feature/three', 'main', 'extra', cwd=root)
            self.assertIn('status=blocked reason=too-many-arguments', output)
            self.assertFalse((root / '.worktrees/feature-three').exists())
            self.assertFalse((root / '.gitignore').exists())

    def test_documented_invocation_matches_script_arguments(self):
        repo = Path(__file__).resolve().parents[1]
        pattern = re.compile(r'new-worktree-setup\.sh\\?"? (.*)')
        for doc in ('skills/new-worktree/SKILL.md', 'skills/new-worktree-and-serve/SKILL.md'):
            line = next(l for l in (repo / doc).read_text().splitlines() if pattern.search(l))
            args = pattern.search(line).group(1)
            self.assertTrue(args.startswith('<branch-name>'), f'{doc}: {args}')

    def test_unknown_option_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            root.mkdir()
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), '--plan', 'x', 'b', cwd=root)
            self.assertIn('status=blocked reason=unknown-option:--plan', output)

    def test_setup_docs_lists_only_files_with_setup_heading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            root.mkdir()
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            (root / 'AGENTS.md').write_text('# Repo\n\nRun setup later.\n')
            run('git', 'add', '.', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '-m', 'initial', cwd=root)
            script = str(SCRIPTS / 'new-worktree-setup.sh')
            output = run(script, 'feature/none', 'main', cwd=root)
            self.assertIn('setup_docs=none', output)
            (root / 'AGENTS.md').write_text('# Repo\n\n## Setup\n\n- `pre-commit install`\n')
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '-am', 'setup', cwd=root)
            output = run(script, 'feature/some', 'main', cwd=root)
            self.assertIn('setup_docs=AGENTS.md\n', output)

    def test_scratch_excluded_when_local_config_overrides_global(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            root.mkdir()
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'initial', cwd=root)
            local_ignore = Path(directory) / 'local-ignore'
            local_ignore.write_text('')
            run('git', 'config', 'core.excludesFile', str(local_ignore), cwd=root)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'fix/scratch', 'main', cwd=root)
            self.assertIn('status=ok', output)
            linked = root / '.worktrees/fix-scratch'
            run('git', 'check-ignore', '-q', '.agent-tmp/probe', cwd=linked)
            self.assertEqual(local_ignore.read_text(), '')

    def test_conflicting_scratch_rule_cleans_up_new_worktree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            root.mkdir()
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            (root / '.gitignore').write_text('!.agent-tmp/\n')
            run('git', 'add', '.gitignore', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-qm', 'initial', cwd=root)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'fix/conflict', 'main', cwd=root)
            self.assertIn('status=blocked reason=.agent-tmp-not-ignored', output)
            self.assertFalse((root / '.worktrees/fix-conflict').exists())
            result = subprocess.run(['git', 'show-ref', '--verify', '--quiet', 'refs/heads/fix/conflict'], cwd=root)
            self.assertNotEqual(result.returncode, 0)

    def test_failing_post_checkout_hook_leaves_no_worktree_or_branch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            root.mkdir()
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'initial', cwd=root)
            hooks = Path(directory) / 'hooks'
            hooks.mkdir()
            hook = hooks / 'post-checkout'
            hook.write_text('#!/bin/sh\nexit 1\n')
            hook.chmod(0o755)
            run('git', 'config', 'core.hooksPath', str(hooks), cwd=root)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'feature/hook', 'main', cwd=root)
            self.assertEqual(output.splitlines()[-1], 'status=blocked reason=worktree-add-failed')
            self.assertFalse((root / '.worktrees/feature-hook').exists())
            self.assertNotEqual(subprocess.run(['git', 'show-ref', '--verify', '--quiet', 'refs/heads/feature/hook'],
                                               cwd=root).returncode, 0)
            worktrees = run('git', 'worktree', 'list', '--porcelain', cwd=root)
            self.assertEqual(worktrees.count('worktree '), 1)

    def test_existing_branch_blocks_without_touching_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            root.mkdir()
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'initial', cwd=root)
            run('git', 'branch', 'feature/existing', cwd=root)
            before = run('git', 'rev-parse', 'feature/existing', cwd=root)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'feature/existing', 'main', cwd=root)
            self.assertEqual(output.splitlines()[-1], 'status=blocked reason=branch-exists')
            self.assertFalse((root / '.worktrees/feature-existing').exists())
            self.assertEqual(run('git', 'rev-parse', 'feature/existing', cwd=root), before)

    def test_new_worktree_branches_from_fetched_origin_not_stale_tracking_ref(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            remote = base / 'remote.git'
            run('git', 'init', '-q', '--bare', '-b', 'main', str(remote), cwd=base)
            local = base / 'local'
            run('git', 'clone', '-q', str(remote), str(local), cwd=base)
            ident = ['-c', 'user.name=Test', '-c', 'user.email=test@example.com']
            run('git', *ident, 'commit', '-q', '--allow-empty', '-m', 'first', cwd=local)
            run('git', 'push', '-q', 'origin', 'HEAD:main', cwd=local)
            writer = base / 'writer'
            run('git', 'clone', '-q', str(remote), str(writer), cwd=base)
            run('git', *ident, 'commit', '-q', '--allow-empty', '-m', 'second', cwd=writer)
            run('git', 'push', '-q', 'origin', 'HEAD:main', cwd=writer)
            advanced = run('git', 'rev-parse', 'HEAD', cwd=writer).strip()
            stale = run('git', 'rev-parse', 'origin/main', cwd=local).strip()
            self.assertNotEqual(stale, advanced)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'fix/fresh', cwd=local)
            self.assertIn(f'base_sha={advanced}\n', output)
            self.assertIn('status=ok', output)
            worktree = local / '.worktrees/fix-fresh'
            self.assertEqual(run('git', 'rev-parse', 'HEAD', cwd=worktree).strip(), advanced)

    def test_new_worktree_blocks_when_origin_cannot_be_fetched(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            remote = base / 'remote.git'
            run('git', 'init', '-q', '--bare', '-b', 'main', str(remote), cwd=base)
            local = base / 'local'
            run('git', 'clone', '-q', str(remote), str(local), cwd=base)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'first', cwd=local)
            run('git', 'push', '-q', 'origin', 'HEAD:main', cwd=local)
            shutil.rmtree(remote)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'fix/offline', cwd=local)
            self.assertIn('status=blocked reason=fetch-failed', output)
            self.assertFalse((local / '.worktrees/fix-offline').exists())

    def test_refresh_precheck_reports_the_fast_forwarded_trunk_as_base(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            remote = base / 'remote.git'
            run('git', 'init', '-q', '--bare', '-b', 'main', str(remote), cwd=base)
            local = base / 'local'
            run('git', 'clone', '-q', str(remote), str(local), cwd=base)
            ident = ['-c', 'user.name=Test', '-c', 'user.email=test@example.com']
            run('git', *ident, 'commit', '-q', '--allow-empty', '-m', 'first', cwd=local)
            run('git', 'push', '-q', 'origin', 'HEAD:main', cwd=local)
            run('git', 'switch', '-q', '-c', 'feature/done', cwd=local)
            run('git', 'push', '-q', 'origin', 'feature/done', cwd=local)
            writer = base / 'writer'
            run('git', 'clone', '-q', str(remote), str(writer), cwd=base)
            run('git', *ident, 'commit', '-q', '--allow-empty', '-m', 'second', cwd=writer)
            run('git', 'push', '-q', 'origin', 'HEAD:main', cwd=writer)
            advanced = run('git', 'rev-parse', 'HEAD', cwd=writer).strip()
            output = run(str(SCRIPTS / 'refresh-worktree-precheck.sh'), 'precheck', cwd=local)
            self.assertIn('trunk_updated=true\n', output)
            self.assertIn(f'base_sha={advanced}\n', output)
            self.assertTrue(output.endswith('status=ok\n'))

    def test_github_flow_documentation_does_not_imply_gitflow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'initial', cwd=root)
            run('git', 'update-ref', 'refs/remotes/origin/main', 'HEAD', cwd=root)
            run('git', 'branch', 'release/0.13.0', cwd=root)
            run('git', 'update-ref', 'refs/remotes/origin/hotfix/old', 'HEAD', cwd=root)
            (root / 'CONTRIBUTING.md').write_text('GitHub Flow: No develop or long-lived release branches.\n')
            (root / 'AGENTS.md').write_text('Detect strict Gitflow vs GitHub flow.\n')
            output = run(str(SCRIPTS / 'detect-branch-model.sh'), cwd=root)
            self.assertEqual(output, 'flow=github\ntrunk=main\n')
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'feature/test', cwd=root)
            self.assertIn('flow=github\ntrunk=main\n', output)
            self.assertIn('base_ref=origin/main\n', output)
            self.assertIn('status=ok', output)
            linked = root / '.worktrees/feature-test'
            relative_script = os.path.relpath(SCRIPTS / 'new-worktree-setup.sh', linked.resolve())
            output = run(relative_script, 'feature/relative', cwd=linked)
            self.assertIn('status=ok', output)
            run('git', 'update-ref', 'refs/remotes/origin/develop', 'HEAD', cwd=root)
            self.assertEqual(run(str(SCRIPTS / 'detect-branch-model.sh'), cwd=root),
                             'flow=gitflow\ntrunk=develop\n')

    def test_branch_detection_default_and_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'initial', cwd=root)
            detector = str(SCRIPTS / 'detect-branch-model.sh')
            run('git', 'update-ref', 'refs/remotes/origin/main', 'HEAD', cwd=root)
            run('git', 'update-ref', 'refs/remotes/origin/master', 'HEAD', cwd=root)
            result = subprocess.run([detector], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('both exist', result.stderr)
            run('git', 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main', cwd=root)
            self.assertEqual(run(detector, cwd=root), 'flow=github\ntrunk=main\n')
            run('git', 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/master', cwd=root)
            self.assertEqual(run(detector, cwd=root), 'flow=github\ntrunk=master\n')
            run('git', 'config', 'gitflow.branch.develop', 'develop', cwd=root)
            result = subprocess.run([detector], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('origin/develop is missing', result.stderr)
            run('git', 'update-ref', 'refs/remotes/origin/develop', 'HEAD', cwd=root)
            self.assertEqual(run(detector, cwd=root), 'flow=gitflow\ntrunk=develop\n')

    def test_default_branch_name_is_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run('git', 'init', '-q', '-b', 'main', cwd=root)
            run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                'commit', '-q', '--allow-empty', '-m', 'initial', cwd=root)
            branch = 'main;touch${IFS}INJECTED'
            run('git', 'update-ref', f'refs/remotes/origin/{branch}', 'HEAD', cwd=root)
            run('git', 'symbolic-ref', 'refs/remotes/origin/HEAD', f'refs/remotes/origin/{branch}', cwd=root)
            output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'feature/safe', cwd=root)
            self.assertIn(f'base_ref=origin/{branch}\n', output)
            self.assertIn('status=ok', output)
            self.assertFalse((root / 'INJECTED').exists())

    def test_install_tool_detection_from_lockfiles(self):
        cases = [
            ({'uv.lock': '', 'pyproject.toml': '[project]\nname = "x"\n'}, 'uv', 'uv sync', 0),
            ({'uv.lock': '', 'pyproject.toml': '[project]\nname = "x"\n'}, 'uv', 'uv sync', 1),
            ({'bun.lock': '{}'}, 'bun', 'bun install', 0),
        ]
        for files, tool, command, code in cases:
            with self.subTest(tool=tool, code=code), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'repo'
                stubs = Path(directory) / 'bin'
                root.mkdir()
                stubs.mkdir()
                calls = Path(directory) / 'calls'
                stub = stubs / tool
                stub.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{calls}"\nexit {code}\n')
                stub.chmod(0o755)
                for name, content in files.items():
                    (root / name).write_text(content)
                run('git', 'init', '-q', '-b', 'main', cwd=root)
                run('git', 'add', '.', cwd=root)
                run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                    'commit', '-q', '-m', 'initial', cwd=root)
                env = {**os.environ, 'PATH': f'{stubs}:{os.environ["PATH"]}'}
                output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'feature/x', 'main',
                             cwd=root, env=env)
                status = 'fail' if code else 'ok'
                self.assertIn(f'install_tool={tool}\ninstall_status={status}\n', output)
                self.assertEqual(calls.read_text(), f'{command}\n')
                self.assertFalse((root / '.worktrees/feature-x/.venv').exists())

    def test_pyproject_venv_interpreter_and_install_failure(self):
        for scenario in ('uv', 'missing_pin', 'dev_failure', 'quoted_dev', 'quoted_table'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'repo'
                stubs = Path(directory) / 'bin'
                root.mkdir()
                stubs.mkdir()
                calls = Path(directory) / 'calls'
                (stubs / 'bash').symlink_to(shutil.which('bash'))
                (root / 'pyproject.toml').write_text(
                    '[project]\nname = "x"\n'
                    + ('[project . "optional-dependencies"]\n' if scenario == 'quoted_table'
                       else '[project.optional-dependencies]\n')
                    + ('"dev"' if scenario == 'quoted_dev' else 'dev') + ' = []\n'
                )
                (root / '.python-version').write_text('3.12\n')
                run('git', 'init', '-q', '-b', 'main', cwd=root)
                run('git', 'add', '.', cwd=root)
                run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                    'commit', '-q', '-m', 'initial', cwd=root)
                python_stub = stubs / 'python3'
                python_stub.write_text(f'#!/bin/sh\necho python3 >> "{calls}"\nexit 1\n')
                python_stub.chmod(0o755)
                if scenario != 'missing_pin':
                    uv = stubs / 'uv'
                    uv.write_text(
                        f'#!/bin/sh\necho "uv $*" >> "{calls}"\nmkdir -p .venv/bin\n'
                        f"printf '#!/bin/sh\\nif [ \"$1\" = --version ]; then echo Python 3.12.13; exit 0; fi\\n"
                        f"echo \"pip $*\" >> \"{calls}\"\\nexit {1 if scenario == 'dev_failure' else 0}\\n' > .venv/bin/python\n"
                        'chmod +x .venv/bin/python\n'
                    )
                    uv.chmod(0o755)
                env = {**os.environ, 'PATH': f'{stubs}:/usr/bin:/bin:/usr/sbin:/sbin'}
                output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'feature/x', 'main',
                             cwd=root, env=env)
                self.assertIn('install_tool=venv\n', output)
                if scenario == 'missing_pin':
                    self.assertIn('install_status=fail\n', output)
                    self.assertFalse(calls.exists())
                    log = Path(next(line.split('=', 1)[1] for line in output.splitlines()
                                    if line.startswith('install_log=')))
                    self.assertIn('python3.12', log.read_text())
                else:
                    self.assertIn('install_python=Python 3.12.13\n', output)
                    self.assertIn(f'install_status={"fail" if scenario == "dev_failure" else "ok"}\n', output)
                    self.assertEqual(calls.read_text().splitlines(),
                                     ['uv venv --seed .venv', 'pip -m pip install -e .[dev]'])

    def test_requirements_venv_installs_every_requirements_file(self):
        for files, expected in (
            ({'requirements-dev.txt': ''}, 'install -r requirements-dev.txt'),
            ({'requirements.txt': '', 'requirements-dev.txt': ''},
             'install -r requirements.txt -r requirements-dev.txt'),
            ({'requirements.txt': '', 'pyproject.toml': '[project]\nname = "x"\n'}, 'install -e .'),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'repo'
                stubs = Path(directory) / 'bin'
                root.mkdir()
                stubs.mkdir()
                calls = Path(directory) / 'calls'
                (stubs / 'bash').symlink_to(shutil.which('bash'))
                for name, content in files.items():
                    (root / name).write_text(content)
                run('git', 'init', '-q', '-b', 'main', cwd=root)
                run('git', 'add', '.', cwd=root)
                run('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                    'commit', '-q', '-m', 'initial', cwd=root)
                uv = stubs / 'uv'
                uv.write_text(
                    f'#!/bin/sh\necho "uv $*" >> "{calls}"\nmkdir -p .venv/bin\n'
                    f"printf '#!/bin/sh\\nif [ \"$1\" = --version ]; then echo Python 3.12.13; exit 0; fi\\n"
                    f"echo \"pip $*\" >> \"{calls}\"\\n' > .venv/bin/python\n"
                    'chmod +x .venv/bin/python\n'
                )
                uv.chmod(0o755)
                env = {**os.environ, 'PATH': f'{stubs}:/usr/bin:/bin:/usr/sbin:/sbin'}
                output = run(str(SCRIPTS / 'new-worktree-setup.sh'), 'feature/x', 'main',
                             cwd=root, env=env)
                self.assertIn('install_tool=venv\ninstall_status=ok\n', output)
                self.assertEqual(calls.read_text().splitlines(),
                                 ['uv venv --seed .venv', f'pip -m pip {expected}'])

    def fake_docker(self, directory, ps_lines):
        docker = Path(directory) / 'docker'
        body = ''.join(f'  printf "%s\\t%s\\n" "{proj}" "{wd}"\n' for proj, wd in ps_lines)
        docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_LOG"\n'
                          'if [ "$1" = ps ] && [ "$2" = -a ]; then\n' + body + 'fi\n'
                          'case "$1 $3" in "compose broken"*) exit 1 ;; esac\n'
                          'case "$1 $2" in *prune*) echo "Total reclaimed space: 0B" ;; esac\n')
        docker.chmod(0o755)
        log = Path(directory) / 'docker.log'
        return dict(os.environ, PATH=f'{directory}:{os.environ["PATH"]}', DOCKER_LOG=str(log)), log

    def test_worktree_compose_downs_only_the_worktrees_own_projects(self):
        with tempfile.TemporaryDirectory() as directory:
            wt = Path(directory).resolve() / 'repo/.worktrees/Feature-One'
            env, log = self.fake_docker(directory, [
                ('feature-one', f'{wt}'),
                ('feature-one-db', f'{wt}/infra'),
                ('broken-feature-one', f'{wt}'),
                ('shared', f'{wt}'),
                ('feature-one-elsewhere', f'{wt}-copy'),
            ])
            output = run(str(SCRIPTS / 'worktree-compose.sh'), 'down', f'{wt}/', cwd=directory, env=env)
            self.assertEqual(sorted(output.splitlines()), [
                'compose-project=broken-feature-one down-failed',
                'compose-project=feature-one downed',
                'compose-project=feature-one-db downed',
                'compose-project=shared skipped=shared',
            ])
            calls = log.read_text()
            self.assertIn('compose -p feature-one down -v --remove-orphans', calls)
            self.assertNotIn('compose -p shared', calls)
            self.assertNotIn('prune', calls)
            result = subprocess.run([str(SCRIPTS / 'worktree-compose.sh'), 'down', 'relative'],
                                    env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)

    def test_docker_cleanup_reports_orphans_and_prunes(self):
        with tempfile.TemporaryDirectory() as directory:
            env, log = self.fake_docker(directory, [
                ('gone-project', f'{directory}/missing'),
                ('live-project', directory),
            ])
            output = run(str(SCRIPTS / 'docker-cleanup.sh'), cwd=directory, env=env)
            self.assertIn(f'orphan-compose-project=gone-project dir={directory}/missing', output)
            self.assertNotIn('live-project', output)
            for kind in ('containers', 'images', 'networks'):
                self.assertIn(f'pruned-{kind}=Total reclaimed space: 0B', output)
            self.assertNotIn('down', log.read_text())

    def test_docker_scripts_skip_without_docker(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, PATH='/usr/bin:/bin')
            if shutil.which('docker', path=env['PATH']):
                self.skipTest('docker installed in /usr/bin or /bin')
            self.assertEqual(run(str(SCRIPTS / 'docker-cleanup.sh'), cwd=directory, env=env),
                             'docker=skipped reason=docker-unavailable\n')
            self.assertEqual(run(str(SCRIPTS / 'worktree-compose.sh'), 'down', directory, cwd=directory, env=env),
                             'docker=skipped reason=docker-unavailable\n')

if __name__ == '__main__':
    unittest.main()
