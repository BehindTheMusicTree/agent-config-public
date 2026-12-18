import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/graphify-fresh.sh'


def git(cwd, *args):
    subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True,
                   env={**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
                        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'})


def freshness_key(repo):
    # Sources the script's own freshness_key, so the tests cannot drift from the fingerprint the hook uses.
    return subprocess.run(['bash', '-c', 'eval "$(sed -n "/^freshness_key()/,/^}/p" "$1")"; freshness_key "$2"',
                           'x', str(SCRIPT), str(repo)], text=True, capture_output=True, check=True).stdout.strip()


def live_owner(test):
    # A process that stays alive for the test; cleanups run kill first, then reap it.
    proc = subprocess.Popen(['sleep', '30'])
    test.addCleanup(proc.wait)
    test.addCleanup(proc.kill)
    return proc.pid


class GraphifyFreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='graphify fresh ')
        self.addCleanup(self.temp.cleanup)
        # Registered last so it runs first: tests that start the hook without waiting leave a detached
        # refresh writing into the tree that the temp directory cleanup is about to delete.
        self.addCleanup(self.drain_refreshes)
        self.root = Path(self.temp.name).resolve()
        self.main = self.root / 'main'
        self.main.mkdir()
        git(self.main, 'init', '-q', '-b', 'main')
        (self.main / 'a.py').write_text('x = 1\n')
        (self.main / '.gitignore').write_text('graphify-out/\n')
        git(self.main, 'add', '.')
        git(self.main, 'commit', '-q', '-m', 'init')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.calls = self.root / 'calls.log'
        self.fake_graphify()

    def fake_graphify(self, with_graphify=True):
        if not with_graphify:
            return
        fake = self.bin / 'graphify'
        fake.write_text(
            '#!/usr/bin/env bash\n'
            f'echo "$PWD|$*|${{GRAPHIFY_NO_BACKUP:-}}" >> "{self.calls}"\n'
            'if [ "$1" = hook-guard ]; then cat >/dev/null; printf NUDGE; fi\n')
        fake.chmod(0o755)

    def graph(self, repo, fresh=True):
        # A fresh graph: its key is recorded as a completed build of the current checkout.
        (repo / 'graphify-out').mkdir(exist_ok=True)
        (repo / 'graphify-out/graph.json').write_text('{}')
        if not fresh:
            return
        (repo / 'graphify-out/.fresh-key').write_text(freshness_key(repo))

    def run_hook(self, cwd, tool='Grep', path=None, args=(), session='s1', tool_input=None):
        env = {**os.environ, 'PATH': f'{self.bin}:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin'}
        if path is not None:
            env['PATH'] = path
        payload = json.dumps({'cwd': str(cwd), 'tool_name': tool, 'session_id': session,
                              'tool_input': tool_input or {'pattern': 'x'}})
        result = subprocess.run([str(SCRIPT), *args], input=payload, text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0)
        return result.stdout

    def drain_refreshes(self):
        root = Path(self.temp.name)
        for _ in range(200):
            if not list(root.glob('**/graphify-out/.refresh.lock')):
                return
            time.sleep(0.05)

    def wait_for_idle(self, repo):
        for _ in range(100):
            if not (repo / 'graphify-out/.refresh.lock').exists():
                return
            time.sleep(0.05)
        self.fail('refresh did not finish')

    def context(self, out):
        return json.loads(out)['hookSpecificOutput']['additionalContext']

    def calls_made(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_silent_when_graphify_out_is_not_ignored(self):
        (self.main / '.gitignore').unlink()
        git(self.main, 'commit', '-q', '-am', 'drop ignore')
        self.graph(self.main)
        self.assertEqual(self.run_hook(self.main), '')
        self.assertEqual(self.calls_made(), [])

    def test_ignored_repo_without_graph_is_built_for_the_first_time(self):
        out = json.loads(self.run_hook(self.main))['hookSpecificOutput']['additionalContext']
        self.assertIn('built for the first time', out)
        self.wait_for_idle(self.main)
        self.assertEqual(len([c for c in self.calls_made() if '|update .|' in c]), 1)
        self.assertTrue((self.main / 'graphify-out/.fresh-key').exists())

    def test_silent_when_graphify_missing(self):
        self.graph(self.main)
        path = '/usr/bin:/bin'
        if subprocess.run(['sh', '-c', 'command -v graphify'], env={'PATH': path}).returncode == 0:
            self.skipTest('graphify installed in system path')
        self.assertEqual(self.run_hook(self.main, path=path), '')

    def test_non_search_tool_is_ignored(self):
        self.graph(self.main)
        self.assertEqual(self.run_hook(self.main, tool='Edit'), '')

    def test_stale_graph_refreshes_once_in_background(self):
        self.graph(self.main)
        (self.main / 'a.py').write_text('x = 2\n')
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        self.run_hook(self.main)
        update = [c for c in self.calls_made() if '|update .|' in c]
        self.assertEqual(len(update), 1)
        self.assertTrue(update[0].endswith('|1'))

    def test_existing_graph_is_explained_once_per_session_without_hook_guard(self):
        self.graph(self.main)
        notice = self.context(self.run_hook(self.main))
        self.assertIn('graphify query', notice)
        self.assertIn('rg/Read for function bodies', notice)
        self.assertNotIn('for now', notice)
        self.wait_for_idle(self.main)
        for tool in ('Grep', 'Read', 'Bash', 'Glob'):
            self.assertEqual(self.run_hook(self.main, tool=tool), '')
        (self.main / 'a.py').write_text('x = 2\n')
        self.assertEqual(self.run_hook(self.main), '')
        self.wait_for_idle(self.main)
        self.assertIn('graphify query', self.context(self.run_hook(self.main, session='s2')))
        self.assertEqual([c for c in self.calls_made() if 'hook-guard' in c], [])

    def test_stale_graph_stays_silent_for_claude(self):
        self.graph(self.main)
        (self.main / 'a.py').write_text('x = 2\n')
        self.assertEqual(self.run_hook(self.main, args=('--client', 'claude')), '')
        self.wait_for_idle(self.main)

    def test_session_told_again_once_first_build_finishes(self):
        self.assertIn('built for the first time', self.context(self.run_hook(self.main)))
        self.wait_for_idle(self.main)
        self.assertEqual(self.run_hook(self.main), '')
        self.graph(self.main)
        self.assertIn('graphify query', self.context(self.run_hook(self.main)))
        self.assertEqual(self.run_hook(self.main), '')

    def test_missing_session_id_refreshes_without_notice(self):
        self.graph(self.main)
        self.assertEqual(self.run_hook(self.main, session=''), '')
        self.wait_for_idle(self.main)
        self.assertTrue((self.main / 'graphify-out/.fresh-key').exists())

    def test_codex_client_refreshes_in_silence_and_never_delegates(self):
        codex = ('--client', 'codex')
        for _ in range(2):
            self.assertEqual(self.run_hook(self.main, tool='Bash', args=codex), '')
            self.wait_for_idle(self.main)
        self.assertEqual(self.run_hook(self.main, tool='Bash', args=codex), '')
        calls = self.calls_made()
        self.assertEqual(len([c for c in calls if '|update .|' in c]), 1)
        self.assertEqual([c for c in calls if 'hook-guard' in c], [])
        self.assertFalse((self.main / 'graphify-out/.notified-session').exists())
        self.assertTrue((self.main / 'graphify-out/.fresh-key').exists())

    def test_pi_client_refreshes_in_silence_without_a_session_id(self):
        pi = ('--client', 'pi')
        for _ in range(2):
            self.assertEqual(self.run_hook(self.main, tool='Read', args=pi, session='',
                                           tool_input={'file_path': str(self.main / 'a.py')}), '')
            self.wait_for_idle(self.main)
        calls = self.calls_made()
        self.assertEqual(len([c for c in calls if '|update .|' in c]), 1)
        self.assertEqual([c for c in calls if 'hook-guard' in c], [])
        self.assertFalse((self.main / 'graphify-out/.notified-session').exists())
        self.assertTrue((self.main / 'graphify-out/.fresh-key').exists())

    def test_explicit_claude_client_keeps_the_notice(self):
        self.graph(self.main)
        self.assertIn('graphify query', self.context(self.run_hook(self.main, args=('--client', 'claude'))))

    def test_unknown_client_does_nothing(self):
        self.graph(self.main)
        self.assertEqual(self.run_hook(self.main, args=('--client', 'other')), '')
        self.assertEqual(self.calls_made(), [])

    def test_lock_prevents_duplicate_refresh_and_stale_lock_is_cleared(self):
        self.graph(self.main, fresh=False)
        lock = self.main / 'graphify-out/.refresh.lock'
        lock.mkdir()
        self.run_hook(self.main)
        time.sleep(0.3)
        self.assertEqual([c for c in self.calls_made() if '|update .|' in c], [])
        old = time.time() - 3600
        os.utime(lock, (old, old))
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        self.assertEqual(len([c for c in self.calls_made() if '|update .|' in c]), 1)

    def test_hook_reclaims_a_lock_whose_owner_is_dead(self):
        self.graph(self.main, fresh=False)
        lock = self.main / 'graphify-out/.refresh.lock'
        lock.mkdir()
        dead = subprocess.Popen(['true'])
        dead.wait()
        (lock / 'pid').write_text(str(dead.pid))
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        self.assertEqual(len([c for c in self.calls_made() if '|update .|' in c]), 1)

    def test_hook_release_keeps_a_lock_taken_over_by_another_owner(self):
        self.graph(self.main, fresh=False)
        lock = self.main / 'graphify-out/.refresh.lock'
        self.addCleanup(shutil.rmtree, lock, True)
        (self.bin / 'graphify').write_text('#!/usr/bin/env bash\nsleep 1\n')
        self.run_hook(self.main)
        pid_file = lock / 'pid'
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            time.sleep(0.05)
        self.assertTrue(pid_file.exists())
        owner = live_owner(self)
        pid_file.write_text(str(owner))
        time.sleep(2)
        self.assertEqual(pid_file.read_text(), str(owner))

    def test_dirty_edit_and_untracked_file_change_the_key(self):
        self.graph(self.main, fresh=False)
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        key = (self.main / 'graphify-out/.fresh-key').read_text()
        (self.main / 'a.py').write_text('x = 2\n')
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        edited = (self.main / 'graphify-out/.fresh-key').read_text()
        self.assertNotEqual(key, edited)
        (self.main / 'b.py').write_text('y = 1\n')
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        self.assertNotEqual(edited, (self.main / 'graphify-out/.fresh-key').read_text())

    def test_untracked_file_content_change_changes_the_key(self):
        self.graph(self.main, fresh=False)
        (self.main / 'b.py').write_text('y = 1\n')
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        key = (self.main / 'graphify-out/.fresh-key').read_text()
        (self.main / 'b.py').write_text('y = 2\n')
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        self.assertNotEqual(key, (self.main / 'graphify-out/.fresh-key').read_text())

    def test_failed_update_is_not_retried_for_the_same_key(self):
        self.graph(self.main, fresh=False)
        fake = self.bin / 'graphify'
        fake.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{self.calls}"\nexit 1\n')
        fake.chmod(0o755)
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        self.run_hook(self.main)
        time.sleep(0.3)
        self.assertEqual(len(self.calls_made()), 1)
        (self.main / 'a.py').write_text('x = 3\n')
        self.run_hook(self.main)
        self.wait_for_idle(self.main)
        self.assertEqual(len(self.calls_made()), 2)

    def test_linked_worktree_is_seeded_from_main_checkout(self):
        self.graph(self.main)
        out = self.main / 'graphify-out'
        (out / 'manifest.json').write_text('{}')
        (out / 'graph.html').write_text('x')
        (out / '2026-01-01').mkdir()
        (out / 'cache').mkdir()
        (out / 'cache/c').write_text('c')
        worktree = self.root / 'wt'
        git(self.main, 'worktree', 'add', '-q', '-b', 'feat', str(worktree))
        self.run_hook(worktree)
        self.wait_for_idle(worktree)
        seeded = worktree / 'graphify-out'
        self.assertTrue((seeded / 'graph.json').exists())
        self.assertTrue((seeded / 'manifest.json').exists())
        self.assertTrue((seeded / 'cache/c').exists())
        self.assertFalse((seeded / 'graph.html').exists())
        self.assertFalse((seeded / '2026-01-01').exists())
        self.assertTrue((seeded / '.fresh-key').exists())
        self.assertTrue(any(c.startswith(str(worktree)) and '|update .|' in c for c in self.calls_made()))

    def linked_worktree(self):
        self.graph(self.main)
        (self.main / 'graphify-out/cache').mkdir()
        (self.main / 'graphify-out/cache/c').write_text('c')
        worktree = self.root / 'wt'
        git(self.main, 'worktree', 'add', '-q', '-b', 'feat', str(worktree))
        return worktree

    def test_read_targets_the_repository_of_the_file_not_cwd(self):
        worktree = self.linked_worktree()
        other = self.root / 'other'
        other.mkdir()
        git(other, 'init', '-q', '-b', 'main')
        (other / '.gitignore').write_text('graphify-out/\n')
        git(other, 'add', '.')
        git(other, 'commit', '-q', '-m', 'init')
        out = self.run_hook(other, tool='Read', tool_input={'file_path': str(worktree / 'a.py')})
        self.assertIn(str(worktree), self.context(out))
        self.wait_for_idle(worktree)
        self.assertTrue((worktree / 'graphify-out/cache/c').exists())
        self.assertTrue((worktree / 'graphify-out/.fresh-key').exists())
        self.assertFalse((other / 'graphify-out').exists())
        self.assertTrue(all(c.startswith(str(worktree)) for c in self.calls_made()))

    def test_grep_path_targets_its_repository_and_relative_paths_use_cwd(self):
        worktree = self.linked_worktree()
        self.run_hook(self.root, tool='Grep', tool_input={'pattern': 'x', 'path': str(worktree)})
        self.wait_for_idle(worktree)
        self.assertTrue((worktree / 'graphify-out/graph.json').exists())
        self.assertIn(str(worktree), self.context(self.run_hook(
            self.root, tool='Glob', session='s2', tool_input={'pattern': '*', 'path': 'wt'})))

    def test_path_outside_any_git_repository_is_ignored_without_cwd_fallback(self):
        self.graph(self.main)
        outside = self.root / 'plain'
        outside.mkdir()
        (outside / 'f.txt').write_text('x')
        out = self.run_hook(self.main, tool='Read', tool_input={'file_path': str(outside / 'f.txt')})
        self.assertEqual(out, '')
        self.assertEqual(self.calls_made(), [])

    def test_seeding_runs_in_the_background_and_reports_building(self):
        worktree = self.linked_worktree()
        slow = self.root / 'slowbin'
        slow.mkdir()
        (slow / 'cp').write_text('#!/bin/sh\nsleep 1\nexec /bin/cp "$@"\n')
        (slow / 'cp').chmod(0o755)
        path = f'{slow}:{self.bin}:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin'
        started = time.time()
        out = self.run_hook(worktree, path=path)
        self.assertLess(time.time() - started, 1.0)
        self.assertIn('rg/Read for now', self.context(out))
        self.assertFalse((worktree / 'graphify-out/graph.json').exists())
        self.wait_for_idle(worktree)
        self.assertTrue((worktree / 'graphify-out/graph.json').exists())


class GraphStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='graph status ')
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve() / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'main')
        (self.repo / 'a.py').write_text('x = 1\n')
        (self.repo / '.gitignore').write_text('graphify-out/\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'init')
        self.bin = Path(self.temp.name).resolve() / 'bin'
        self.bin.mkdir()
        self.calls = Path(self.temp.name).resolve() / 'calls.log'
        fake = self.bin / 'graphify'
        # `update` writes a graph, as the real CLI does; a fresh graph is only trusted once its key is recorded.
        fake.write_text('#!/usr/bin/env bash\n'
                        f'echo "$*" >> "{self.calls}"\n'
                        'if [ "$1" = update ]; then mkdir -p graphify-out; echo "{}" > graphify-out/graph.json; fi\n')
        fake.chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{self.bin}:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin'}

    def lock(self):
        return self.repo / 'graphify-out' / '.refresh.lock'

    def calls_made(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def status(self, mode, path=None):
        result = subprocess.run([str(SCRIPT), mode, str(path or self.repo)], text=True,
                                capture_output=True, env=self.env, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_stale_until_ensured_then_ready_and_stale_again_after_edit(self):
        self.assertEqual(self.status('--check'), 'graph_status=stale')
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertEqual(self.status('--check'), 'graph_status=ready')
        (self.repo / 'a.py').write_text('x = 2\n')
        self.assertEqual(self.status('--check'), 'graph_status=stale')

    def test_untracked_file_makes_a_built_graph_stale(self):
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        (self.repo / 'new.py').write_text('y = 1\n')
        self.assertEqual(self.status('--check'), 'graph_status=stale')

    def test_disabled_when_graph_output_is_not_ignored(self):
        (self.repo / '.gitignore').unlink()
        git(self.repo, 'commit', '-q', '-am', 'unignore')
        self.assertEqual(self.status('--check'), 'graph_status=disabled')
        self.assertEqual(self.status('--ensure'), 'graph_status=disabled')

    def test_unborn_head_with_graph_but_no_build_record_is_stale(self):
        unborn = Path(self.temp.name).resolve() / 'unborn'
        unborn.mkdir()
        git(unborn, 'init', '-q', '-b', 'main')
        (unborn / '.gitignore').write_text('graphify-out/\n')
        (unborn / 'graphify-out').mkdir()
        (unborn / 'graphify-out/graph.json').write_text('{}')
        self.assertEqual(self.status('--check', unborn), 'graph_status=stale')

    def test_ensure_reports_busy_for_a_fresh_lock_and_reclaims_a_stale_one(self):
        self.env['GRAPHIFY_ENSURE_WAIT'] = '1'
        lock = self.repo / 'graphify-out' / '.refresh.lock'
        lock.mkdir(parents=True)
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        old = time.time() - 15 * 60
        os.utime(lock, (old, old))
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertFalse(lock.exists())

    def test_ensure_waits_for_a_live_build_and_reuses_its_result(self):
        self.lock().mkdir(parents=True)
        (self.lock() / 'pid').write_text(str(live_owner(self)))
        self.env['GRAPHIFY_ENSURE_WAIT'] = '20'
        proc = subprocess.Popen([str(SCRIPT), '--ensure', str(self.repo)], text=True,
                                stdout=subprocess.PIPE, env=self.env)
        time.sleep(1)
        (self.repo / 'graphify-out/graph.json').write_text('{}')
        (self.repo / 'graphify-out/.fresh-key').write_text(freshness_key(self.repo))
        shutil.rmtree(self.lock())
        out, _ = proc.communicate(timeout=30)
        self.assertEqual(out.strip(), 'graph_status=ready')
        self.assertEqual(self.calls_made(), [])

    def test_ensure_reports_busy_after_the_wait(self):
        self.lock().mkdir(parents=True)
        pid = str(live_owner(self))
        (self.lock() / 'pid').write_text(pid)
        self.env['GRAPHIFY_ENSURE_WAIT'] = '1'
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        self.assertEqual((self.lock() / 'pid').read_text(), pid)
        self.assertEqual(self.calls_made(), [])

    def test_ensure_reclaims_a_dead_owner_immediately(self):
        self.lock().mkdir(parents=True)
        dead = subprocess.Popen(['true'])
        dead.wait()
        (self.lock() / 'pid').write_text(str(dead.pid))
        self.env['GRAPHIFY_ENSURE_WAIT'] = '5'
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertFalse(self.lock().exists())

    def test_ensure_retries_a_recorded_failure(self):
        (self.repo / 'graphify-out').mkdir()
        (self.repo / 'graphify-out/.failed-key').write_text(freshness_key(self.repo))
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertEqual(self.calls_made(), ['update .'])

    def test_ensure_rechecks_a_graph_finished_while_acquiring_the_lock(self):
        # The previous holder finishes between the first check and the lock's mkdir.
        out = self.repo / 'graphify-out'
        racer = Path(self.temp.name).resolve() / 'racemkdir'
        racer.mkdir()
        (racer / 'mkdir').write_text(
            '#!/bin/sh\n'
            f'case "$1" in *.refresh.lock) printf %s "{freshness_key(self.repo)}" > "{out}/.fresh-key"; echo {{}} > "{out}/graph.json" ;; esac\n'
            'exec /bin/mkdir "$@"\n')
        (racer / 'mkdir').chmod(0o755)
        self.env['PATH'] = f'{racer}:{self.env["PATH"]}'
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertEqual(self.calls_made(), [])
        self.assertFalse(self.lock().exists())

    def test_ensure_builds_nothing_when_its_lock_is_removed_before_publication(self):
        # A stalled acquirer's lock is reclaimed before it writes its PID: it must not build under a lock it lost.
        racer = Path(self.temp.name).resolve() / 'racepublish'
        racer.mkdir()
        (racer / 'mkdir').write_text(
            '#!/bin/sh\n'
            'case "$1" in *.refresh.lock) /bin/mkdir "$1" && rm -rf "$1"; exit $? ;; esac\n'
            'exec /bin/mkdir "$@"\n')
        (racer / 'mkdir').chmod(0o755)
        self.env['PATH'] = f'{racer}:{self.env["PATH"]}'
        self.env['GRAPHIFY_ENSURE_WAIT'] = '0'
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        self.assertEqual(self.calls_made(), [])

    def stale_pid_recovers(self, pid):
        self.lock().mkdir(parents=True)
        (self.lock() / 'pid').write_text(pid)
        self.env['GRAPHIFY_ENSURE_WAIT'] = '0'
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        old = time.time() - 15 * 60
        os.utime(self.lock(), (old, old))
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertEqual(self.calls_made(), ['update .'])

    def test_ensure_recovers_a_stale_lock_whose_pid_overflows_os_kill(self):
        self.stale_pid_recovers('9999999999')

    def test_ensure_recovers_a_stale_lock_whose_pid_exceeds_the_int_digit_limit(self):
        self.stale_pid_recovers('9' * 5000)

    def test_ensure_recovers_a_stale_lock_whose_pid_file_is_not_text(self):
        # Bytes that are not UTF-8 or a NUL must not stop the reclaim from matching the shell's read of the PID.
        for content in (b'\xff\n', b'\x00'):
            with self.subTest(content=content):
                self.setUp()
                self.lock().mkdir(parents=True)
                (self.lock() / 'pid').write_bytes(content)
                self.env['GRAPHIFY_ENSURE_WAIT'] = '0'
                self.assertEqual(self.status('--ensure'), 'graph_status=busy')
                old = time.time() - 15 * 60
                os.utime(self.lock(), (old, old))
                self.assertEqual(self.status('--ensure'), 'graph_status=ready')
                self.assertEqual(self.calls_made(), ['update .'])

    def test_ensure_recovers_a_stale_lock_whose_pid_is_zero_or_negative(self):
        # kill -0 0 and kill -0 -1 signal a process group or every process: these PIDs are judged by age.
        for pid in ('0', '000', '-1'):
            with self.subTest(pid=pid):
                self.setUp()
                self.stale_pid_recovers(pid)

    def test_orphaned_build_keeps_the_lock_until_it_exits(self):
        # The ensure shell dies while its graphify build runs: another caller must not start a second build.
        started, release = (Path(self.temp.name).resolve() / n for n in ('started', 'release'))
        (self.bin / 'graphify').write_text(
            '#!/bin/bash\n'
            f'echo "$*" >> "{self.calls}"\n'
            'if [ "$1" = update ]; then\n'
            f'  touch "{started}"\n'
            f'  for i in $(seq 1 100); do [ -e "{release}" ] && break; sleep 0.1; done\n'
            '  mkdir -p graphify-out; echo "{}" > graphify-out/graph.json\n'
            'fi\n')
        owner = subprocess.Popen([str(SCRIPT), '--ensure', str(self.repo)], env=self.env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(owner.wait)
        self.addCleanup(lambda: release.touch())
        for _ in range(100):
            if started.exists():
                break
            time.sleep(0.05)
        self.assertTrue(started.exists())
        owner.kill()
        owner.wait()
        self.env['GRAPHIFY_ENSURE_WAIT'] = '0'
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        self.assertEqual(self.calls_made(), ['update .'])
        release.touch()
        for _ in range(100):
            if (self.repo / 'graphify-out/graph.json').exists():
                break
            time.sleep(0.05)
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertEqual(self.calls_made(), ['update .', 'update .'])

    def hold_guard(self):
        # Holds the reclaim guard until the returned process's stdin is closed.
        (self.repo / 'graphify-out').mkdir(exist_ok=True)
        holder = subprocess.Popen(
            [sys.executable, '-c', 'import fcntl, os, sys\n'
             'fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)\n'
             'fcntl.flock(fd, fcntl.LOCK_EX)\nprint("held", flush=True)\nsys.stdin.read()\n',
             str(self.repo / 'graphify-out' / '.refresh.reclaim.guard')],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), 'held')
        return holder

    def test_ensure_gives_up_publishing_when_the_guard_stays_busy(self):
        holder = self.hold_guard()
        self.env['GRAPHIFY_ENSURE_WAIT'] = '0'
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        self.assertFalse((self.lock() / 'pid').exists())
        self.assertEqual(self.calls_made(), [])
        holder.stdin.close()
        holder.wait()
        old = time.time() - 15 * 60
        os.utime(self.lock(), (old, old))
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertEqual(self.calls_made(), ['update .'])

    def test_reclaim_never_moves_a_lock_taken_over_after_the_dead_pid_read(self):
        # Another owner takes the lock after the reclaimer read the dead PID. The live lock must stay in place:
        # moving it aside opens a window in which a third process can acquire the lock.
        dead = subprocess.Popen(['true'])
        dead.wait()
        live = subprocess.Popen(['sleep', '60'])
        self.addCleanup(live.wait)
        self.addCleanup(live.kill)
        racer = Path(self.temp.name).resolve() / 'racereclaim'
        racer.mkdir()
        mark = racer / 'done'
        moves = racer / 'moves.log'
        (racer / 'cat').write_text(
            '#!/bin/sh\n'
            f'case "$1" in */.refresh.lock/pid) if [ ! -e "{mark}" ]; then touch "{mark}"; /bin/cat "$1"; echo {live.pid} > "$1"; exit 0; fi ;; esac\n'
            'exec /bin/cat "$@"\n')
        (racer / 'mv').write_text(
            '#!/bin/sh\n'
            f'case "$1" in *.refresh.lock) echo "$1" >> "{moves}" ;; esac\n'
            'exec /bin/mv "$@"\n')
        for shim in ('cat', 'mv'):
            (racer / shim).chmod(0o755)
        self.lock().mkdir(parents=True)
        (self.lock() / 'pid').write_text(str(dead.pid))
        self.env['PATH'] = f'{racer}:{self.env["PATH"]}'
        self.env['GRAPHIFY_ENSURE_WAIT'] = '0'
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        self.assertEqual((self.lock() / 'pid').read_text().strip(), str(live.pid))
        self.assertFalse(moves.exists())
        self.assertEqual(self.calls_made(), [])

    def test_reclaim_defers_to_a_reclaimer_holding_the_guard(self):
        dead = subprocess.Popen(['true'])
        dead.wait()
        self.lock().mkdir(parents=True)
        (self.lock() / 'pid').write_text(str(dead.pid))
        holder = self.hold_guard()
        self.env['GRAPHIFY_ENSURE_WAIT'] = '0'
        self.assertEqual(self.status('--ensure'), 'graph_status=busy')
        self.assertEqual((self.lock() / 'pid').read_text().strip(), str(dead.pid))
        holder.stdin.close()
        holder.wait()
        self.assertEqual(self.status('--ensure'), 'graph_status=ready')
        self.assertEqual(self.calls_made(), ['update .'])

    def test_unavailable_without_graphify_cli(self):
        self.env['PATH'] = '/usr/bin:/bin'
        self.assertEqual(self.status('--check'), 'graph_status=unavailable')


if __name__ == '__main__':
    unittest.main()
