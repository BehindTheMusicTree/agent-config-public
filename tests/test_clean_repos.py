import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'clean-repos.sh'

FAKE_GH = """#!/usr/bin/env bash
case "$1 $2" in
  "repo view") exit 0 ;;
  "pr view") printf '%s' "${GH_PR_VIEW:-}"; [[ -n "${GH_PR_VIEW_FAIL:-}" ]] && exit 1; exit 0 ;;
  "pr list")
    if [[ "$*" == *"--state open"* ]]; then
      [[ -n "${GH_OPEN_FAIL:-}" ]] && exit 1
      printf '%s' "${GH_OPEN_BRANCHES:-}"
      [[ -n "${GH_OPEN_PRS:-}" ]] && printf '%s\n' "$GH_OPEN_PRS"
    elif [[ "$*" == *"--state merged"* ]]; then
      [[ -n "${GH_MERGED_PRS:-}" ]] && printf '%s\n' "$GH_MERGED_PRS"
    fi
    exit 0 ;;
esac
exit 0
"""


# Keeps the `ps -axo` rows of this test run: its own processes, their ancestors and
# anything whose command mentions its temporary directory. Other sessions on the host
# (agents, sibling test runs) are dropped so their churn cannot change the fixture.
def agent_above_this_process():
    pid = os.getpid()
    for _ in range(64):
        row = subprocess.run(['ps', '-o', 'ppid=,command=', '-p', str(pid)], text=True, capture_output=True).stdout.split(None, 1)
        if len(row) < 2:
            return False
        ppid, command = row[0], row[1]
        name = os.path.basename(command.split()[0])
        if name in ('claude', 'codex', 'pi', 'kiro', 'kiro-cli', 'kiro-cli-chat'):
            return True
        if ppid in ('0', '1'):
            return False
        pid = int(ppid)
    return False


PS_FILTER_AWK = """
{
  n++; line[n] = $0; pid[n] = $1; parent[$1] = $2
  if (index($0, base) > 0) seed[$1] = 1
}
function under(p,    hops) {
  for (hops = 0; (p in parent) && hops <= n; hops++) {
    if (p in seed) return 1
    p = parent[p]
  }
  return 0
}
END {
  seed[fixture] = 1
  for (i = 1; i <= n; i++) {
    if (!under(pid[i])) continue
    for (p = pid[i]; (p in parent) && !(p in keep); p = parent[p]) keep[p] = 1
  }
  for (i = 1; i <= n; i++) if (pid[i] in keep) print line[i]
}
"""


def bash_major():
    bash = shutil.which('bash')
    if not bash:
        return 0
    out = subprocess.run([bash, '-c', 'echo ${BASH_VERSINFO[0]}'], text=True, capture_output=True)
    return int(out.stdout.strip() or 0)


def git(cwd, *args):
    result = subprocess.run(
        ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
         '-c', 'protocol.file.allow=always', *args],
        cwd=cwd, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f'git {args}: {result.stdout}\n{result.stderr}')
    return result.stdout


