import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'next-issue.py'

FAKE_GH = '''#!/usr/bin/env python3
import json, os, re, sys
data = json.load(open(os.environ['FAKE_DATA']))
if data.get('gh_fail'):
    sys.exit('gh: boom')
args = dict(a.split('=', 1) for f, a in zip(sys.argv, sys.argv[1:]) if f in ('-f', '-F'))
query = args['query']
if data.get('graphql_errors'):
    print(json.dumps({'errors': [{'message': 'bad'}], 'data': None}))
    sys.exit()
def page(nodes):
    start = int(args.get('cursor', 0))
    end = start + data.get('page_size', 50)
    return {'search': {'pageInfo': {'hasNextPage': end < len(nodes), 'endCursor': str(end)}, 'nodes': nodes[start:end]}}
if 'search(' in query:
    q = args['q']
    if 'is:pr' in q:
        out = page(data.get('prs', []))
    else:
        priority = re.search(r'field.priority:"(\\w+)"', q)[1]
        with open(os.environ['FAKE_DATA'] + '.log', 'a') as log:
            log.write(q + '\\n')
        out = page([i for i in data['issues'] if i['priority'] == priority])
elif 'repository(owner:$owner, name:$repo){nameWithOwner}' in query:
    if data.get('missing_repo'):
        print(json.dumps({'errors': [{'type': 'NOT_FOUND'}], 'data': {'repository': None}}))
        sys.exit(1)
    out = {'repository': {'nameWithOwner': data.get('renamed_to', f"{args['owner']}/{args['repo']}")}}
elif 'issue(number' in query:
    key = f"{args['owner']}/{args['repo']}#{args['number']}"
    found = [i for i in data['issues'] if f"{i['repository']['nameWithOwner']}#{i['number']}" == key]
    out = {'repository': {'issue': found[0] if found else None}}
else:
    out = {}
    for repo_alias, owner, name, body in re.findall(r'(r\\d+):repository\\(owner:"([^"]+)", name:"([^"]+)"\\)\\{(.*?\\}\\}\\})\\}', query):
        out[repo_alias] = {
            alias: {'nodes': [p for p in data.get('branch_prs', [])
                              if p['repository']['nameWithOwner'] == f'{owner}/{name}' and p['headRefName'] == branch]}
            for alias, branch in re.findall(r'(b\\d+):pullRequests\\(headRefName:"([^"]+)"', body)}
print(json.dumps({'data': out}))
'''

FAKE_CLEAN = '''#!/usr/bin/env python3
import json, os, shutil, sys
data = json.load(open(os.environ['FAKE_DATA']))
if sys.argv[1] == 'caller-agent':
    caller = os.environ.get('FAKE_CALLER')
    if not caller:
        sys.exit(1)
    print(caller)
    sys.exit()
# Changes made between the session scan and the activity read.
for path in data.get('vanish', []):
    shutil.rmtree(path)
for path in data.get('corrupt', []):
    with open(os.path.join(path, '.git'), 'w') as gitfile:
        gitfile.write('garbage')
for flag, path in zip(sys.argv, sys.argv[1:]):
    if flag == '--only-path' and path not in data.get('silent', []):
        state = data.get('sessions', {}).get(path, 'idle')
        print(f"session\\t{path}\\t{state}\\t{'123:pi ' if state == 'agent' else ''}")
'''


def issue(number, priority='High', repo='acme/app', blocking=0, created='2026-01-01T00:00:00Z', blocked=0,
          sub=(0, 0), closing=()):
    return {
        'number': number, 'title': f'issue {number}', 'url': f'https://github.com/{repo}/issues/{number}',
        'state': 'OPEN', 'createdAt': created, 'priority': priority, 'issueType': {'name': 'Task'},
        'repository': {'nameWithOwner': repo, 'isArchived': False},
        'subIssuesSummary': {'total': sub[0], 'completed': sub[1]},
        'issueDependenciesSummary': {'blockedBy': blocked, 'blocking': blocking},
        'closedByPullRequestsReferences': {'pageInfo': {'hasNextPage': False}, 'nodes': list(closing)},
    }


def pr(number, branch, state='OPEN', draft=False, repo='acme/app'):
    return {'number': number, 'url': f'https://github.com/{repo}/pull/{number}', 'state': state, 'isDraft': draft,
            'headRefName': branch, 'repository': {'nameWithOwner': repo}, 'headRepository': {'nameWithOwner': repo}}


def git(cwd, *args):
    subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', *args],
                   cwd=cwd, check=True, capture_output=True)


class NextIssueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home, self.root, self.bin, scripts = (base / n for n in ('home', 'git', 'bin', 'scripts'))
        for directory in (self.home, self.root, self.bin, scripts):
            directory.mkdir()
        shutil.copy(SCRIPT, scripts)
        self.script = scripts / SCRIPT.name
        for path, content in ((self.bin / 'gh', FAKE_GH), (scripts / 'clean-repos.sh', FAKE_CLEAN)):
            path.write_text(content)
            path.chmod(0o755)
        self.data_file = base / 'data.json'
        patcher = unittest.mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'FAKE_DATA': str(self.data_file),
            'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.data = {'issues': []}

    def repo(self, directory='app', url='https://github.com/acme/app.git'):
        path = self.root / directory
        path.mkdir()
        git(path, 'init', '-q', '-b', 'main')
        git(path, 'commit', '-q', '--allow-empty', '-m', 'initial')
        git(path, 'remote', 'add', 'origin', url)
        return path

    def worktree(self, repo, branch):
        path = repo / '.worktrees' / branch.replace('/', '-')
        git(repo, 'worktree', 'add', '-q', '-b', branch, str(path))
        return path

    def agent(self):
        proc = subprocess.Popen(['sleep', '300'])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        started = subprocess.check_output(['ps', '-o', 'lstart=', '-p', str(proc.pid)], text=True,
                                          env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC0'})
        return proc, f'{proc.pid}\t{" ".join(started.split())}\tpi'

    def popen(self, *args, caller=None):
        self.data_file.write_text(json.dumps(self.data))
        env = {**os.environ, **({'FAKE_CALLER': caller} if caller else {})}
        return subprocess.Popen([sys.executable, str(self.script), *args, '--git-root', str(self.root)],
                                env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def call(self, *args, caller=None, code=0):
        proc = self.popen(*args, caller=caller)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, code, out + err)
        return json.loads(out) if code in (0, 3) else (out, err)

    def listing(self, *extra, count=3, caller=None):
        return self.call('list', '--org', 'acme', '--priority', 'High', '--priority', 'Low',
                         '--count', str(count), *extra, caller=caller)

    def numbers(self, result):
        return [int(c['issue'].split('#')[1]) for c in result['candidates']]

    def entries(self, result):
        return {int(c['issue'].split('#')[1]): c for c in result['unfinished'] + result['candidates']}

    def test_links_branches_to_issues(self):
        app = self.repo('renamed-dir', 'git@github.com:acme/app.git')
        first = self.worktree(app, 'feature/946-x')
        self.worktree(app, 'feature/x-1155')
        self.worktree(app, 'feature/other-name')
        self.worktree(app, 'feature/9460-x')
        self.worktree(app, 'fix/pin-workflows-v7-0-4')
        detached = self.worktree(app, 'feature/77-rebasing')
        git(detached, 'checkout', '-q', '--detach')
        git(app, 'branch', '-D', 'feature/77-rebasing')
        self.data['issues'] = [issue(946), issue(1155), issue(5, closing=[pr(9, 'feature/other-name', 'CLOSED')]),
                               issue(4), issue(77)]
        result = self.listing(count=10)
        found = self.entries(result)
        self.assertEqual(found[946]['worktree'], str(first))
        self.assertEqual(found[946]['checkout'], str(app))
        self.assertEqual(found[1155]['branch'], 'feature/x-1155')
        self.assertEqual(found[5]['branch'], 'feature/other-name')
        self.assertEqual((found[4]['action'], found[4]['branch']), ('start', None))
        self.assertEqual((found[77]['action'], found[77]['worktree']), ('resume', str(detached)))

    def test_rebase_prunable_and_dependabot(self):
        app = self.repo()
        rebasing = self.worktree(app, 'feature/other-name')
        gone = self.worktree(app, 'feature/2-gone')
        shutil.rmtree(gone)
        gitdir = Path(subprocess.check_output(['git', '-C', str(rebasing), 'rev-parse', '--absolute-git-dir'],
                                              text=True).strip())
        git(rebasing, 'checkout', '-q', '--detach')
        (gitdir / 'rebase-merge').mkdir()
        (gitdir / 'rebase-merge/head-name').write_text('refs/heads/feature/other-name\n')
        self.data['issues'] = [issue(1, closing=[pr(9, 'feature/other-name', draft=True)]), issue(2), issue(5)]
        self.data['prs'] = [pr(20, 'dependabot/github_actions/checkout-5')]
        found = self.entries(self.listing())
        self.assertEqual(found[1]['worktree'], str(rebasing))
        self.assertEqual((found[2]['branch'], found[2]['worktree']), ('feature/2-gone', None))
        self.assertIn(5, found)

    def test_detached_worktrees_that_hold_no_branch(self):
        app = self.repo()
        bisected = self.worktree(app, 'feature/77-bisected')
        git(bisected, 'checkout', '-q', '--detach')
        git(app, 'branch', '-D', 'feature/77-bisected')
        gitdir = Path(subprocess.check_output(['git', '-C', str(bisected), 'rev-parse', '--absolute-git-dir'],
                                              text=True).strip())
        (gitdir / 'BISECT_START').write_text('0' * 40 + '\n')
        locked = self.worktree(app, 'feature/8-locked')
        git(locked, 'checkout', '-q', '--detach')
        git(app, 'worktree', 'lock', str(locked))
        shutil.rmtree(locked)
        self.data['issues'] = [issue(8), issue(77)]
        bisected_issue, locked_issue = self.listing()['unfinished']
        self.assertEqual((locked_issue['branch'], locked_issue['worktree']), ('feature/8-locked', None))
        self.assertEqual(bisected_issue['worktree'], str(bisected))

    def test_hidden_clone_is_ignored_like_clean_repos_does(self):
        app = self.repo()
        self.repo('.app-copy')
        self.data['issues'] = [issue(1)]
        self.assertEqual(self.listing()['candidates'][0]['checkout'], str(app))

    def test_interrupted_work_is_listed_separately(self):
        app = self.repo()
        dirty = self.worktree(app, 'feature/1-a')
        self.data['issues'] = [issue(1), issue(2), issue(3), issue(9, 'Low')]
        proc, caller = self.agent()
        self.call('claim', 'acme/app#1', caller=caller)
        (dirty / 'wip.txt').write_text('wip')
        proc.kill()
        proc.wait()
        result = self.listing(count=2)
        self.assertEqual(self.numbers(result), [2, 3])
        [work] = result['unfinished']
        self.assertEqual((work['issue'], work['worktree'], work['dirty']), ('acme/app#1', str(dirty), True))
        self.assertNotIn('Low', Path(f'{self.data_file}.log').read_text())

    def test_activity_of_unfinished_work(self):
        app = self.repo()
        clean = self.worktree(app, 'feature/1-clean')
        git(app, 'branch', 'feature/2-no-worktree')
        deleted = self.worktree(app, 'feature/4-deleted')
        (deleted / 'tracked.txt').write_text('x')
        git(deleted, 'add', 'tracked.txt')
        git(deleted, 'commit', '-q', '-m', 'add')
        (deleted / 'tracked.txt').unlink()
        future = self.worktree(app, 'feature/5-future')
        (future / 'new file.txt').write_text('x')
        os.utime(future / 'new file.txt', (4102444800, 4102444800))
        self.data['issues'] = [issue(1), issue(2), issue(3, closing=[pr(9, 'feature/elsewhere', draft=True)]),
                               issue(4), issue(5)]
        result = self.listing()
        self.assertEqual(result['candidates'], [])
        found = {int(c['issue'].split('#')[1]): c for c in result['unfinished']}
        self.assertEqual((found[1]['worktree'], found[1]['dirty']), (str(clean), False))
        self.assertTrue(found[1]['last_activity'])
        self.assertEqual((found[2]['worktree'], found[2]['dirty']), (None, None))
        self.assertTrue(found[2]['last_activity'])
        self.assertEqual((found[3]['dirty'], found[3]['last_activity']), (None, None))
        self.assertTrue(found[4]['dirty'])
        self.assertEqual(found[5]['last_activity'], '2100-01-01T00:00:00+00:00')

    def test_status_paths_with_cr_and_non_utf8_bytes(self):
        app = self.repo()
        carriage = self.worktree(app, 'feature/1-cr')
        (carriage / 'a\rb').write_text('x')
        os.utime(carriage / 'a\rb', (4102444800, 4102444800))
        (carriage / 'HEAD').write_text('x')  # Ambiguous with the revision without `--`.
        latin = self.worktree(app, 'feature/2-latin')
        # Only in the index: macOS cannot create a non-UTF-8 file name.
        blob = subprocess.check_output(['git', 'hash-object', '-w', '--stdin'], cwd=latin, input=b'x').strip()
        subprocess.run([b'git', b'update-index', b'--add', b'--cacheinfo', b'100644,' + blob + b',caf\xe9'],
                       cwd=latin, check=True)
        self.data['issues'] = [issue(1), issue(2)]
        found = self.entries(self.listing())
        self.assertEqual((found[1]['dirty'], found[1]['last_activity']), (True, '2100-01-01T00:00:00+00:00'))
        self.assertTrue(found[2]['dirty'])

    def test_worktree_removed_after_the_session_scan(self):
        app = self.repo()
        gone = self.worktree(app, 'feature/1-gone')
        deleted = self.worktree(app, 'feature/2-deleted')
        self.data['issues'] = [issue(1), issue(2)]
        self.data['vanish'] = [str(gone), str(deleted)]
        # Its branch goes away with the second worktree.
        fake = self.script.parent / 'clean-repos.sh'
        fake.write_text(FAKE_CLEAN + f"""if 'sessions' in sys.argv:
    os.system('git -C {app} worktree prune && git -C {app} branch -q -D feature/2-deleted')
""")
        found = self.entries(self.listing())
        self.assertEqual((found[1]['dirty'], found[2]['dirty'], found[2]['last_activity']), (None, None, None))
        self.assertTrue(found[1]['last_activity'])

    def test_activity_errors_of_a_present_worktree_are_reported(self):
        app = self.repo()
        broken = self.worktree(app, 'feature/1-broken')
        self.data['issues'] = [issue(1)]
        self.data['corrupt'] = [str(broken)]
        _, err = self.call('list', '--org', 'acme', '--priority', 'High', '--count', '1', code=1)
        self.assertIn('git', err)

    def test_exclusions(self):
        app = self.repo()
        busy = self.worktree(app, 'feature/4-busy')
        self.data['sessions'] = {str(busy): 'agent'}
        self.data['prs'] = [pr(20, 'feature/3-ready'), pr(21, 'feature/6-draft', draft=True)]
        self.data['issues'] = [issue(1, blocked=1), issue(2, sub=(5, 3)), issue(3), issue(4), issue(6),
                               issue(8, sub=(3, 3), repo='acme/elsewhere')]
        result = self.listing()
        self.assertEqual({e['issue']: e['reason'] for e in result['excluded']}, {
            'acme/app#1': 'blocked', 'acme/app#2': 'open-sub-issues', 'acme/app#3': 'open-pr',
            'acme/app#4': 'session'})
        self.assertEqual(self.numbers(result), [8])
        [draft], [remote] = result['unfinished'], result['candidates']
        self.assertEqual((draft['action'], draft['draft_pr']['number']), ('resume', 21))
        self.assertIsNone(remote['checkout'])

    def test_merged_branch_is_not_resumed(self):
        app = self.repo()
        self.worktree(app, 'feature/1-done')
        self.data['branch_prs'] = [pr(30, 'feature/1-done', 'MERGED')]
        self.data['issues'] = [issue(1)]
        found = self.listing()['candidates'][0]
        self.assertEqual((found['action'], found['merged_pr']['number']), ('start', 30))

    def test_sort_order_and_lower_tier_only_when_needed(self):
        app = self.repo()
        self.worktree(app, 'feature/1-a')
        self.data['issues'] = [issue(4, created='2026-02-01T00:00:00Z'), issue(3), issue(2, blocking=3), issue(1),
                               issue(9, 'Low', blocking=9)]
        self.data['page_size'] = 1
        self.assertEqual(self.numbers(self.listing()), [2, 3, 4])
        log = Path(f'{self.data_file}.log')
        self.assertNotIn('Low', log.read_text())
        self.assertEqual(self.numbers(self.listing(count=5)), [2, 3, 4, 9])

    def test_label_and_repo_filters_reach_the_search(self):
        self.listing('--exclude-label', 'needs-info', '--exclude-repo', 'business')
        query = Path(f'{self.data_file}.log').read_text()
        self.assertIn('-label:"needs-info"', query)
        self.assertIn('-repo:acme/business', query)

    def test_repo_filter_reaches_the_search(self):
        self.listing('--repo', 'app')
        for query in Path(f'{self.data_file}.log').read_text().splitlines():
            self.assertIn('org:acme', query)
            self.assertIn(' repo:acme/app', query)

    def test_repo_filter_refuses_an_unknown_repository(self):
        self.data['missing_repo'] = True
        out, err = self.call('list', '--org', 'acme', '--priority', 'High', '--count', '1', '--repo', 'nope', code=1)
        self.assertEqual(out, '')
        self.assertIn('next-issue:', err)

    def test_repo_filter_refuses_a_renamed_repository(self):
        self.data['renamed_to'] = 'acme/new-app'
        out, err = self.call('list', '--org', 'acme', '--priority', 'High', '--count', '1', '--repo', 'app', code=1)
        self.assertEqual(out, '')
        self.assertIn('acme/new-app', err)

    def test_exclude_repo_refuses_an_unknown_repository(self):
        self.data['missing_repo'] = True
        out, err = self.call('list', '--org', 'acme', '--priority', 'High', '--count', '1', '--exclude-repo', 'nope', code=1)
        self.assertEqual(out, '')
        self.assertIn('next-issue:', err)

    def test_exclude_repo_refuses_a_renamed_repository(self):
        self.data['renamed_to'] = 'acme/new-business'
        out, err = self.call('list', '--org', 'acme', '--priority', 'High', '--count', '1',
                             '--exclude-repo', 'business', code=1)
        self.assertEqual(out, '')
        self.assertIn('acme/new-business', err)

    def test_repo_and_exclude_repo_are_exclusive(self):
        self.call('list', '--org', 'acme', '--priority', 'High', '--count', '1',
                  '--repo', 'app', '--exclude-repo', 'business', code=2)

    def test_failures_produce_no_partial_output(self):
        app = self.repo()
        silent = self.worktree(app, 'feature/1-a')
        for extra in ({'gh_fail': True}, {'graphql_errors': True}, {'silent': [str(silent)]}):
            self.data = {'issues': [issue(1)], **extra}
            out, err = self.call('list', '--org', 'acme', '--priority', 'High', '--count', '1', code=1)
            self.assertEqual(out, '')
            self.assertIn('next-issue:', err)

    def test_claim_is_exclusive_and_ends_with_its_agent(self):
        self.data['issues'] = [issue(1)]
        first, first_caller = self.agent()
        _, second_caller = self.agent()
        procs = [self.popen('claim', 'acme/app#1', caller=c) for c in (first_caller, second_caller)]
        codes = []
        for proc in procs:
            proc.communicate(timeout=60)
            codes.append(proc.returncode)
        self.assertEqual(sorted(codes), [0, 3])
        winner, loser = (first_caller, second_caller) if codes[0] == 0 else (second_caller, first_caller)
        self.assertEqual(self.call('claim', 'acme/app#1', caller=winner)['status'], 'claimed')
        self.assertEqual(self.listing(caller=loser)['excluded'][0]['reason'], 'claimed')
        self.assertEqual(self.listing(caller=winner)['own_claims'], ['acme/app#1'])
        self.assertEqual(self.call('release', 'acme/app#1', caller=loser, code=3)['reason'], 'claimed')
        self.call('release', 'acme/app#1', caller=winner)
        self.call('claim', 'acme/app#1', caller=first_caller)
        first.kill()
        first.wait()
        self.call('claim', 'acme/app#1', caller=second_caller)

    def test_reused_pid_does_not_keep_a_claim(self):
        self.data['issues'] = [issue(1)]
        _, caller = self.agent()
        self.call('claim', 'acme/app#1', caller=caller)
        record = self.home / '.local/share/agent-config/issue-claims/acme__app__1.json'
        claim = json.loads(record.read_text())
        record.write_text(json.dumps({**claim, 'started': 'Thu Jan 1 00:00:00 1970'}))
        self.assertEqual(self.numbers(self.listing()), [1])
        self.assertFalse(record.exists())

    def test_claim_refusals_and_warnings(self):
        app = self.repo()
        used = self.worktree(app, 'feature/1-a')
        _, caller = self.agent()
        self.data['issues'] = [issue(1), issue(2, blocked=1), {**issue(3), 'state': 'CLOSED'}]
        self.data['sessions'] = {str(used): 'agent'}
        self.assertEqual(self.call('claim', 'acme/app#1', caller=caller, code=3)['reason'], 'session')
        self.data['sessions'] = {str(used): 'caller'}
        self.assertEqual(self.call('claim', 'acme/app#1', caller=caller)['worktree'], str(used))
        self.assertEqual(self.call('claim', 'acme/app#2', caller=caller)['warnings'], ['blocked'])
        self.assertEqual(self.call('claim', 'acme/app#3', caller=caller, code=3)['reason'], 'not-open')
        _, err = self.call('claim', 'acme/app#2', code=1)
        self.assertIn('no agent session', err)


if __name__ == '__main__':
    unittest.main()