@unittest.skipIf(bash_major() < 4, 'clean-repos.sh needs Bash 4+ (mapfile)')
class CleanReposTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.home = base / 'home'
        self.home.mkdir()
        patcher = unittest.mock.patch.dict(os.environ, {'HOME': str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = base / 'git'
        self.repo = self.root / 'repo'
        self.origin = base / 'origin.git'
        self.bin = base / 'bin'
        self.root.mkdir()
        self.bin.mkdir()
        gh = self.bin / 'gh'
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.real_ps = shutil.which('ps')
        self.assertIsNotNone(self.real_ps)
        self.write_hermetic_ps(base)
        git(base, 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        git(base, 'clone', '-q', str(self.origin), str(self.repo))
        git(self.repo, 'checkout', '-q', '-b', 'main')
        # The installer's global exclude hides scratch dirs locally but not in CI; mirror it.
        exclude = self.repo / '.git' / 'info' / 'exclude'
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text('.agent-tmp/\n')
        (self.repo / 'README.md').write_text('hello\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'initial')
        git(self.repo, 'push', '-q', '-u', 'origin', 'main')
        self.procs = []
        self.addCleanup(self.stop_processes)

    def write_hermetic_ps(self, base):
        awk_file = self.bin / 'ps-filter.awk'
        awk_file.write_text(PS_FILTER_AWK)
        shim = self.bin / 'ps'
        shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$*" != *"-axo"* ]]; then exec "{self.real_ps}" "$@"; fi\n'
            f'set -o pipefail\n'
            f'"{self.real_ps}" "$@" | awk -v fixture={os.getpid()} -v base="{base}" -f "{awk_file}"\n'
        )
        shim.chmod(0o755)

    def wait_until(self, predicate, what, timeout=10):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail(f'timed out waiting for {what}')
            time.sleep(0.05)

    def ps_command(self, pid):
        return subprocess.run([self.real_ps, '-o', 'command=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()

    def has_child(self, pid):
        rows = subprocess.run([self.real_ps, '-axo', 'pid=,ppid='], capture_output=True, text=True).stdout.split()
        return str(pid) in rows[1::2]

    def stop_processes(self):
        for proc in self.procs:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()

    def add_worktree(self, branch, merged, slug=None):
        path = self.repo / '.worktrees' / (slug or branch.replace('/', '-'))
        git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(path), 'main')
        (path / 'work.txt').write_text(f'{branch}\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', f'work on {branch}')
        if merged:
            git(self.repo, 'merge', '-q', '--ff-only', branch)
            git(self.repo, 'push', '-q', 'origin', 'main')
            git(self.repo, 'push', '-q', 'origin', branch)
        return path

    def add_empty_worktree(self, branch, days_old):
        path = self.repo / '.worktrees' / branch.replace('/', '-')
        stamp = f'{int(time.time()) - days_old * 86400} +0000'
        subprocess.run(
            ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
             'worktree', 'add', '-q', '-b', branch, str(path), 'main'],
            cwd=self.repo, check=True, capture_output=True, env={**os.environ, 'GIT_COMMITTER_DATE': stamp})
        return path

    def branch_exists(self, branch):
        return bool(git(self.repo, 'branch', '--list', branch).strip())

    def run_raw(self, *argv):
        env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}'}
        return subprocess.run([shutil.which('bash'), str(SCRIPT), *argv], env=env, text=True, capture_output=True)

    def sessions(self, *paths):
        args = [a for path in paths for a in ('--only-path', str(path))]
        output = self.run_script('sessions', *args)
        rows = [line.split('\t') for line in output.splitlines()]
        return {row[1]: (row[2], row[3]) for row in rows if row[0] == 'session'}

    def test_unknown_mode_stops_before_removing_anything(self):
        path = self.add_worktree('feature/a', merged=True)
        result = self.run_raw('scna', str(self.root))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feature/a'))

    def test_sessions_needs_a_path(self):
        self.assertEqual(self.run_raw('sessions', str(self.root)).returncode, 2)

    def test_sessions_reports_requested_worktrees_only(self):
        used = self.add_worktree('feature/used', merged=False)
        left = self.add_worktree('feature/left', merged=False)
        idle = self.add_worktree('feature/idle', merged=False)
        other = self.add_worktree('feature/other', merged=False)
        self.start_agent('pi', used)
        self.start_process(left)
        result = self.sessions(used, left, idle)
        self.assertEqual(result[str(used)][0], 'agent')
        self.assertIn('pi', result[str(used)][1])
        self.assertEqual(result[str(left)][0], 'leftover')
        self.assertEqual(result[str(idle)], ('idle', ''))
        self.assertNotIn(str(other), result)

    def test_sessions_reports_the_primary_checkout(self):
        self.assertEqual(self.sessions(self.repo)[str(self.repo)], ('idle', ''))
        git(self.repo, 'checkout', '-q', '--detach')
        self.assertEqual(self.sessions(self.repo)[str(self.repo)], ('idle', ''))

    def test_an_agent_prompt_is_not_a_sessions_run(self):
        path = self.add_worktree('feature/a', merged=True)
        proc = self.start_agent('claude', path, 'clean-repos.sh', 'sessions', 'reports', 'idle')
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'keep-worktree={path} branch=feature/a reason=agent-session', output)
        self.assertIsNone(proc.poll())
        self.assertTrue(path.exists())

    def test_sessions_ignores_a_concurrent_sessions_run(self):
        path = self.add_worktree('feature/a', merged=False)
        other = self.bin / 'clean-repos.sh'
        other.write_text('#!/usr/bin/env bash\nsleep 300; true\n')
        other.chmod(0o755)
        # The path must not show in the agent's own argv, only in the run below it.
        launcher = self.bin / 'launch.sh'
        launcher.write_text(f'bash "{other}" sessions "{self.root}" --only-path "{path}"; true\n')
        self.start_agent('pi', self.root, '--run', 'bash', str(launcher))
        self.wait_until(lambda: str(other) in subprocess.check_output(['ps', '-ww', '-axo', 'command='], text=True),
                        'concurrent sessions run')
        self.assertEqual(self.sessions(path)[str(path)], ('idle', ''))

    def test_sessions_neither_fetches_nor_removes(self):
        path = self.add_worktree('feature/a', merged=True)
        proc = self.start_process(path)
        git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'missing.git'))
        output = self.run_script('sessions', '--only-path', str(path))
        self.assertIn(f'session\t{path}\tleftover', output)
        self.assertNotIn('summary', output)
        self.assertIsNone(proc.poll())
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feature/a'))

    def test_caller_agent_names_the_nearest_agent(self):
        out = self.bin / 'caller.txt'
        proc = self.start_agent('pi', self.root, '--run', 'bash', '-c',
                                f'bash "{SCRIPT}" caller-agent "{self.root}" > "{out}"; sleep 300')
        self.wait_until(lambda: out.exists() and out.read_text().endswith('\n'), 'caller-agent output')
        pid, started, name = out.read_text().rstrip('\n').split('\t')
        self.assertEqual((pid, name), (str(proc.pid), 'pi'))
        self.assertEqual(len(started.split()), 5)

    def test_recent_empty_worktree_is_kept(self):
        path = self.add_empty_worktree('feature/fresh', days_old=0)
        git(self.repo, 'push', '-q', 'origin', 'feature/fresh')
        self.assertIn('worktrees-new-empty', self.run_script('scan'))
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'keep-worktree={path} branch=feature/fresh reason=new-empty', output)
        self.assertTrue(self.remote_has('feature/fresh'))
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feature/fresh'))

    def test_stale_idle_empty_worktree_is_removed_with_its_branch(self):
        path = self.add_empty_worktree('feature/stale', days_old=30)
        scan = self.run_script('scan')
        self.assertIn('worktrees-stale-empty (never committed to, branch older than 1d', scan)
        self.assertIn(f'{path}:feature/stale', scan)
        self.assertNotIn('worktrees-new-empty', scan)
        output = self.run_script('apply')
        self.assertIn(f'removed-worktree={path} reason=stale-empty', output)
        self.assertIn('deleted-local=feature/stale reason=stale-empty', output)
        self.assertFalse(path.exists())
        self.assertFalse(self.branch_exists('feature/stale'))

    def test_stale_empty_worktree_in_use_is_kept_and_not_killed(self):
        path = self.add_empty_worktree('feature/busy', days_old=30)
        proc = self.start_process(path)
        scan = self.run_script('scan')
        self.assertIn('worktrees-new-empty', scan)
        self.assertNotIn('worktrees-stale-empty', scan)
        self.run_script('apply')
        self.assertIsNone(proc.poll())
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feature/busy'))

    def test_dirty_stale_empty_worktree_is_kept(self):
        path = self.add_empty_worktree('feature/scratch', days_old=30)
        (path / 'notes.txt').write_text('draft\n')
        self.assertNotIn('worktrees-stale-empty', self.run_script('scan'))
        self.run_script('apply')
        self.assertTrue((path / 'notes.txt').exists())

    def test_stale_empty_days_option_sets_the_threshold(self):
        self.add_empty_worktree('feature/week', days_old=3)
        self.assertIn('worktrees-stale-empty', self.run_script('scan'))
        self.assertIn('worktrees-new-empty', self.run_script('scan', '--stale-empty-days', '5'))

    def test_stale_empty_days_option_accepts_leading_zeros(self):
        self.add_empty_worktree('feature/month', days_old=30)
        self.assertIn('worktrees-stale-empty', self.run_script('scan', '--stale-empty-days', '08'))

    def test_stale_empty_worktree_with_only_ignored_files_is_removed(self):
        path = self.add_empty_worktree('feature/ignored', days_old=30)
        (self.repo / '.git' / 'info' / 'exclude').write_text('*.env\n')
        (path / 'local.env').write_text('X=1\n')
        self.assertIn('worktrees-stale-empty', self.run_script('scan'))
        self.run_script('apply')
        self.assertFalse(path.exists())

    def test_stale_empty_worktree_is_kept_when_lsof_fails(self):
        path = self.add_empty_worktree('feature/nolsof', days_old=30)
        lsof = self.bin / 'lsof'
        lsof.write_text('#!/usr/bin/env bash\necho "lsof: WARNING: cannot stat" >&2\nexit 1\n')
        lsof.chmod(0o755)
        scan = self.run_script('scan')
        self.assertNotIn('worktrees-stale-empty', scan)
        self.run_script('apply')
        self.assertTrue(path.exists())

    def test_stale_empty_worktree_dirtied_after_scan_is_kept_at_apply(self):
        path = self.add_empty_worktree('feature/changed', days_old=30)
        self.assertIn('worktrees-stale-empty', self.run_script('scan'))
        (path / 'late.txt').write_text('x\n')
        output = self.run_script('apply')
        self.assertTrue(path.exists())
        self.assertNotIn('removed-worktree=', output)

    def remote_has(self, branch):
        return bool(git(self.repo, 'ls-remote', '--heads', 'origin', branch).strip())

    def test_worktree_outside_the_managed_layouts_is_reported_and_kept(self):
        # An unmerged raw `git worktree add` sibling is kept; the report names it in scan and apply.
        sibling = self.root / 'repo sibling'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature/sibling', str(sibling), 'main')
        (sibling / 'work.txt').write_text('sibling\n')
        git(sibling, 'add', '.')
        git(sibling, 'commit', '-q', '-m', 'work on sibling')
        managed = self.add_worktree('feature/managed', merged=False)
        scan = self.run_script('scan', GH_OPEN_BRANCHES='')
        applied = self.run_script('apply', GH_OPEN_BRANCHES='')
        for output in (scan, applied):
            self.assertEqual(output.count(f'misplaced-worktree={sibling}'), 1, output)
            self.assertNotIn(f'misplaced-worktree={managed}', output)
        self.assertTrue(sibling.exists())
        self.assertTrue(self.branch_exists('feature/sibling'))

    def test_former_agent_worktree_locations_are_reported_as_misplaced(self):
        paths = []
        for client in ('claude', 'codex'):
            path = self.repo / f'.{client}' / 'worktrees' / 'old'
            git(self.repo, 'worktree', 'add', '-q', '-b', f'feature/{client}', str(path), 'main')
            (path / 'work.txt').write_text(f'{client}\n')
            git(path, 'add', '.')
            git(path, 'commit', '-q', '-m', 'work')
            paths.append(path)
        output = self.run_script('scan', GH_OPEN_BRANCHES='')
        for path in paths:
            self.assertEqual(output.count(f'misplaced-worktree={path}'), 1, output)

    def test_merged_sibling_is_reported_then_removed_by_the_unchanged_rules(self):
        # The report is discovery only: a merged sibling still goes through the existing removal rules.
        sibling = self.root / 'repo-merged-sibling'
        branch = 'feature/merged-sibling'
        git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(sibling), 'main')
        (sibling / 'work.txt').write_text(f'{branch}\n')
        git(sibling, 'add', '.')
        git(sibling, 'commit', '-q', '-m', f'work on {branch}')
        git(self.repo, 'merge', '-q', '--ff-only', branch)
        git(self.repo, 'push', '-q', 'origin', 'main')
        git(self.repo, 'push', '-q', 'origin', branch)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertEqual(output.count(f'misplaced-worktree={sibling}'), 1, output)
        self.assertIn(f'removed-worktree={sibling}', output)
        self.assertFalse(sibling.exists())

    def test_misplaced_worktree_is_not_reported_when_only_path_targets_another(self):
        sibling = self.root / 'repo-other'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature/other', str(sibling), 'main')
        target = self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', '--only-path', str(target), GH_OPEN_BRANCHES='')
        self.assertNotIn('misplaced-worktree=', output)
        self.assertTrue(sibling.exists())

    def run_script(self, mode, *args, **env):
        full_env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', **env}
        result = subprocess.run(
            [shutil.which('bash'), str(SCRIPT), mode, str(self.root), *args],
            env=full_env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def start_process(self, path):
        # The trailing `; true` stops bash from exec-ing sleep, which would drop the path from argv.
        proc = subprocess.Popen(
            ['bash', '-c', 'sleep 300; true', 'worktree-process', str(path)],
            start_new_session=True)
        self.procs.append(proc)
        self.wait_until(lambda: 'worktree-process' in self.ps_command(proc.pid), 'worktree-process argv')
        return proc

    def test_kills_only_processes_of_the_exact_worktree(self):
        target = self.add_worktree('feature/a', merged=True)
        sibling = self.add_worktree('feature/ab', merged=False)
        target_proc = self.start_process(target)
        sibling_proc = self.start_process(sibling)

        scan = self.run_script('scan')
        self.assertIn(f'running-processes (will be killed on apply): {target}: {target_proc.pid}:bash \n', scan)
        self.assertNotIn(str(sibling_proc.pid), scan)

        output = self.run_script('apply')
        self.assertIn(f'killed-processes={target} [{target_proc.pid}:bash]', output)
        self.assertIn('deleted-local=feature/a', output)
        self.assertIsNotNone(target_proc.wait(timeout=10))
        self.assertIsNone(sibling_proc.poll())
        self.assertTrue(sibling.exists())

    def test_concurrent_cleanup_naming_the_worktree_is_not_killed(self):
        path = self.add_worktree('feature/a', merged=True)
        cleanups = []
        for name in ('clean-repos.sh', 'worktree-sweep.sh'):
            other = self.bin / name
            # The child names the worktree too, like the git and lsof calls of a real run.
            other.write_text('#!/usr/bin/env bash\nbash -c "sleep 300; true" cleanup-child "$4"; true\n')
            other.chmod(0o755)
            proc = subprocess.Popen(
                [str(other), 'apply', str(self.root), '--only-path', str(path)], cwd=self.root, start_new_session=True)
            self.procs.append(proc)
            self.wait_until(lambda: self.ps_command(proc.pid).startswith(f'bash {other}'), f'{name} argv')
            self.wait_until(lambda: self.has_child(proc.pid), f'{name} child')
            child = int(subprocess.check_output(['pgrep', '-P', str(proc.pid)], text=True).split()[0])
            self.wait_until(lambda: 'cleanup-child' in self.ps_command(child), f'{name} child argv')
            cleanups.append((proc, child))

        output = self.run_script('apply')

        self.assertNotIn('killed-processes', output)
        self.assertIn(f'removed-worktree={path}', output)
        for proc, child in cleanups:
            self.assertIsNone(proc.poll())
            os.kill(child, 0)

    def agent_stub(self, name):
        stub = self.bin / name
        stub.write_text('#!/usr/bin/env bash\nif [[ "${1:-}" == "--cd" ]]; then shift 2; fi\nif [[ "${1:-}" == "--run" ]]; then shift; "$@"; exit $?; fi\nsleep 300; true\n')
        stub.chmod(0o755)
        return stub

    def start_agent(self, name, cwd, *args, pass_fds=()):
        stub = self.agent_stub(name)
        proc = subprocess.Popen([str(stub), *args], cwd=cwd, start_new_session=True, pass_fds=pass_fds)
        self.procs.append(proc)
        # The shebang runs `env bash <stub>`; wait until env has exec'd bash.
        self.wait_until(lambda: self.ps_command(proc.pid).startswith(f'bash {stub}'), f'{name} stub argv')
        if '--run' in args:
            self.wait_until(lambda: self.has_child(proc.pid), f'child of {name} stub')
        return proc

    def assert_session_kept(self, path, branch, proc, **env):
        scan = self.run_script('scan', **env)
        self.assertIn('agent-session', scan)
        self.assertIn(f'{path}:{branch}', scan)
        self.assertNotIn('running-processes', scan)
        self.assertNotIn('unmerged-worktree (', scan)
        output = self.run_script('apply', GH_OPEN_BRANCHES='', **env)
        self.assertIn(f'keep-worktree={path} branch={branch} reason=agent-session', output)
        self.assertNotIn('reason=unmerged-worktree', output)
        self.assertNotIn('killed-processes', output)
        self.assertIsNone(proc.poll())
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists(branch))
        self.assertTrue(self.remote_has(branch))

    def test_keeps_worktree_of_claude_started_from_its_cwd(self):
        path = self.add_worktree('feature/a', merged=True)
        self.assert_session_kept(path, 'feature/a', self.start_agent('claude', path))

    def test_keeps_active_non_ascii_worktree_under_c_locale_by_cwd(self):
        path = self.add_worktree('feature/a', merged=True, slug='feature-café')
        self.assert_session_kept(path, 'feature/a', self.start_agent('claude', path), LC_ALL='C')

    def test_keeps_active_non_ascii_worktree_under_c_locale_by_argv(self):
        path = self.add_worktree('feature/a', merged=True, slug='feature-café')
        proc = self.start_agent('codex', self.root, '--cd', str(path))
        self.assert_session_kept(path, 'feature/a', proc, LC_ALL='C')

    def test_keeps_active_non_ascii_worktree_under_c_locale_by_open_directory(self):
        path = self.add_worktree('feature/a', merged=True, slug='feature-café')
        fd = os.open(path, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        proc = self.start_agent('pi', self.root, pass_fds=(fd,))
        self.assert_session_kept(path, 'feature/a', proc, LC_ALL='C')

    def test_keeps_active_worktree_with_unprintable_character_in_path(self):
        # macOS escapes U+200D even under UTF-8.
        path = self.add_worktree('feature/a', merged=True, slug='feature-a\u200db')
        self.assert_session_kept(path, 'feature/a', self.start_agent('claude', path))

    def test_keeps_active_worktree_with_backslash_in_path(self):
        path = self.add_worktree('feature/a', merged=True, slug='feature-a\\b')
        self.assert_session_kept(path, 'feature/a', self.start_agent('claude', path))

    def test_removes_idle_non_ascii_worktree_under_c_locale(self):
        path = self.add_worktree('feature/a', merged=True, slug='feature-café')
        self.assertIn(f'removed-worktree={path}', self.run_script('apply', LC_ALL='C'))
        self.assertFalse(path.exists())

    def test_without_a_utf8_locale_only_non_ascii_worktrees_are_kept(self):
        kept = self.add_worktree('feature/a', merged=True, slug='feature-café')
        removed = self.add_worktree('feature/b', merged=True)
        shim = self.bin / 'locale'
        shim.write_text('#!/usr/bin/env bash\necho US-ASCII\n')
        shim.chmod(0o755)
        output = self.run_script('apply')
        self.assertIn(f'keep-worktree={kept} branch=feature/a reason=agent-session', output)
        self.assert_worktree_kept(kept, 'feature/a')
        self.assertIn(f'removed-worktree={removed}', output)

    def test_keeps_worktree_of_codex_with_path_in_argv(self):
        path = self.add_worktree('feature/a', merged=True)
        self.assert_session_kept(path, 'feature/a', self.start_agent('codex', self.root, '--cd', str(path)))

    def test_keeps_worktree_whose_process_descends_from_an_agent(self):
        path = self.add_worktree('feature/a', merged=True)
        proc = self.start_agent('claude', self.root, '--run', 'bash', '-c', 'sleep 300; true', 'child', str(path))
        self.assert_session_kept(path, 'feature/a', proc)

    def start_exec(self, argv, cwd):
        # exec -a sets the argv that ps reports, e.g. `node <cli.js>`, without needing that runtime installed.
        proc = subprocess.Popen(['bash', '-c', f'exec -a "{argv}" sleep 300', 'agent'], cwd=cwd, start_new_session=True)
        self.procs.append(proc)
        # exec -a keeps the trailing `300` of `sleep 300` as an argument.
        self.wait_until(lambda: self.ps_command(proc.pid) == f'{argv} 300', f'exec of {argv!r}')
        return proc

    def assert_leftover_killed(self, path, proc):
        output = self.run_script('apply')
        self.assertIn(f'killed-processes={path}', output)
        self.assertNotIn('agent-session', output)
        self.assertIsNotNone(proc.wait(timeout=10))
        self.assertFalse(path.exists())

    def test_keeps_worktree_of_pi_started_from_its_cwd(self):
        path = self.add_worktree('feature/a', merged=True)
        self.assert_session_kept(path, 'feature/a', self.start_agent('pi', path))

    def test_keeps_worktree_an_idle_pi_holds_open_outside_its_cwd(self):
        # A Pi session that switched into a worktree keeps a directory handle on it while idle, with no process in it.
        path = self.add_worktree('feature/a', merged=True)
        fd = os.open(path, os.O_RDONLY)
        try:
            proc = self.start_agent('pi', self.root, pass_fds=(fd,))
        finally:
            os.close(fd)
        self.assert_session_kept(path, 'feature/a', proc)
        proc.terminate()
        proc.wait(timeout=10)
        output = self.run_script('apply', '--only-path', str(path), GH_OPEN_BRANCHES='')
        self.assertIn(f'removed-worktree={path}', output)
        self.assertFalse(path.exists())

    def test_ignores_directory_held_open_by_a_process_outside_an_agent(self):
        path = self.add_worktree('feature/a', merged=True)
        fd = os.open(path, os.O_RDONLY)
        try:
            proc = subprocess.Popen(['sleep', '300'], pass_fds=(fd,), start_new_session=True)
        finally:
            os.close(fd)
        self.procs.append(proc)
        output = self.run_script('apply', '--only-path', str(path), GH_OPEN_BRANCHES='')
        self.assertIn(f'removed-worktree={path}', output)
        self.assertFalse(path.exists())

    def test_keeps_worktree_of_pi_run_by_node(self):
        path = self.add_worktree('feature/a', merged=True)
        cli = self.root / 'node_modules' / '@earendil-works' / 'pi-coding-agent' / 'dist' / 'bundle' / 'cli.js'
        self.assert_session_kept(path, 'feature/a', self.start_exec(f'node {cli}', path))

    def test_keeps_worktree_of_pi_run_by_node_with_flags(self):
        path = self.add_worktree('feature/a', merged=True)
        cli = self.root / 'node_modules' / '@earendil-works' / 'pi-coding-agent' / 'dist' / 'bundle' / 'cli.js'
        self.assert_session_kept(path, 'feature/a', self.start_exec(f'node --no-warnings {cli}', path))

    def test_keeps_worktree_of_kiro_cli_with_path_in_argv(self):
        path = self.add_worktree('feature/a', merged=True)
        self.assert_session_kept(path, 'feature/a', self.start_agent('kiro-cli', self.root, '--cd', str(path)))

    def test_keeps_worktree_of_kiro_cli_chat_started_from_its_cwd(self):
        path = self.add_worktree('feature/a', merged=True)
        self.assert_session_kept(path, 'feature/a', self.start_agent('kiro-cli-chat', path))

    def test_kills_leftover_named_like_an_agent_but_not_one(self):
        path = self.add_worktree('feature/a', merged=True)
        proc = self.start_agent('pi-worker', self.root, '--cd', str(path))
        self.assert_leftover_killed(path, proc)

    def test_kills_node_script_that_is_not_pi(self):
        path = self.add_worktree('feature/a', merged=True)
        proc = self.start_exec(f'node /app/cli.js {path}', self.root)
        self.assert_leftover_killed(path, proc)

    def test_cwd_only_caller_can_opt_in_to_removal(self):
        path = self.add_worktree('feature/a', merged=True)
        stub = self.agent_stub('claude')
        result = subprocess.run(
            [str(stub), '--run', shutil.which('bash'), str(SCRIPT), 'apply', str(self.root), '--remove-caller-worktree'],
            cwd=path, text=True, capture_output=True,
            env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'GH_OPEN_BRANCHES': ''})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'removed-worktree={path}', result.stdout)
        self.assertFalse(path.exists())

    def run_as_codex(self, path, mode, *flags, cwd=None, git_root=None):
        cmd = [str(SCRIPT), mode, str(git_root or self.root)]
        proc = subprocess.Popen(
            ['bash', '-c', '"$@"; result=$?; echo ancestor-returned; exit "$result"', str(path),
             str(self.agent_stub('codex')), '--cd', str(path), '--run', 'bash', '-c',
             'echo "caller=$PPID"; ps -ww -o command= -p "$PPID"; "$@"; result=$?; echo caller-returned; exit "$result"',
             'tool-shell', *cmd, *flags],
            cwd=cwd or path, start_new_session=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'GH_OPEN_BRANCHES': ''},
        )
        self.procs.append(proc)
        stdout, stderr = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, stdout + stderr)
        self.assertIn(f"{self.bin / 'codex'} --cd {path}", stdout)
        self.assertIn('caller-returned', stdout)
        self.assertIn('ancestor-returned', stdout)
        return stdout

    def test_opt_in_removes_caller_worktree(self):
        branch = 'feature/caller'
        path = self.add_worktree(branch, merged=True)
        recap = self.handoff('repo-feature-caller')
        plans = self.plans('repo-feature-caller')
        scan = self.run_as_codex(path, 'scan', '--remove-caller-worktree')
        self.assertNotIn('reason=caller-worktree', scan)
        self.assertTrue(path.exists())
        output = self.run_as_codex(path, 'apply', '--remove-caller-worktree')
        self.assertIn(f'removed-worktree={path}', output)
        self.assertFalse(path.exists())
        self.assertFalse(self.branch_exists(branch))
        self.assertFalse(self.remote_has(branch))
        self.assertFalse(recap.exists())
        self.assertFalse(plans.exists())

    def test_caller_worktree_is_kept_by_default(self):
        branch = 'feature/caller'
        path = self.add_worktree(branch, merged=True)
        recap = self.handoff('repo-feature-caller')
        plans = self.plans('repo-feature-caller')
        other = self.add_worktree('feature/other', merged=True)
        for mode in ('scan', 'apply'):
            output = self.run_as_codex(path, mode)
            self.assertIn('caller-worktree', output)
            self.assertNotIn('running-processes', output)
            self.assertNotIn('stale-handoff', output)
            self.assertTrue(path.exists())
            self.assertTrue(self.branch_exists(branch))
            self.assertTrue(self.remote_has(branch))
            self.assertTrue(recap.exists())
            self.assertTrue(plans.exists())
        self.assertFalse(other.exists(), output)

    def test_caller_with_only_an_argv_match_keeps_remote(self):
        branch = 'feature/caller'
        path = self.add_worktree(branch, merged=True)
        output = self.run_as_codex(path, 'apply', '--remote-only', cwd=self.root)
        self.assertIn('reason=caller-worktree', output)
        self.assertTrue(self.remote_has(branch))

    def test_shell_mentioning_the_path_from_outside_is_not_a_caller(self):
        if agent_above_this_process():
            # An agent above the wrapper is a real caller, which this test cannot remove from the process tree.
            self.skipTest('an agent is an ancestor of the test process')
        branch = 'feature/argv'
        path = self.add_worktree(branch, merged=True)
        # The wrapper keeps the path in its argv while its cwd stays at the repository root, and no agent is above it.
        proc = subprocess.Popen(
            ['bash', '-c', '"$@"; exit "$?"', 'wrapper', str(SCRIPT), 'apply', str(self.root),
             '--only-path', str(path), '--min-idle-minutes', '0'],
            cwd=self.root, start_new_session=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'GH_OPEN_BRANCHES': ''},
        )
        self.procs.append(proc)
        stdout, stderr = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, stdout + stderr)
        self.assertNotIn('caller-worktree', stdout)
        self.assertIn(f'removed-worktree={path}', stdout)
        self.assertFalse(path.exists())

    def test_primary_checkout_keeps_active_callers_remote(self):
        branch = 'feature/caller'
        linked = self.add_worktree(branch, merged=True)
        git(self.repo, 'worktree', 'remove', str(linked))
        git(self.repo, 'switch', branch)
        output = self.run_as_codex(self.repo, 'apply', '--remote-only')
        self.assertIn('reason=caller-worktree', output)
        self.assertTrue(self.remote_has(branch))

    def test_nested_caller_keeps_only_its_own_remote(self):
        primary_branch = 'feature/primary'
        caller_branch = 'feature/caller'
        primary_linked = self.add_worktree(primary_branch, merged=True)
        caller = self.add_worktree(caller_branch, merged=True)
        git(self.repo, 'worktree', 'remove', str(primary_linked))
        git(self.repo, 'switch', primary_branch)
        # A clean main checkout: the remote of a dirty worktree is kept.
        with (self.repo / '.git' / 'info' / 'exclude').open('a') as exclude:
            exclude.write('.worktrees/\n')
        root_alias = self.root.with_name('git-alias')
        root_alias.symlink_to(self.root, target_is_directory=True)
        output = self.run_as_codex(caller, 'apply', '--remote-only', git_root=root_alias)
        self.assertIn(f'keep-worktree={caller} branch={caller_branch} reason=caller-worktree', output)
        self.assertIn(f'deleted-remote={primary_branch}', output)
        self.assertFalse(self.remote_has(primary_branch))
        self.assertTrue(self.remote_has(caller_branch))

    def assert_cwd_only_agent_during_remote_recheck_keeps_branch(
        self, replace_launcher, replace_twice=False, agent_is_parent=False, churn=False,
    ):
        branch = 'feature/late'
        path = self.add_worktree(branch, merged=True)
        trigger = self.bin / 'trigger'
        os.mkfifo(trigger)
        ready = self.bin / 'ready'
        stub = self.bin / ('worker' if agent_is_parent else 'codex')
        fifo = self.bin / 'hold-agent'
        os.mkfifo(fifo)
        stub.write_text(f'#!/usr/bin/env bash\n: > "{ready}"\nexec 3<> "{fifo}"\nread -r <&3\n')
        stub.chmod(0o755)
        second_trigger = self.bin / 'second-trigger'
        os.mkfifo(second_trigger)
        intermediate_ready = self.bin / 'intermediate-ready'
        command = f'cd "{path}" && {"exec " if replace_launcher else ""}"{stub}"'
        if replace_twice:
            intermediate = self.bin / 'claude'
            if agent_is_parent:
                next_command = f'exec 3<> "{fifo}"\nread -r <&3'
            else:
                next_command = f'read -r < "{second_trigger}"\n{command}'
            intermediate.write_text(
                f'#!/usr/bin/env bash\n'
                f': > "{intermediate_ready}"\n'
                f'{next_command}\n'
            )
            intermediate.chmod(0o755)
            if agent_is_parent:
                ambiguity = self.bin / 'launch-intermediate'
                ambiguity.write_text(
                    f'#!/usr/bin/env bash\n'
                    f'read -r < "{trigger}"\n'
                    f'exec "{intermediate}"\n'
                )
                ambiguity.chmod(0o755)
                self.procs.append(subprocess.Popen([str(ambiguity)], cwd=self.root, start_new_session=True))
            else:
                command = f'exec "{intermediate}"'
        launcher = self.bin / ('codex' if agent_is_parent else 'launch-late-agent')
        launch_trigger = second_trigger if agent_is_parent and replace_twice else trigger
        existing_worker = churn and agent_is_parent and replace_launcher
        if existing_worker:
            waiting_worker = self.bin / 'waiting-worker'
            waiting_worker.write_text(
                f'#!/usr/bin/env bash\n'
                f': > "{intermediate_ready}"\n'
                f'read -r < "{launch_trigger}"\n'
                f'{command}\n'
            )
            waiting_worker.chmod(0o755)
            launcher_command = f'"{waiting_worker}" &\nwait'
        else:
            launcher_command = f'read -r < "{launch_trigger}"\n{command}'
        launcher.write_text(
            f'#!/usr/bin/env bash\n'
            f'{launcher_command}\n'
        )
        launcher.chmod(0o755)
        proc = subprocess.Popen([str(launcher)], cwd=self.root, start_new_session=True)
        self.procs.append(proc)
        if existing_worker:
            for _ in range(100):
                if intermediate_ready.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(intermediate_ready.exists())
        first_listing = self.bin / 'first-listing'
        remote_recheck = self.bin / 'remote-recheck'
        real_git = shutil.which('git')
        git_shim = self.bin / 'git'
        git_shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$*" == "worktree list --porcelain" ]]; then\n'
            f'  if [[ -e "{first_listing}" ]]; then touch "{remote_recheck}"; fi\n'
            f'  touch "{first_listing}"\n'
            f'fi\n'
            f'exec "{real_git}" "$@"\n'
        )
        git_shim.chmod(0o755)
        if churn:
            self.simulate_agent_worker_churn(start_at=remote_recheck)
        real_lsof = shutil.which('lsof')
        self.assertIsNotNone(real_lsof)
        shim = self.bin / 'lsof'
        shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ ! -e "{remote_recheck}" ]]; then\n'
            f'  exec "{real_lsof}" "$@"\n'
            f'fi\n'
            # Under churn, the child enters the worktree during the first targeted read.
            f'if [[ "{int(churn)}" == 1 && "$*" != *" -p "* ]]; then\n'
            f'  "{real_lsof}" "$@" || exit\n'
            f'  if [[ "$*" == *" -d cwd "* ]]; then printf "p980000000\\ntDIR\\nn%s\\n" "{self.root}"; fi\n'
            f'  exit\n'
            f'fi\n'
            f'flag="{trigger}"; wait_for="{intermediate_ready if replace_twice else ready}"\n'
            f'if [[ -e "$flag.sent" ]]; then\n'
            f'  flag="{second_trigger}"; wait_for="{ready}"\n'
            f'  if [[ "{int(replace_twice)}" == 0 || -e "$flag.sent" || "$*" != *" -p "* ]]; then\n'
            f'    exec "{real_lsof}" "$@"\n'
            f'  fi\n'
            f'fi\n'
            # lsof fails when one of the requested PIDs, here a simulated one, is gone.
            f'snapshot="$("{real_lsof}" "$@")" || [[ "{int(churn)}" == 1 ]] || exit\n'
            f': > "$flag.sent"\n'
            f'printf "\\n" > "$flag"\n'
            f'for _ in {{1..100}}; do\n'
            f'  if [[ -e "$wait_for" ]]; then printf \'%s\\n\' "$snapshot"; exit; fi\n'
            f'  sleep 0.05\n'
            f'done\n'
            f'exit 2\n'
        )
        shim.chmod(0o755)
        output = self.run_script('apply', '--remote-only')
        self.assertTrue(ready.exists(), output)
        self.assertIn(f'skip-remote={branch} reason=agent-session', output)
        self.assertTrue(path.is_dir())
        self.assertTrue(self.remote_has(branch))
        self.assertIsNone(proc.poll())

    def test_new_cwd_only_agent_during_remote_recheck_keeps_branch(self):
        self.assert_cwd_only_agent_during_remote_recheck_keeps_branch(replace_launcher=False)

    def test_new_cwd_only_agent_child_during_remote_recheck_keeps_branch(self):
        self.assert_cwd_only_agent_during_remote_recheck_keeps_branch(
            replace_launcher=False, agent_is_parent=True,
        )

    def test_cwd_only_agent_exec_during_remote_recheck_keeps_branch(self):
        self.assert_cwd_only_agent_during_remote_recheck_keeps_branch(replace_launcher=True)

    def test_cwd_only_agent_exec_during_targeted_recheck_keeps_branch(self):
        self.assert_cwd_only_agent_during_remote_recheck_keeps_branch(replace_launcher=True, replace_twice=True)

    def test_new_cwd_only_agent_child_during_targeted_recheck_keeps_branch(self):
        self.assert_cwd_only_agent_during_remote_recheck_keeps_branch(
            replace_launcher=False, replace_twice=True, agent_is_parent=True,
        )

    def test_new_cwd_only_agent_child_under_churn_keeps_branch(self):
        self.assert_cwd_only_agent_during_remote_recheck_keeps_branch(
            replace_launcher=False, agent_is_parent=True, churn=True,
        )

    def test_cwd_only_agent_worker_exec_under_churn_keeps_branch(self):
        self.assert_cwd_only_agent_during_remote_recheck_keeps_branch(
            replace_launcher=True, agent_is_parent=True, churn=True,
        )

    def test_agent_moving_into_worktree_during_remote_recheck_keeps_branch(self):
        # Same PID, start time and command: only the cwd changes between the
        # scan and the check right before the remote deletion.
        branch = 'feature/moving'
        path = self.add_worktree(branch, merged=True)
        moved = self.bin / 'moved'
        trigger = self.bin / 'trigger'
        os.mkfifo(trigger)
        fifo = self.bin / 'hold-agent'
        os.mkfifo(fifo)
        agent = self.bin / 'codex'
        agent.write_text(
            f'#!/usr/bin/env bash\n'
            f'read -r < "{trigger}"\n'
            f'cd "{path}"\n'
            f': > "{moved}"\n'
            f'exec 3<> "{fifo}"\n'
            f'read -r <&3\n'
        )
        agent.chmod(0o755)
        proc = subprocess.Popen([str(agent)], cwd=self.root, start_new_session=True)
        self.procs.append(proc)
        first_listing = self.bin / 'first-listing'
        real_git = shutil.which('git')
        git_shim = self.bin / 'git'
        git_shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$*" == "worktree list --porcelain" ]]; then\n'
            f'  if [[ -e "{first_listing}" && ! -e "{moved}" ]]; then\n'
            f'    printf "\\n" > "{trigger}"\n'
            f'    for _ in {{1..100}}; do [[ -e "{moved}" ]] && break; sleep 0.05; done\n'
            f'  fi\n'
            f'  touch "{first_listing}"\n'
            f'fi\n'
            f'exec "{real_git}" "$@"\n'
        )
        git_shim.chmod(0o755)
        output = self.run_script('apply', '--remote-only')
        self.assertTrue(moved.exists(), output)
        self.assertIn(f'skip-remote={branch} reason=agent-session', output)
        self.assertTrue(path.is_dir())
        self.assertTrue(self.remote_has(branch))
        self.assertIsNone(proc.poll())

    def simulate_agent_worker_churn(self, start_at=None, workers='churn'):
        counter = self.bin / 'process-count'
        real_ps = shutil.which('ps')
        shim = self.bin / 'ps'
        start_guard = f'if [[ ! -e "{start_at}" ]]; then exit; fi\n' if start_at else ''
        # churn: a new worker in every snapshot. late and stable: one worker,
        # late being absent from the first snapshot.
        worker = '$((981000000 + count))' if workers == 'churn' else '981000000'
        first = 1 if workers == 'late' else 0
        # Keep the real fixture processes and their ancestry so unrelated
        # sessions on the test host cannot change the simulated timing.
        shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$*" != *"lstart="* ]]; then exec "{real_ps}" "$@"; fi\n'
            f'set -o pipefail\n'
            f'"{real_ps}" "$@" | awk -v fixture={os.getpid()} \'\n'
            '  { rows[$1] = $0; parents[$1] = $2 }\n'
            '  END {\n'
            '    for (p = fixture; p in parents; p = parents[p]) keep[p] = 1\n'
            '    for (pid in rows) {\n'
            '      for (p = pid; p in parents && p != fixture; p = parents[p]) {}\n'
            '      if (p == fixture || pid in keep) print rows[pid]\n'
            '    }\n'
            "  }' || exit\n"
            f'{start_guard}'
            f'count=0\n'
            f'if [[ -f "{counter}" ]]; then read -r count < "{counter}"; fi\n'
            f'printf "%s\\n" "$((count + 1))" > "{counter}"\n'
            f'printf "980000000 1 S Mon Nov 23 16:00:00 2026 codex\\n"\n'
            f'if (( count >= {first} )); then\n'
            f'  printf "%s 980000000 S Mon Nov 23 16:00:01 2026 worker --token=secret\\n" "{worker}"\n'
            f'fi\n'
        )
        shim.chmod(0o755)
        return counter

    def install_churn_fixture(self, workers='churn', readlink_error=False):
        """Fake agent outside the worktree whose workers never get a readable cwd.

        Returns the log of targeted cwd reads.
        """
        self.simulate_agent_worker_churn(workers=workers)
        real_lsof = shutil.which('lsof')
        targeted = self.bin / 'targeted-reads'
        error = 'p981000000\\ntunknown\\nn/proc/981000000/cwd (readlink: Permission denied)\\n'
        targeted_answer = f'printf "{error}"; exit' if readlink_error else 'exit 1'
        shim = self.bin / 'lsof'
        shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$*" == *" -p "* ]]; then echo read >> "{targeted}"; {targeted_answer}; fi\n'
            f'"{real_lsof}" "$@" || exit\n'
            f'if [[ "$*" == *" -d cwd "* ]]; then printf "p980000000\\ntDIR\\nn%s\\n" "{self.root}"; fi\n'
        )
        shim.chmod(0o755)
        return targeted

    def test_unrelated_worker_churn_allows_removal(self):
        path = self.add_worktree('feature/idle', merged=True)
        targeted = self.install_churn_fixture()
        output = self.run_script('apply', '--local-only')
        self.assertIn(f'removed-worktree={path}', output)
        self.assertFalse(path.exists())
        self.assertGreaterEqual(len(targeted.read_text().splitlines()), 2)

    def assert_worker_with_unverified_cwd_keeps_worktree_and_refs(self, workers, readlink_error=False):
        branch = 'feature/idle'
        path = self.add_worktree(branch, merged=True)
        targeted = self.install_churn_fixture(workers, readlink_error)
        output = self.run_script('apply')
        self.assertIn(
            f'keep-worktree={path} branch={branch} reason=process-churn [981000000:worker<980000000:codex]', output,
        )
        self.assertNotIn('secret', output)
        self.assert_worktree_kept(path, branch)
        self.assertTrue(self.remote_has(branch))
        self.assertGreaterEqual(len(targeted.read_text().splitlines()), 4)

    def test_late_worker_without_cwd_observation_keeps_worktree_and_refs(self):
        self.assert_worker_with_unverified_cwd_keeps_worktree_and_refs('late')

    def test_late_worker_with_cwd_readlink_error_keeps_worktree_and_refs(self):
        self.assert_worker_with_unverified_cwd_keeps_worktree_and_refs('late', readlink_error=True)

    def test_stable_worker_without_cwd_record_keeps_worktree_and_refs(self):
        self.assert_worker_with_unverified_cwd_keeps_worktree_and_refs('stable')

    def test_equivalent_worktree_with_unresolved_churn_reports_keep_reason(self):
        branch = 'feature/c'
        path = self.add_cherry_picked(branch)
        self.install_churn_fixture('late')
        output = self.run_script('apply', '--remove-equivalent')
        self.assertIn(
            f'keep-worktree={path} branch={branch} reason=process-churn [981000000:worker<980000000:codex]', output,
        )
        self.assert_worktree_kept(path, branch)

    def simulate_worker_churn_after_idle_check(self):
        checked = self.bin / 'idle-checked'
        self.simulate_agent_worker_churn(start_at=checked)
        real_lsof = shutil.which('lsof')
        shim = self.bin / 'lsof'
        shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$*" == *" -p "* ]]; then exit 1; fi\n'
            f'if [[ "$*" == *" +D "* ]]; then touch "{checked}"; fi\n'
            f'exec "{real_lsof}" "$@"\n'
        )
        shim.chmod(0o755)

    def test_stale_empty_worktree_reports_churn_at_apply_recheck(self):
        branch = 'feature/stale'
        path = self.add_empty_worktree(branch, days_old=30)
        git(self.repo, 'push', '-q', 'origin', branch)
        self.simulate_worker_churn_after_idle_check()
        output = self.run_script('apply')
        self.assertIn(
            f'skip-worktree={path} branch={branch} reason=process-churn [980000000:codex<980000000:codex]', output,
        )
        self.assertNotIn('secret', output)
        self.assert_worktree_kept(path, branch)
        self.assertTrue(self.remote_has(branch))

    def test_equivalent_worktree_reports_churn_at_apply_recheck(self):
        branch = 'feature/c'
        path = self.add_cherry_picked(branch)
        self.simulate_worker_churn_after_idle_check()
        output = self.run_script('apply', '--remove-equivalent')
        self.assertIn(
            f'skip-worktree={path} branch={branch} reason=process-churn [980000000:codex<980000000:codex]', output,
        )
        self.assertNotIn('secret', output)
        self.assert_worktree_kept(path, branch)

    def test_removes_merged_worktree_with_colon_in_path(self):
        branch = 'feature/colon'
        path = self.add_worktree(branch, merged=True, slug='feature:colon')
        self.assertIn(f'worktrees: {path}:{branch}', self.run_script('scan'))
        self.assertIn(f'removed-worktree={path}', self.run_script('apply'))
        self.assertFalse(path.exists())

    def test_rechecks_new_checkout_before_remote_deletion(self):
        branch = 'feature/late'
        path = self.add_worktree(branch, merged=True)
        git(self.repo, 'worktree', 'remove', str(path))
        agent = self.start_agent('codex', self.root, '--cd', str(path))
        real_git = shutil.which('git')
        shim = self.bin / 'git'
        shim.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$1 $2" == "worktree list" && ! -d "{path}" ]]; then\n'
            f'  "{real_git}" "$@" || exit\n'
            f'  exec "{real_git}" worktree add -q "{path}" "{branch}"\n'
            f'fi\n'
            f'exec "{real_git}" "$@"\n'
        )
        shim.chmod(0o755)
        output = self.run_script('apply', '--remote-only')
        self.assertIn(f'skip-remote={branch} reason=agent-session', output)
        self.assertIsNone(agent.poll())
        self.assert_worktree_kept(path, branch)
        self.assertTrue(self.remote_has(branch))

    def start_term_worker(self, path, *on_term):
        marker = self.bin / 'received-term'
        code = (
            'import pathlib, signal, subprocess, sys, time\n'
            'def handle_term(signum, frame):\n'
            '    if sys.argv[3:]:\n'
            '        subprocess.Popen(sys.argv[3:])\n'
            '    pathlib.Path(sys.argv[2]).touch()\n'
            'signal.signal(signal.SIGTERM, handle_term)\n'
            'print("ready", flush=True)\n'
            'time.sleep(300)\n'
        )
        proc = subprocess.Popen(
            [sys.executable, '-c', code, str(path), str(marker), *on_term],
            cwd=self.root, start_new_session=True, stdout=subprocess.PIPE, text=True,
        )
        self.procs.append(proc)
        with proc.stdout:
            self.assertEqual(proc.stdout.readline().strip(), 'ready')
        return proc, marker

    def test_opt_in_signals_worker_but_preserves_caller_and_ancestors(self):
        branch = 'feature/caller'
        path = self.add_worktree(branch, merged=True)
        worker, marker = self.start_term_worker(path)
        flags = ['--remove-caller-worktree']
        scan = self.run_as_codex(path, 'scan', *flags)
        caller = scan.split('caller=', 1)[1].splitlines()[0]
        processes = [line for line in scan.splitlines() if 'running-processes' in line]
        self.assertEqual(len(processes), 1, scan)
        self.assertEqual(processes[0].split(f'{path}: ', 1)[1].split()[0].split(':')[0], str(worker.pid))
        self.assertEqual(len(processes[0].split(f'{path}: ', 1)[1].split()), 1, scan)
        self.assertNotIn(f'{caller}:', processes[0])
        output = self.run_as_codex(path, 'apply', *flags)
        self.assertIn(f'killed-processes={path}', output)
        self.assertIn(f'removed-worktree={path}', output)
        self.assertTrue(marker.exists())
        self.assertEqual(worker.wait(timeout=10), -signal.SIGKILL)
        self.assertFalse(path.exists())
        self.assertFalse(self.branch_exists(branch))
        self.assertFalse(self.remote_has(branch))

    def test_opt_in_preserves_exclusions_and_independent_agents(self):
        branch = 'feature/caller'
        path = self.add_worktree(branch, merged=True)
        flags = ['--remove-caller-worktree']
        self.run_as_codex(path, 'apply', *flags, '--exclude', str(path))
        self.assertTrue(path.exists())
        agent = self.start_agent('claude', path)
        output = self.run_as_codex(path, 'apply', *flags)
        self.assertIn('reason=agent-session', output)
        self.assertNotIn('killed-processes', output)
        self.assertIsNone(agent.poll())
        self.assert_worktree_kept(path, branch)
        self.assertTrue(self.remote_has(branch))

    def test_late_agent_prevents_kill_and_branch_deletion(self):
        branch = 'feature/late'
        path = self.add_worktree(branch, merged=True)
        recap = self.handoff('repo-feature-late')
        plans = self.plans('repo-feature-late')
        # The child agent stays outside the argv path until TERM launches it.
        launcher = self.bin / 'launch-agent'
        launcher.write_text(
            f'#!/usr/bin/env bash\ncd "{path}"\nexec "{self.agent_stub("codex")}"\n'
        )
        launcher.chmod(0o755)
        worker, marker = self.start_term_worker(path, str(launcher))
        output = self.run_script('apply')
        self.assertTrue(marker.exists())
        self.assertIn(f'skip-worktree={path} branch={branch} reason=agent-session', output)
        self.assertIsNone(worker.poll())
        self.assert_worktree_kept(path, branch)
        self.assertTrue(self.remote_has(branch))
        self.assertTrue(recap.exists())
        self.assertTrue(plans.exists())

    def test_new_leftover_during_grace_period_is_not_sent_kill(self):
        branch = 'feature/late'
        path = self.add_worktree(branch, merged=True)
        launcher = self.bin / 'launch-leftover'
        child_pid = self.bin / 'child-pid'
        launcher.write_text(
            f'#!/usr/bin/env bash\n'
            f'bash -c \'echo $$ > "$2"; sleep 300; true\' worker "{path}" "{child_pid}"\n'
        )
        launcher.chmod(0o755)
        worker, marker = self.start_term_worker(path, str(launcher))
        output = self.run_script('apply')
        self.assertTrue(marker.exists())
        self.assertIn(f'skip-worktree={path} branch={branch} reason=processes-changed', output)
        self.assertIsNone(worker.poll())
        os.kill(int(child_pid.read_text()), 0)
        self.assert_worktree_kept(path, branch)
        self.assertTrue(self.remote_has(branch))

    def test_cwd_discovery_failure_during_grace_period_preserves_refs(self):
        branch = 'feature/late'
        path = self.add_worktree(branch, merged=True)
        worker, marker = self.start_term_worker(path)
        real_lsof = shutil.which('lsof')
        self.assertIsNotNone(real_lsof)
        lsof = self.bin / 'lsof'
        lsof.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ -f "{marker}" ]]; then echo "test: cwd discovery failed" >&2; exit 1; fi\n'
            f'exec "{real_lsof}" "$@"\n'
        )
        lsof.chmod(0o755)
        output = self.run_script('apply')
        self.assertTrue(marker.exists())
        self.assertIn(f'skip-worktree={path} branch={branch} reason=agent-session', output)
        self.assertIsNone(worker.poll())
        self.assert_worktree_kept(path, branch)
        self.assertTrue(self.remote_has(branch))

    def test_keeps_worktree_when_ps_fails(self):
        path = self.add_worktree('feature/a', merged=True)
        ps = self.bin / 'ps'
        ps.write_text('#!/usr/bin/env bash\nexit 1\n')
        ps.chmod(0o755)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn('reason=agent-session', output)
        self.assertTrue(path.exists())
        self.assertTrue(self.remote_has('feature/a'))

    def test_reports_no_processes_for_an_idle_worktree(self):
        self.add_worktree('feature/a', merged=True)
        scan = self.run_script('scan')
        self.assertIn('worktrees:', scan)
        self.assertNotIn('running-processes', scan)
        self.assertNotIn('killed-processes', self.run_script('apply'))

    def test_deletes_merged_remote_branch_when_open_prs_are_known(self):
        self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn('deleted-remote=feature/a', output)
        self.assertFalse(self.remote_has('feature/a'))

    def test_keeps_remote_branches_when_open_pr_lookup_fails(self):
        self.add_worktree('feature/a', merged=True)

        scan = self.run_script('scan', GH_OPEN_FAIL='1')
        self.assertIn('open-prs-unknown', scan)
        self.assertNotIn('remote: feature/a', scan)

        output = self.run_script('apply', GH_OPEN_FAIL='1')
        self.assertIn('skip-remote-all reason=open-prs-unknown', output)
        self.assertTrue(self.remote_has('feature/a'))
        self.assertIn('deleted-local=feature/a', output)

    def test_keeps_remote_branch_with_open_pr(self):
        self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', GH_OPEN_BRANCHES='feature/a')
        self.assertNotIn('deleted-remote=feature/a', output)
        self.assertTrue(self.remote_has('feature/a'))

    def test_dirty_worktree_reports_counts_and_untracked_files_and_is_kept(self):
        path = self.add_worktree('feature/d', merged=True)
        (path / 'work.txt').write_text('edited\n')
        (path / 'notes.md').write_text('notes\n')

        scan = self.run_script('scan')
        self.assertIn('dirty-worktree', scan)
        self.assertIn('[tracked=1 untracked=1: notes.md]', scan)

        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn('reason=uncommitted-changes [tracked=1 untracked=1: notes.md]', output)
        self.assertTrue(path.exists())
        self.assertIn('feature/d', git(self.repo, 'branch', '--list', 'feature/d'))
        self.assertTrue(self.remote_has('feature/d'))

    def test_remote_only_keeps_remote_of_dirty_worktree(self):
        path = self.add_worktree('feature/d', merged=True)
        (path / 'work.txt').write_text('edited\n')
        output = self.run_script('apply', '--remote-only', GH_OPEN_BRANCHES='')
        self.assertNotIn('deleted-remote=feature/d', output)
        self.assertTrue(self.remote_has('feature/d'))

    def test_remote_default_branch_is_never_deleted(self):
        git(self.repo, 'branch', 'live+1', 'main')
        git(self.repo, 'push', '-q', 'origin', 'live+1')
        git(self.repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/live+1')
        self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn('deleted-remote=feature/a', output)
        self.assertTrue(self.branch_exists('live+1'))
        self.assertTrue(self.remote_has('live+1'))

    def test_long_lived_branches_are_never_deleted(self):
        names = ['staging', 'production', 'gh-pages', 'release/1.0', 'hotfix/x', 'support/1']
        for name in names:
            git(self.repo, 'branch', name, 'main')
            git(self.repo, 'push', '-q', 'origin', name)
        self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn('deleted-remote=feature/a', output)
        for name in names:
            self.assertTrue(self.branch_exists(name), name)
            self.assertTrue(self.remote_has(name), name)

    def test_detached_main_checkout_still_cleans_merged_local_branches(self):
        git(self.repo, 'branch', 'feature/ancestor', 'main')
        git(self.repo, 'checkout', '-q', '-b', 'feature/squashed')
        (self.repo / 'squashed.txt').write_text('s\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'squashed work')
        head = git(self.repo, 'rev-parse', 'HEAD').strip()
        git(self.repo, 'checkout', '-q', 'main')
        git(self.repo, 'merge', '-q', '--squash', 'feature/squashed')
        self.commit_on_main('squashed work (#5)', 'moved.txt')
        merge = git(self.repo, 'rev-parse', 'HEAD').strip()
        git(self.repo, 'checkout', '-q', '--detach')
        # GNU grep (CI) accepts an empty alternative that BSD grep (macOS) rejects.
        shim = self.bin / 'grep'
        shim.write_text(
            '#!/usr/bin/env bash\n'
            'for arg in "$@"; do\n'
            '  [[ "$arg" != *"|)"* ]] || { echo "grep: empty (sub)expression" >&2; exit 2; }\n'
            'done\n'
            f'exec "{shutil.which("grep")}" "$@"\n')
        shim.chmod(0o755)
        merged = '\x1f'.join(['feature/squashed', head, merge, '5', 'squashed work'])
        env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'GH_MERGED_PRS': merged}

        scan = subprocess.run(
            [shutil.which('bash'), str(SCRIPT), 'scan', str(self.root)],
            env=env, text=True, capture_output=True)
        self.assertEqual(scan.returncode, 0, scan.stdout + scan.stderr)
        self.assertNotIn('empty (sub)expression', scan.stderr)
        self.assertIn('feature/ancestor', scan.stdout)
        self.assertIn('feature/squashed', scan.stdout)

        output = self.run_script('apply', GH_MERGED_PRS=merged)
        self.assertIn('deleted-local=feature/ancestor', output)
        self.assertIn('deleted-local=feature/squashed', output)

    def test_current_branch_with_regex_characters_is_never_a_candidate(self):
        git(self.repo, 'branch', 'feature/other', 'main')
        git(self.repo, 'checkout', '-q', '-b', 'feature/c++')
        output = self.run_script('apply')
        self.assertIn('deleted-local=feature/other', output)
        self.assertNotIn('feature/c++', output)
        self.assertTrue(self.branch_exists('feature/c++'))

    def add_cherry_picked(self, branch='feature/c'):
        path = self.add_worktree(branch, merged=False)
        self.commit_on_main('trunk moves on', 'moved.txt')
        git(self.repo, 'cherry-pick', branch)
        git(self.repo, 'push', '-q', 'origin', 'main')
        return path

    def test_equivalent_worktree_needs_the_flag_to_be_removed(self):
        path = self.add_cherry_picked()
        scan = self.run_script('scan')
        self.assertIn(f'worktree-equivalent (content on trunk, removable with --remove-equivalent): {path}:feature/c', scan)
        output = self.run_script('apply')
        self.assertIn('reason=equivalent-not-enabled', output)
        self.assert_worktree_kept(path, 'feature/c')
        output = self.run_script('apply', '--remove-equivalent')
        self.assertIn(f'removed-worktree={path} reason=content-on-trunk', output)
        self.assertIn('deleted-local=feature/c reason=content-on-trunk', output)
        self.assertFalse(path.exists())
        self.assertFalse(self.branch_exists('feature/c'))

    def test_reworked_content_is_never_equivalent(self):
        path = self.add_worktree('feature/r', merged=False)
        self.commit_on_main('trunk moves on', 'moved.txt')
        git(self.repo, 'cherry-pick', 'feature/r')
        (path / 'work.txt').write_text('reworked after the pick\n')
        git(path, 'commit', '-qam', 'rework')
        git(self.repo, 'push', '-q', 'origin', 'main')
        self.assertNotIn('worktree-equivalent', self.run_script('scan'))
        self.run_script('apply', '--remove-equivalent')
        self.assert_worktree_kept(path, 'feature/r')

    def test_equivalent_worktree_with_changes_is_kept(self):
        path = self.add_cherry_picked()
        (path / 'work.txt').write_text('edited\n')
        self.run_script('apply', '--remove-equivalent')
        self.assert_worktree_kept(path, 'feature/c')

    def test_equivalent_worktree_with_open_pr_or_unknown_pr_state_is_kept(self):
        path = self.add_cherry_picked()
        self.run_script('apply', '--remove-equivalent', GH_OPEN_BRANCHES='feature/c\n')
        self.assert_worktree_kept(path, 'feature/c')
        self.run_script('apply', '--remove-equivalent', GH_OPEN_FAIL='1')
        self.assert_worktree_kept(path, 'feature/c')

    def test_equivalent_worktree_in_use_is_kept(self):
        path = self.add_cherry_picked()
        proc = self.start_process(path)
        self.run_script('apply', '--remove-equivalent')
        self.assert_worktree_kept(path, 'feature/c')
        self.assertIsNone(proc.poll())

    def test_equivalent_detached_head_is_removed_with_the_flag(self):
        path = self.repo / '.worktrees' / 'detached'
        git(self.repo, 'worktree', 'add', '-q', '--detach', str(path), 'main')
        (path / 'd.txt').write_text('d\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', 'detached work')
        sha = git(path, 'rev-parse', 'HEAD').strip()
        # Move trunk first so the cherry-pick yields a distinct commit, not the same SHA.
        (self.repo / 'other.txt').write_text('o\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'other')
        git(self.repo, 'cherry-pick', sha)
        git(self.repo, 'push', '-q', 'origin', 'main')
        self.assertIn('worktree-equivalent', self.run_script('scan'))
        self.run_script('apply')
        self.assertTrue(path.exists())
        output = self.run_script('apply', '--remove-equivalent')
        self.assertIn(f'removed-worktree={path} reason=content-on-trunk', output)

    def test_fresh_detached_head_at_trunk_is_kept(self):
        path = self.repo / '.worktrees' / 'fresh-detached'
        git(self.repo, 'worktree', 'add', '-q', '--detach', str(path), 'main')
        self.run_script('apply', '--remove-equivalent')
        self.assertTrue(path.exists())

    def test_long_lived_branch_worktree_at_trunk_is_kept(self):
        path = self.repo / '.worktrees' / 'develop-wt'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'develop', str(path), 'main')
        self.run_script('apply', '--remove-equivalent')
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('develop'))

    def test_excluded_equivalent_worktree_is_kept_by_path_sha_and_branch(self):
        path = self.add_cherry_picked()
        for exclude in (self.unresolved(path), 'feature/c'):
            self.run_script('apply', '--remove-equivalent', '--exclude', exclude)
            self.assert_worktree_kept(path, 'feature/c')
        det = self.repo / '.worktrees' / 'det'
        git(self.repo, 'worktree', 'add', '-q', '--detach', str(det), 'main')
        (det / 'e.txt').write_text('e\n')
        git(det, 'add', '.')
        git(det, 'commit', '-q', '-m', 'det work')
        sha = git(det, 'rev-parse', 'HEAD').strip()
        git(self.repo, 'cherry-pick', sha)
        git(self.repo, 'push', '-q', 'origin', 'main')
        self.run_script('apply', '--remove-equivalent', '--exclude', sha)
        self.assertTrue(det.exists())

    def test_deletions_only_worktree_is_labelled_and_still_protected(self):
        path = self.add_worktree('feature/d', merged=True)
        (path / 'work.txt').unlink()

        scan = self.run_script('scan')
        self.assertIn('[tracked=1 (deletions only) untracked=0]', scan)

        output = self.run_script('apply')
        self.assertIn('reason=uncommitted-changes', output)
        self.assertTrue(path.exists())

    def commit_on_main(self, subject, filename):
        (self.repo / filename).write_text(f'{subject}\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', subject)
        git(self.repo, 'push', '-q', 'origin', 'main')

    def assert_worktree_kept(self, path, branch):
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists(branch))

    def test_unmerged_worktree_is_reported_and_kept(self):
        path = self.add_worktree('feature/u', merged=False)
        scan = self.run_script('scan')
        self.assertIn('unmerged-worktree (not proven merged, never removed)', scan)
        self.assertIn('ahead=1 pushed=no pr=none', scan)
        output = self.run_script('apply')
        self.assertIn(f'keep-worktree={path} branch=feature/u reason=unmerged-worktree', output)
        self.assertIn('kept-unmerged=1', output)
        self.assertNotIn('skipped=1', output)
        self.assert_worktree_kept(path, 'feature/u')

    def test_unmerged_worktree_reports_push_and_pr_state(self):
        path = self.add_worktree('feature/p', merged=False)
        git(self.repo, 'push', '-q', 'origin', 'feature/p')
        git(self.repo, 'branch', '-q', '--set-upstream-to=origin/main', 'feature/p')
        scan = self.run_script('scan', GH_OPEN_PRS='feature/p\t12')
        self.assertIn('pushed=yes pr=#12', scan)
        (path / 'more.txt').write_text('more\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', 'local only')
        scan = self.run_script('scan', GH_OPEN_PRS='feature/p\t12')
        self.assertIn('pushed=partial:1 pr=#12', scan)

    def test_squash_under_another_name_is_hinted_and_kept(self):
        path = self.add_worktree('feature/s', merged=False)
        self.commit_on_main('work on feature/s (#39)', 'other.txt')
        scan = self.run_script('scan')
        self.assertIn('likely-superseded-by=#39', scan)
        output = self.run_script('apply')
        self.assertIn(f'keep-worktree={path} branch=feature/s reason=unmerged-worktree', output)
        self.assertIn('likely-superseded-by=#39', output)
        self.assert_worktree_kept(path, 'feature/s')

    def test_merged_pr_title_gives_the_hint(self):
        self.add_worktree('feature/t', merged=False)
        sep = '\x1f'
        merged = sep.join(['elsewhere', 'a' * 40, 'b' * 40, '77', 'work on feature/t'])
        scan = self.run_script('scan', GH_MERGED_PRS=merged)
        self.assertIn('likely-superseded-by=#77', scan)

    def test_cherry_picked_content_is_flagged_and_kept(self):
        path = self.add_worktree('feature/c', merged=False)
        self.commit_on_main('trunk moves on', 'moved.txt')
        git(self.repo, 'cherry-pick', 'feature/c')
        git(self.repo, 'push', '-q', 'origin', 'main')
        scan = self.run_script('scan')
        self.assertIn('content-on-trunk=yes', scan)
        self.run_script('apply')
        self.assert_worktree_kept(path, 'feature/c')

    def test_excluded_branch_is_not_reported_as_unmerged(self):
        self.add_worktree('feature/x', merged=False)
        scan = self.run_script('scan', '--exclude', 'feature/x')
        self.assertNotIn('unmerged-worktree (', scan)

    def start_operation(self, checkout, kind):
        if kind == 'bisect':
            git(checkout, 'bisect', 'start', 'HEAD', 'HEAD~2')
            return
        # Replaying the branch's commit onto a conflicting one stops the rebase mid-way.
        other = self.root / f'other-{kind}'
        git(self.repo, 'worktree', 'add', '-q', '-b', f'other-{kind}', str(other), 'main~1')
        (other / 'work.txt').write_text('other\n')
        git(other, 'add', '.')
        git(other, 'commit', '-q', '-m', 'conflicting work')
        # The apply backend needs a committer identity, or it aborts and leaves no rebase state.
        result = subprocess.run(
            ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
             'rebase', f'--{kind}', '--onto', f'other-{kind}', 'HEAD~1'],
            cwd=checkout, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_operation_keeps_branch(self, kind, main_checkout):
        self.commit_on_main('earlier work', 'earlier.txt')
        path = self.add_worktree('feature/w', merged=True)
        checkout = path
        if main_checkout:
            git(self.repo, 'worktree', 'remove', str(path))
            git(self.repo, 'checkout', '-q', 'feature/w')
            checkout = self.repo
        self.start_operation(checkout, kind)
        self.assertEqual(git(checkout, 'branch', '--show-current').strip(), '')
        output = self.run_script('apply', '--remove-equivalent', GH_OPEN_BRANCHES='')
        self.assertTrue(self.remote_has('feature/w'), output)
        self.assertTrue(self.branch_exists('feature/w'), output)
        self.assertTrue(checkout.exists(), output)
        if not main_checkout:
            self.assertIn(f'keep-worktree={path} ', output)
            self.assertIn('reason=git-operation', output)

    def test_branch_being_rebased_by_merge_is_kept(self):
        self.assert_operation_keeps_branch('merge', main_checkout=False)

    def test_branch_being_rebased_by_apply_is_kept(self):
        self.assert_operation_keeps_branch('apply', main_checkout=False)

    def test_branch_being_bisected_is_kept(self):
        self.assert_operation_keeps_branch('bisect', main_checkout=False)

    def test_branch_being_rebased_by_merge_in_the_main_checkout_is_kept(self):
        self.assert_operation_keeps_branch('merge', main_checkout=True)

    def test_branch_being_rebased_by_apply_in_the_main_checkout_is_kept(self):
        self.assert_operation_keeps_branch('apply', main_checkout=True)

    def test_branch_being_bisected_in_the_main_checkout_is_kept(self):
        self.assert_operation_keeps_branch('bisect', main_checkout=True)

    def test_branch_updated_by_a_stacked_rebase_is_kept(self):
        path = self.add_worktree('feature/lower', merged=True)
        git(path, 'checkout', '-q', '-b', 'feature/upper')
        (path / 'upper.txt').write_text('upper\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', 'upper work')
        subprocess.run(['git', 'rebase', '-q', '--update-refs', '--exec', 'false', 'main~1'],
                       cwd=path, capture_output=True)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertTrue(self.remote_has('feature/lower'), output)
        self.assertTrue(self.branch_exists('feature/lower'), output)

    def test_rebase_started_after_the_scan_keeps_the_remote(self):
        self.commit_on_main('earlier work', 'earlier.txt')
        git(self.repo, 'branch', 'feature/late', 'main')
        git(self.repo, 'push', '-q', 'origin', 'main', 'feature/late')
        late = self.root / 'late'
        # Starts the rebase at the second worktree listing, the one just before the remote deletion.
        shim = self.bin / 'git'
        real = shutil.which('git')
        shim.write_text(
            '#!/usr/bin/env bash\n'
            'if [[ "$1 $2" == "worktree list" ]]; then\n'
            f'  echo x >>"{self.root}/listings"\n'
            f'  if [[ $(wc -l <"{self.root}/listings") -eq 2 ]]; then\n'
            f'    "{real}" worktree add -q "{late}" feature/late\n'
            f'    "{real}" -C "{late}" rebase -q --exec false HEAD~1 >/dev/null 2>&1\n'
            '  fi\n'
            'fi\n'
            f'exec "{real}" "$@"\n')
        shim.chmod(0o755)
        output = self.run_script('apply', '--remote-only', GH_OPEN_BRANCHES='')
        self.assertIn('skip-remote=feature/late reason=git-operation', output)
        self.assertTrue(self.remote_has('feature/late'), output)

    def assert_switched_checkout_is_kept(self, kind):
        self.commit_on_main('earlier work', 'earlier.txt')
        path = self.add_worktree('feature/a', merged=True)
        git(self.repo, 'branch', 'feature/b', 'main')
        git(self.repo, 'push', '-q', 'origin', 'feature/b')
        self.start_operation(path, kind)
        git(path, 'reset', '-q', '--hard')
        git(path, 'checkout', '-q', 'feature/b')
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'keep-worktree={path} branch=feature/b reason=git-operation', output)
        self.assertTrue(path.exists(), output)
        for branch in ('feature/a', 'feature/b'):
            self.assertTrue(self.remote_has(branch), output)
            self.assertTrue(self.branch_exists(branch), output)

    def test_checkout_switched_away_during_a_rebase_is_kept(self):
        self.assert_switched_checkout_is_kept('merge')

    def test_checkout_switched_away_during_a_bisect_is_kept(self):
        self.assert_switched_checkout_is_kept('bisect')

    def test_bisect_started_after_the_scan_keeps_the_worktree(self):
        self.commit_on_main('earlier work', 'earlier.txt')
        first = self.add_worktree('feature/a', merged=True)
        second = self.add_worktree('feature/b', merged=True)
        shim = self.bin / 'git'
        real = shutil.which('git')
        # Starts the bisect while the first worktree is being removed.
        shim.write_text(
            '#!/usr/bin/env bash\n'
            f'if [[ "$*" == *"worktree remove"*"{first.name}"* ]]; then\n'
            f'  "{real}" -C "{second}" bisect start HEAD HEAD~2 >/dev/null 2>&1\n'
            'fi\n'
            f'exec "{real}" "$@"\n')
        shim.chmod(0o755)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'skip-worktree={second} branch=feature/b reason=git-operation', output)
        self.assertTrue(second.exists(), output)
        self.assertTrue(self.remote_has('feature/b'), output)

    def test_broken_linked_worktree_does_not_block_the_repository(self):
        self.commit_on_main('earlier work', 'earlier.txt')
        broken = self.root / 'broken'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature/broken', str(broken), 'main')
        git(self.repo, 'push', '-q', 'origin', 'main', 'feature/broken')
        self.start_operation(broken, 'bisect')
        (broken / '.git').unlink()
        git(self.repo, 'branch', 'feature/done', 'main')
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertNotIn('worktree-list-failed', output)
        self.assertFalse(self.branch_exists('feature/done'), output)
        self.assertTrue(self.remote_has('feature/broken'), output)

    def test_detached_head_worktree_is_reported(self):
        path = self.repo / '.worktrees' / 'detached'
        git(self.repo, 'worktree', 'add', '-q', '--detach', str(path), 'main')
        (path / 'd.txt').write_text('d\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', 'detached work')
        sha = git(path, 'rev-parse', '--short=7', 'HEAD').strip()
        scan = self.run_script('scan')
        self.assertIn(f'{path}:(detached {sha})', scan)
        self.assertIn('ahead=1 pushed=no', scan)
        self.run_script('apply')
        self.assertTrue(path.exists())

    def unresolved(self, path):
        # The temp dir as spelled before resolve() (on macOS /var/... for /private/var/...), plus a trailing slash.
        return str(Path(self.tmp.name) / path.relative_to(Path(self.tmp.name).resolve())) + '/'

    def test_excluded_detached_worktree_path_is_not_reported(self):
        path = self.repo / '.worktrees' / 'detached'
        git(self.repo, 'worktree', 'add', '-q', '--detach', str(path), 'main')
        scan = self.run_script('scan', '--exclude', self.unresolved(path))
        self.assertNotIn('unmerged-worktree (', scan)
        output = self.run_script('apply', '--exclude', self.unresolved(path))
        self.assertIn('kept-unmerged=0', output)
        self.assertTrue(path.exists())

    def test_excluded_worktree_path_protects_its_merged_branch(self):
        path = self.add_worktree('feature/a', merged=True)
        scan = self.run_script('scan', '--exclude', self.unresolved(path), GH_OPEN_BRANCHES='')
        self.assertNotIn('feature/a', scan)
        output = self.run_script('apply', '--exclude', self.unresolved(path), GH_OPEN_BRANCHES='')
        self.assertNotIn('feature/a', output)
        self.assert_worktree_kept(path, 'feature/a')
        self.assertTrue(self.remote_has('feature/a'))

    def test_excluded_path_of_a_deleted_worktree_protects_its_branch(self):
        path = self.add_worktree('feature/a', merged=True)
        excluded = self.unresolved(path)
        shutil.rmtree(path)
        output = self.run_script('apply', '--exclude', excluded, GH_OPEN_BRANCHES='')
        self.assertNotIn('feature/a', output)
        self.assertTrue(self.branch_exists('feature/a'))
        self.assertTrue(self.remote_has('feature/a'))

    def test_relative_exclude_is_a_branch_name(self):
        path = self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', '--exclude', 'repo/.worktrees/feature-a', GH_OPEN_BRANCHES='')
        self.assertIn(f'removed-worktree={path}', output)

    def test_unmerged_worktree_reports_dirty_state(self):
        path = self.add_worktree('feature/dp', merged=False)
        (path / 'scratch.txt').write_text('s\n')
        scan = self.run_script('scan')
        self.assertIn('unmerged-worktree', scan)
        self.assertIn('scratch.txt', scan)

    def test_repo_with_only_unmerged_worktree_is_not_clean(self):
        self.add_worktree('feature/only', merged=False)
        scan = self.run_script('scan')
        self.assertIn('clean=0', scan)
        self.assertIn('unmerged-worktrees=1', scan)

    def common_dir(self):
        return git(self.repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip()

    def store(self):
        digest = subprocess.run(['git', 'hash-object', '--stdin'], input=self.common_dir(),
                                text=True, capture_output=True, check=True).stdout.strip()[:12]
        path = self.home / '.local' / 'share' / 'agent-config' / 'repos' / digest
        path.mkdir(parents=True, exist_ok=True)
        return path

    def handoff(self, name, days_old=0, legacy=False):
        base = self.repo / '.git' if legacy else self.store()
        path = base / f'agent-handoff-{name}.md'
        path.write_text('recap\n')
        stamp = time.time() - days_old * 86400
        os.utime(path, (stamp, stamp))
        return path

    def test_merged_branch_handoff_is_removed_with_its_branch(self):
        self.add_worktree('feature/a', merged=True)
        recap = self.handoff('repo-feature-a')
        scan = self.run_script('scan', GH_OPEN_BRANCHES='')
        self.assertIn(f'stale-handoff (recap or plans of a gone branch', scan)
        self.assertIn(f'{recap} [branch-deleted-on-apply]', scan)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn('deleted-local=feature/a', output)
        self.assertIn(f'deleted-handoff={recap} reason=branch-gone', output)
        self.assertIn('deleted-handoffs=1', output)
        self.assertFalse(recap.exists())

    def plans(self, name, legacy=False):
        path = (self.repo / '.git' if legacy else self.store()) / 'agent-plans' / name
        (path / 'nested').mkdir(parents=True)
        (path / 'nested' / 'topic.md').write_text('plan\n')
        return path

    def test_plans_of_a_merged_branch_are_removed_with_its_branch(self):
        path = self.add_worktree('feature/a', merged=True)
        plans = self.plans('repo-feature-a')
        self.assertIn(f'{plans} [branch-deleted-on-apply]', self.run_script('scan', GH_OPEN_BRANCHES=''))
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'removed-worktree={path}', output)
        self.assertIn(f'deleted-handoff={plans} reason=branch-gone', output)
        self.assertFalse(plans.exists())

    def test_legacy_git_dir_recap_and_plans_are_removed_with_their_branch(self):
        self.add_worktree('feature/a', merged=True)
        recap = self.handoff('repo-feature-a', legacy=True)
        plans = self.plans('repo-feature-a', legacy=True)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'deleted-handoff={recap} reason=branch-gone', output)
        self.assertIn(f'deleted-handoff={plans} reason=branch-gone', output)
        self.assertFalse(recap.exists() or plans.exists())

    def test_marker_is_written_on_apply_only(self):
        self.handoff('repo-main')
        marker = self.store() / 'git-common-dir'
        self.run_script('scan', GH_OPEN_BRANCHES='')
        self.assertFalse(marker.exists())
        self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertEqual(marker.read_text().strip(), self.common_dir())

    def orphan_store(self, marker=True):
        orphan = self.home / '.local' / 'share' / 'agent-config' / 'repos' / 'abcdef012345'
        (orphan / 'agent-plans' / 'gone-x').mkdir(parents=True)
        if marker:
            (orphan / 'git-common-dir').write_text(str(self.root / 'deleted' / '.git') + '\n')
        return orphan

    def test_store_of_a_deleted_repository_is_removed(self):
        orphan = self.orphan_store()
        scan = self.run_script('scan', GH_OPEN_BRANCHES='')
        self.assertIn(f'{orphan} [repo-gone-on-apply]', scan)
        self.assertTrue(orphan.exists())
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'deleted-handoff={orphan} reason=repo-gone', output)
        self.assertFalse(orphan.exists())

    def test_store_without_marker_or_with_keep_handoffs_is_kept(self):
        unmarked = self.orphan_store(marker=False)
        self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertTrue(unmarked.exists())
        (unmarked / 'git-common-dir').write_text(str(self.root / 'deleted' / '.git') + '\n')
        self.run_script('apply', '--keep-handoffs', GH_OPEN_BRANCHES='')
        self.assertTrue(unmarked.exists())

    def test_store_whose_repository_parent_is_missing_is_kept(self):
        orphan = self.orphan_store()
        (orphan / 'git-common-dir').write_text(str(self.home / 'unmounted' / 'repo' / '.git') + '\n')
        self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertTrue(orphan.exists())

    def test_plans_of_a_branch_only_on_origin_are_kept(self):
        self.add_worktree('feature/pushed', merged=False)
        git(self.repo, 'push', '-q', 'origin', 'feature/pushed')
        git(self.repo, 'worktree', 'remove', str(self.repo / '.worktrees' / 'feature-pushed'))
        git(self.repo, 'branch', '-D', 'feature/pushed')
        plans = self.plans('repo-feature-pushed')
        recap = self.handoff('repo-feature-pushed')
        self.assertNotIn('stale-handoff', self.run_script('scan', GH_OPEN_BRANCHES=''))
        self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertTrue(plans.exists())
        self.assertTrue(recap.exists())

    def test_plans_of_live_or_excluded_branches_are_kept(self):
        self.add_worktree('feature/wip', merged=False)
        live = self.plans('repo-feature-wip')
        orphan = self.plans('repo-feature-gone')
        self.run_script('apply', '--exclude', str(orphan))
        self.assertTrue(live.exists())
        self.assertTrue(orphan.exists())
        self.run_script('apply', '--keep-handoffs')
        self.assertTrue(orphan.exists())
        self.run_script('apply')
        self.assertFalse(orphan.exists())

    def test_only_path_limits_cleanup_to_the_targeted_worktree(self):
        target = self.add_worktree('feature/a', merged=True)
        other = self.add_worktree('feature/b', merged=True)
        git(self.repo, 'branch', 'feature/c')
        git(self.repo, 'push', '-q', 'origin', 'feature/c')
        recap = self.handoff('repo-feature-a')
        orphan = self.handoff('repo-feature-gone')
        trunk_recap = self.handoff('repo-main', days_old=30)
        output = self.run_script('apply', '--only-path', str(target), GH_OPEN_BRANCHES='')
        self.assertIn(f'removed-worktree={target}', output)
        self.assertFalse(target.exists())
        self.assertFalse(self.branch_exists('feature/a'))
        self.assertFalse(self.remote_has('feature/a'))
        self.assertFalse(recap.exists())
        self.assertTrue(other.exists())
        self.assertTrue(self.branch_exists('feature/b'))
        self.assertTrue(self.remote_has('feature/b'))
        self.assertTrue(self.branch_exists('feature/c'))
        self.assertTrue(self.remote_has('feature/c'))
        self.assertTrue(orphan.exists())
        self.assertTrue(trunk_recap.exists())
        self.assertNotIn(str(other), output)

    def test_only_path_keeps_an_unremovable_target_with_its_reason(self):
        unmerged = self.add_worktree('feature/open', merged=False)
        output = self.run_script('apply', '--only-path', str(unmerged), GH_OPEN_BRANCHES='')
        self.assertIn(f'keep-worktree={unmerged} branch=feature/open reason=unmerged-worktree', output)
        dirty = self.add_worktree('feature/dirty', merged=True)
        (dirty / 'notes.txt').write_text('draft\n')
        output = self.run_script('apply', '--only-path', str(dirty), GH_OPEN_BRANCHES='')
        self.assertIn(f'skip-worktree={dirty} branch=feature/dirty reason=uncommitted-changes', output)
        busy = self.add_worktree('feature/busy', merged=True)
        agent = self.start_agent('claude', busy)
        output = self.run_script('apply', '--only-path', str(busy), GH_OPEN_BRANCHES='')
        self.assertIn(f'keep-worktree={busy} branch=feature/busy reason=agent-session', output)
        self.assertIsNone(agent.poll())
        for path in (unmerged, dirty, busy):
            self.assertTrue(path.exists())

    def test_only_path_skips_repos_without_the_target(self):
        other = self.root / 'other'
        git(self.root, 'clone', '-q', str(self.origin), str(other))
        target = self.add_worktree('feature/a', merged=True)
        git(other, 'fetch', '-q')
        git(other, 'branch', '-q', 'feature/a', 'origin/feature/a')
        output = self.run_script('apply', '--only-path', str(target), GH_OPEN_BRANCHES='')
        self.assertNotIn('repo=other', output)
        self.assertTrue(bool(git(other, 'branch', '--list', 'feature/a').strip()))

    def test_only_path_needs_an_absolute_path(self):
        result = subprocess.run(
            [shutil.which('bash'), str(SCRIPT), 'scan', str(self.root), '--only-path', 'relative/wt'],
            env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}'}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('--only-path needs an absolute path', result.stderr)

    def test_min_idle_minutes_keeps_a_just_created_merged_worktree(self):
        path = self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', '--min-idle-minutes', '60', GH_OPEN_BRANCHES='')
        self.assertIn(f'keep-worktree={path} branch=feature/a reason=recent', output)
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feature/a'))
        self.assertTrue(self.remote_has('feature/a'))
        scan = self.run_script('scan', '--min-idle-minutes', '060')
        self.assertIn(f'recent (active within 60m, worktree and branch kept): {path}:feature/a', scan)

    def test_without_min_idle_minutes_a_just_created_merged_worktree_is_removed(self):
        path = self.add_worktree('feature/a', merged=True)
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn(f'removed-worktree={path}', output)
        self.assertFalse(path.exists())

    def test_min_idle_minutes_rejects_an_invalid_value(self):
        result = subprocess.run(
            [shutil.which('bash'), str(SCRIPT), 'scan', str(self.root), '--min-idle-minutes', '-1'],
            env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}'}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('--min-idle-minutes needs a non-negative integer', result.stderr)

    def test_keeps_worktree_referenced_with_an_at_sign_by_an_agent(self):
        path = self.add_worktree('feature/a', merged=True)
        self.assert_session_kept(path, 'feature/a', self.start_agent('claude', self.root, f'@{path}/work.txt'))

    def test_handoff_of_a_live_branch_is_kept(self):
        self.add_worktree('feature/wip', merged=False)
        recap = self.handoff('repo-feature-wip', days_old=30)
        self.assertNotIn('stale-handoff', self.run_script('scan'))
        self.run_script('apply')
        self.assertTrue(recap.exists())

    def test_handoff_of_a_protected_merged_branch_is_kept(self):
        path = self.add_worktree('feature/dirty', merged=True)
        (path / 'scratch.txt').write_text('s\n')
        recap = self.handoff('repo-feature-dirty')
        self.assertNotIn('stale-handoff', self.run_script('scan'))
        self.run_script('apply')
        self.assertTrue(recap.exists())

    def test_orphan_handoffs_are_removed_in_both_name_formats(self):
        current = self.handoff('repo-feature-gone')
        legacy = self.handoff('fix-gone')
        scan = self.run_script('scan')
        self.assertIn(f'{current} [branch-gone]', scan)
        self.assertIn(f'{legacy} [branch-gone]', scan)
        self.run_script('apply')
        self.assertFalse(current.exists())
        self.assertFalse(legacy.exists())

    def test_trunk_and_detached_handoffs_expire_by_age(self):
        recent = self.handoff('repo-main', days_old=1)
        old = self.handoff('repo-detached-abc1234', days_old=8)
        legacy_old = self.handoff('main', days_old=8)
        scan = self.run_script('scan')
        self.assertNotIn(str(recent), scan)
        self.assertIn(f'{old} [older-than-7d]', scan)
        self.assertIn(f'{legacy_old} [older-than-7d]', scan)
        self.assertNotIn('stale-handoff', self.run_script('scan', '--handoff-days', '30'))
        self.run_script('apply')
        self.assertTrue(recent.exists())
        self.assertFalse(old.exists())
        self.assertFalse(legacy_old.exists())

    def test_task_handoffs_follow_their_branch_rules(self):
        self.add_worktree('feature/wip', merged=False)
        trunk_recent = self.handoff('repo-develop.task-585', days_old=1)
        trunk_old = self.handoff('repo-main.task-fix-login', days_old=8)
        detached_old = self.handoff('repo-detached-abc1234.task-592', days_old=8)
        live = self.handoff('repo-feature-wip.task-585', days_old=30)
        gone = self.handoff('repo-feature-gone.task-585')
        scan = self.run_script('scan')
        self.assertNotIn(str(trunk_recent), scan)
        self.assertNotIn(str(live), scan)
        self.assertIn(f'{trunk_old} [older-than-7d]', scan)
        self.assertIn(f'{detached_old} [older-than-7d]', scan)
        self.assertIn(f'{gone} [branch-gone]', scan)
        self.run_script('apply')
        self.assertTrue(trunk_recent.exists())
        self.assertTrue(live.exists())
        self.assertFalse(trunk_old.exists())
        self.assertFalse(detached_old.exists())
        self.assertFalse(gone.exists())

    def test_excluded_handoff_path_and_branch_are_kept(self):
        by_path = self.handoff('repo-feature-gone')
        by_branch = self.handoff('repo-feature-other')
        excluded = str(Path(self.tmp.name) / by_path.relative_to(Path(self.tmp.name).resolve()))
        output = self.run_script('apply', '--exclude', excluded, '--exclude', 'feature/other')
        self.assertIn('deleted-handoffs=0', output)
        self.assertTrue(by_path.exists())
        self.assertTrue(by_branch.exists())

    def test_keep_handoffs_and_remote_only_never_remove_recaps(self):
        recap = self.handoff('repo-feature-gone')
        for flag in ('--keep-handoffs', '--remote-only'):
            self.assertNotIn('stale-handoff', self.run_script('scan', flag))
            self.run_script('apply', flag)
            self.assertTrue(recap.exists())

    def test_handoff_days_must_be_an_integer(self):
        result = subprocess.run(
            [shutil.which('bash'), str(SCRIPT), 'scan', str(self.root), '--handoff-days', 'x'],
            text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--handoff-days needs a non-negative integer', result.stderr)

    def test_handoff_days_with_a_leading_zero_is_decimal(self):
        old = self.handoff('repo-main', days_old=9)
        self.assertIn(f'{old} [older-than-8d]', self.run_script('scan', '--handoff-days', '08'))

    def test_handoff_with_a_foreign_repo_prefix_of_a_live_branch_is_kept(self):
        self.add_worktree('feature/wip', merged=False)
        recap = self.handoff('old-name-feature-wip')
        orphan = self.handoff('old-name-feature-gone')
        scan = self.run_script('scan')
        self.assertNotIn(str(recap), scan)
        self.assertIn(f'{orphan} [branch-gone]', scan)
        self.run_script('apply')
        self.assertTrue(recap.exists())
        self.assertFalse(orphan.exists())

    def test_foreign_prefix_trunk_detached_and_protected_handoffs_are_not_orphans(self):
        detached = self.handoff('old-name-detached-abc1234', days_old=1)
        trunk = self.handoff('old-name-main', days_old=1)
        protected = self.handoff('old-name-feature-kept')
        expired = self.handoff('old-name-detached-def5678', days_old=8)
        scan = self.run_script('scan', '--exclude', 'feature/kept')
        for recap in (detached, trunk, protected):
            self.assertNotIn(str(recap), scan)
        self.assertIn(f'{expired} [older-than-7d]', scan)

    def test_handoff_of_a_live_branch_named_like_a_trunk_is_kept(self):
        self.add_worktree('feature/main', merged=False)
        legacy = self.handoff('feature-main', days_old=30)
        prefixed = self.handoff('repo-feature-main', days_old=30)
        self.assertNotIn('stale-handoff', self.run_script('scan'))
        self.run_script('apply')
        self.assertTrue(legacy.exists())
        self.assertTrue(prefixed.exists())

    def test_handoff_of_a_live_branch_named_like_a_detached_head_is_kept(self):
        self.add_worktree('detached-cafe', merged=False)
        recap = self.handoff('repo-detached-cafe', days_old=30)
        self.assertNotIn('stale-handoff', self.run_script('scan'))
        self.run_script('apply')
        self.assertTrue(recap.exists())

    def test_handoffs_are_kept_when_branches_cannot_be_listed(self):
        recap = self.handoff('repo-feature-gone')
        shim = self.bin / 'git'
        shim.write_text(
            '#!/usr/bin/env bash\n'
            'if [[ "$1" == for-each-ref && "$3" == refs/heads ]]; then exit 1; fi\n'
            f'exec {shutil.which("git")} "$@"\n')
        shim.chmod(0o755)
        full_env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}'}
        result = subprocess.run(
            [shutil.which('bash'), str(SCRIPT), 'apply', str(self.root)],
            env=full_env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('cannot list branches, handoff recaps kept', result.stderr)
        self.assertTrue(recap.exists())

    def test_handoff_of_a_live_non_ascii_branch_is_kept(self):
        self.add_worktree('feature/café', merged=False)
        # The handoff workflow replaces the character, not its bytes.
        recap = self.handoff('repo-feature-caf-')
        self.assertNotIn('stale-handoff', self.run_script('scan'))
        self.run_script('apply')
        self.assertTrue(recap.exists())

    def test_handoff_of_a_live_branch_sharing_a_deleted_branch_key_is_kept(self):
        self.add_worktree('feature/x', merged=True)
        live = self.repo / '.worktrees' / 'live-x'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature-x', str(live), 'main')
        (live / 'live.txt').write_text('live\n')
        git(live, 'add', '.')
        git(live, 'commit', '-q', '-m', 'live work')
        recap = self.handoff('repo-feature-x')
        self.assertNotIn('stale-handoff', self.run_script('scan', GH_OPEN_BRANCHES=''))
        output = self.run_script('apply', GH_OPEN_BRANCHES='')
        self.assertIn('deleted-local=feature/x', output)
        self.assertTrue(recap.exists())


    def add_submodule_worktree(self, branch, sub_path='s', nested=False):
        sub_origin = Path(self.tmp.name).resolve() / 'sub.git'
        seed = Path(self.tmp.name).resolve() / 'sub-seed'
        git(sub_origin.parent, 'init', '-q', '--bare', '-b', 'main', str(sub_origin))
        git(sub_origin.parent, 'clone', '-q', str(sub_origin), str(seed))
        (seed / 'f.txt').write_text('sub\n')
        git(seed, 'add', '.')
        git(seed, 'commit', '-q', '-m', 'sub initial')
        git(seed, 'push', '-q', 'origin', 'HEAD:main')
        if nested:
            leaf_origin = Path(self.tmp.name).resolve() / 'leaf.git'
            git(leaf_origin.parent, 'init', '-q', '--bare', '-b', 'main', str(leaf_origin))
            leaf_seed = Path(self.tmp.name).resolve() / 'leaf-seed'
            git(leaf_origin.parent, 'clone', '-q', str(leaf_origin), str(leaf_seed))
            (leaf_seed / 'l.txt').write_text('leaf\n')
            git(leaf_seed, 'add', '.')
            git(leaf_seed, 'commit', '-q', '-m', 'leaf initial')
            git(leaf_seed, 'push', '-q', 'origin', 'HEAD:main')
            git(seed, 'submodule', 'add', '-q', str(leaf_origin), 'leaf')
            git(seed, 'commit', '-q', '-m', 'add leaf')
            git(seed, 'push', '-q', 'origin', 'HEAD:main')
        git(self.repo, 'submodule', 'add', '-q', str(sub_origin), sub_path)
        git(self.repo, 'commit', '-q', '-m', 'add submodule')
        git(self.repo, 'push', '-q', 'origin', 'main')
        path = self.add_worktree(branch, merged=True)
        git(path, 'submodule', 'update', '--init', '--recursive', '-q')
        return path

    def test_merged_worktree_with_clean_submodule_is_removed_with_its_branch(self):
        path = self.add_submodule_worktree('feature/sub')
        output = self.run_script('apply')
        self.assertIn(f'removed-worktree={path} submodules=removed-clean', output)
        self.assertIn('deleted-local=feature/sub', output)
        self.assertFalse(path.exists())

    def assert_submodule_worktree_kept(self, path, reason, worktree_kept=True, **env):
        output = self.run_script('apply', **env)
        self.assertIn(f'skip-worktree={path} branch=feature/sub reason={reason}', output)
        if worktree_kept:
            self.assertIn('skip-local=feature/sub reason=worktree-kept', output)
        self.assertNotIn('not-fully-merged', output)
        self.assertTrue(path.exists())
        self.assertTrue(self.branch_exists('feature/sub'))

    def test_merged_worktree_with_dirty_submodule_is_kept(self):
        path = self.add_submodule_worktree('feature/sub')
        (path / 's' / 'untracked.txt').write_text('x\n')
        # The existing dirty check already sees it; the submodule check is a second guard.
        self.assert_submodule_worktree_kept(path, 'uncommitted-changes', worktree_kept=False)

    def test_merged_worktree_with_unpushed_submodule_commit_is_kept(self):
        path = self.add_submodule_worktree('feature/sub')
        # A local branch ahead of every remote ref, with HEAD back on the pushed commit:
        # the superproject stays clean, so only the submodule check can catch it.
        git(path / 's', 'checkout', '-q', '-b', 'local-only')
        (path / 's' / 'f.txt').write_text('changed\n')
        git(path / 's', 'commit', '-q', '-am', 'local only')
        git(path / 's', 'checkout', '-q', '--detach', 'origin/main')
        self.assert_submodule_worktree_kept(path, 'submodule-unpushed:s')

    def localized_git_env(self):
        """Environment under which git answers in French unless the caller forces the C locale.

        A stub, so that no French locale or git translation is needed where the tests run.
        """
        exec_path = Path(git(self.repo, '--exec-path').strip())
        # `git submodule foreach` prepends the exec path to PATH, so the stub has to live there too.
        stub_exec = Path(self.tmp.name).resolve() / 'exec-path'
        stub_exec.mkdir()
        for entry in exec_path.iterdir():
            if entry.name != 'git':
                (stub_exec / entry.name).symlink_to(entry)
        stub = stub_exec / 'git'
        stub.write_text(
            '#!/usr/bin/env bash\n'
            f'[[ "${{LC_ALL:-}}" == C ]] && exec "{shutil.which("git")}" "$@"\n'
            f'"{shutil.which("git")}" "$@" \\\n'
            "  > >(sed 's/unreachable commit/objet commit inatteignable/') \\\n"
            "  2> >(sed 's/containing submodules/contenant des sous-modules/' >&2)\n"
            'status=$?\n'
            'wait\n'
            'exit "$status"\n')
        stub.chmod(0o755)
        (self.bin / 'git').symlink_to(stub)
        return {'LC_ALL': 'fr_FR.UTF-8', 'GIT_EXEC_PATH': str(stub_exec)}

    def test_localized_git_does_not_block_removal_of_a_submodule_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        output = self.run_script('apply', **self.localized_git_env())
        self.assertIn(f'removed-worktree={path} submodules=removed-clean', output)
        self.assertFalse(path.exists())

    def test_localized_git_does_not_hide_an_unreachable_submodule_commit(self):
        path = self.add_submodule_worktree('feature/sub')
        # No ref or reflog names the commit: only fsck's message reports it.
        self.detach_submodule_from_work(self.add_detached_submodule_commit(path))
        self.assert_submodule_worktree_kept(path, 'submodule-unpushed:s', **self.localized_git_env())

    def test_untracked_superproject_file_hidden_by_config_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        git(path, 'config', 'status.showUntrackedFiles', 'no')
        (path / 'untracked.txt').write_text('worktree work\n')
        self.assert_submodule_worktree_kept(path, 'changed-before-force')

    def test_untracked_submodule_file_hidden_by_config_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        git(path, 'config', 'status.showUntrackedFiles', 'no')
        git(path / 's', 'config', 'status.showUntrackedFiles', 'no')
        (path / 's' / 'untracked.txt').write_text('submodule work\n')
        self.assert_submodule_worktree_kept(path, 'submodule-dirty:s')

    def add_detached_submodule_commit(self, path):
        submodule = path / 's'
        (submodule / 'f.txt').write_text('local work\n')
        git(submodule, 'commit', '-q', '-am', 'unpublished detached commit')
        return submodule

    def test_submodule_commit_reachable_from_local_tag_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = self.add_detached_submodule_commit(path)
        git(submodule, 'tag', 'local-work')
        git(submodule, 'checkout', '-q', '--detach', 'origin/main')
        git(submodule, 'reflog', 'expire', '--expire=all', '--all')
        self.assert_submodule_worktree_kept(path, 'submodule-unpushed:s')

    def detach_submodule_from_work(self, submodule):
        git(submodule, 'checkout', '-q', '--detach', 'origin/main')
        git(submodule, 'reflog', 'expire', '--expire=all', '--all')

    def test_submodule_commit_reachable_only_from_remote_tag_is_removed(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = self.add_detached_submodule_commit(path)
        git(submodule, 'tag', 'upstream-release')
        git(submodule, 'push', '-q', 'origin', 'upstream-release')
        self.detach_submodule_from_work(submodule)
        output = self.run_script('apply')
        self.assertNotIn('submodule-unpushed', output)
        self.assertIn(f'removed-worktree={path}', output)
        self.assertFalse(path.exists())

    def test_submodule_local_tag_reusing_remote_tag_name_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = self.add_detached_submodule_commit(path)
        git(submodule, 'tag', 'upstream-release')
        git(submodule, 'push', '-q', 'origin', 'upstream-release')
        (submodule / 'f.txt').write_text('more local work\n')
        git(submodule, 'commit', '-q', '-am', 'second unpublished commit')
        git(submodule, 'tag', '-f', 'upstream-release')
        self.detach_submodule_from_work(submodule)
        self.assert_submodule_worktree_kept(path, 'submodule-unpushed:s')

    def test_remote_tag_with_object_missing_locally_does_not_fail_check(self):
        path = self.add_submodule_worktree('feature/sub')
        other = Path(self.tmp.name).resolve() / 'sub-other'
        git(other.parent, 'clone', '-q', str(Path(self.tmp.name).resolve() / 'sub.git'), str(other))
        git(other, 'checkout', '-q', '--detach')
        (other / 'f.txt').write_text('elsewhere\n')
        git(other, 'commit', '-q', '-am', 'only on the remote')
        git(other, 'tag', 'unfetched')
        git(other, 'push', '-q', 'origin', 'unfetched')
        output = self.run_script('apply')
        self.assertNotIn('submodule-check-failed', output)
        self.assertIn(f'removed-worktree={path}', output)

    def test_submodule_with_unreachable_remote_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        git(path / 's', 'remote', 'set-url', 'origin', str(Path(self.tmp.name) / 'missing.git'))
        self.assert_submodule_worktree_kept(path, 'submodule-check-failed')

    def test_submodule_commit_reachable_from_reflog_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = self.add_detached_submodule_commit(path)
        git(submodule, 'checkout', '-q', '--detach', 'origin/main')
        self.assert_submodule_worktree_kept(path, 'submodule-unpushed:s')

    def test_worktree_index_hiding_modified_file_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        git(path, 'update-index', '--skip-worktree', 'work.txt')
        (path / 'work.txt').write_text('hidden modification\n')
        self.assert_submodule_worktree_kept(path, 'worktree-index-hides-paths')

    def test_submodule_index_hiding_modified_file_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = path / 's'
        git(submodule, 'update-index', '--assume-unchanged', 'f.txt')
        (submodule / 'f.txt').write_text('hidden modification\n')
        self.assert_submodule_worktree_kept(path, 'submodule-index-hides-paths:s')

    def test_recoverable_submodule_commit_without_reflog_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = self.add_detached_submodule_commit(path)
        git(submodule, 'checkout', '-q', '--detach', 'origin/main')
        git(submodule, 'reflog', 'expire', '--expire=all', '--all')
        self.assert_submodule_worktree_kept(path, 'submodule-unpushed:s')

    def test_submodule_with_another_linked_worktree_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = path / 's'
        linked = Path(self.tmp.name) / 'linked-submodule'
        git(submodule, 'worktree', 'add', '-q', '--detach', str(linked), 'origin/main')
        (linked / 'f.txt').write_text('staged elsewhere\n')
        git(linked, 'add', 'f.txt')
        self.assert_submodule_worktree_kept(path, 'submodule-linked-worktrees:s')
        self.assertEqual(git(linked, 'show', ':f.txt'), 'staged elsewhere\n')

    def test_old_form_submodule_with_embedded_git_dir_keeps_worktree(self):
        path = self.add_submodule_worktree('feature/sub')
        submodule = path / 's'
        gitdir = Path(git(submodule, 'rev-parse', '--absolute-git-dir').strip())
        (submodule / '.git').unlink()
        shutil.move(gitdir, submodule / '.git')
        git(self.repo, 'config', '--file', str(submodule / '.git' / 'config'), '--unset', 'core.worktree')
        self.assert_submodule_worktree_kept(path, 'submodule-external-gitdir:s')

    def test_merged_worktree_with_submodule_stash_is_kept(self):
        path = self.add_submodule_worktree('feature/sub')
        (path / 's' / 'f.txt').write_text('changed\n')
        git(path / 's', 'stash', 'push', '-q', '-m', 'wip-submodule-test')
        self.assert_submodule_worktree_kept(path, 'submodule-stash:s')

    def test_deinitialized_submodule_with_local_commit_is_kept(self):
        path = self.add_submodule_worktree('feature/sub')
        git(path / 's', 'checkout', '-q', '-b', 'local-only')
        (path / 's' / 'f.txt').write_text('changed\n')
        git(path / 's', 'commit', '-q', '-am', 'local only')
        git(path, 'submodule', 'deinit', '-q', '-f', 's')
        self.assert_submodule_worktree_kept(path, 'submodule-uninitialized:s')

    def test_deinitialized_submodule_with_space_in_path_is_kept(self):
        path = self.add_submodule_worktree('feature/sub', sub_path='sp ace')
        git(path / 'sp ace', 'checkout', '-q', '-b', 'local-only')
        (path / 'sp ace' / 'f.txt').write_text('changed\n')
        git(path / 'sp ace', 'commit', '-q', '-am', 'local only')
        git(path, 'submodule', 'deinit', '-q', '-f', 'sp ace')
        self.assert_submodule_worktree_kept(path, 'submodule-uninitialized:sp ace')

    def test_deinitialized_nested_submodule_with_local_commit_is_kept(self):
        path = self.add_submodule_worktree('feature/sub', nested=True)
        leaf = path / 's' / 'leaf'
        git(leaf, 'checkout', '-q', '-b', 'local-only')
        (leaf / 'l.txt').write_text('changed\n')
        git(leaf, 'commit', '-q', '-am', 'local only')
        git(path / 's', 'submodule', 'deinit', '-q', '-f', 'leaf')
        self.assert_submodule_worktree_kept(path, 'submodule-uninitialized:s/modules/leaf')

    def test_scan_reports_submodule_state(self):
        self.add_submodule_worktree('feature/sub')
        self.assertIn('[submodules: clean, removal requires --force]', self.run_script('scan'))

    def test_locked_worktree_reports_git_reason(self):
        path = self.add_worktree('feature/locked', merged=True)
        git(self.repo, 'worktree', 'lock', str(path))
        output = self.run_script('apply')
        self.assertRegex(output, r'skip-worktree=.*reason=remove-failed: .*lock')
        self.assertIn('skip-local=feature/locked reason=worktree-kept', output)
        self.assertTrue(self.branch_exists('feature/locked'))


if __name__ == '__main__':
    unittest.main()
