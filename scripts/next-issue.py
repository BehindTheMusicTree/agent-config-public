#!/usr/bin/env python3
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, overload


SHELL = Path(__file__).resolve().with_name('clean-repos.sh')
SLUG = r'[a-zA-Z0-9._-]+'
ISSUE_KEY = re.compile(rf'({SLUG})/({SLUG})#([1-9][0-9]*)')
ORIGIN = re.compile(rf'(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)({SLUG})/({SLUG})/?')
PR_FIELDS = 'number url state isDraft headRefName repository{nameWithOwner} headRepository{nameWithOwner}'
ISSUE_FIELDS = '''
number title url state createdAt repository{nameWithOwner isArchived} issueType{name}
subIssuesSummary{total completed} issueDependenciesSummary{blockedBy blocking}
closedByPullRequestsReferences(first: 50, includeClosedPrs: true){
  pageInfo{hasNextPage} nodes{''' + PR_FIELDS + '''}
}'''
SESSION_STATES = {'unknown', 'agent', 'process-churn', 'caller', 'busy', 'leftover', 'idle'}
OCCUPIED = {'unknown', 'agent', 'process-churn', 'caller'}


class CommandError(Exception):
    pass

Repos = dict[str, tuple[Path, tuple[tuple[Path, str], ...], list[str]]]
Work = list[tuple[str | None, Path | None]]


@overload
def run(*command: str | Path, env: Mapping[str, str] | None = None) -> str: ...
@overload
def run(*command: str | Path, env: Mapping[str, str] | None = None, none_on: int) -> str | None: ...
def run(*command: str | Path, env: Mapping[str, str] | None = None, none_on: int | None = None) -> str | None:
    result = subprocess.run(command, capture_output=True, text=True, timeout=600, env=env)
    if result.returncode == none_on and not result.stderr:
        return None
    if result.returncode:
        raise CommandError(f'{command[0]} {command[1]} exited {result.returncode}: {result.stderr.strip()}')
    return result.stdout


def status_changes(worktree: Path) -> list[str]:
    """`XY path` entries of `git status`, read as bytes: text mode rewrites CR and rejects non-UTF-8 names."""
    # --no-optional-locks: do not take the index lock of a worktree another session may be using.
    result = subprocess.run(('git', '--no-optional-locks', '-C', worktree, 'status', '--porcelain=v1', '-z', '-uall',
                             '--no-renames'), capture_output=True, timeout=600)
    if result.returncode:
        raise CommandError(f'git status exited {result.returncode}: {os.fsdecode(result.stderr).strip()}')
    return [os.fsdecode(entry) for entry in result.stdout.split(b'\0')[:-1]]


def graphql(query: str, **variables: str | int | None) -> Any:
    args = [arg for key, value in variables.items() if value is not None
            for arg in ('-F' if isinstance(value, int) else '-f', f'{key}={value}')]
    result = json.loads(run('gh', 'api', 'graphql', '-f', f'query={query}', *args))
    if result.get('errors'):
        raise CommandError(json.dumps(result['errors'], ensure_ascii=False))
    return result['data']


def search(qualifiers: str, kind: str, fields: str) -> list[dict[str, Any]]:
    query = '''query($q:String!, $cursor:String) {
      search(type:ISSUE_ADVANCED, query:$q, first:50, after:$cursor) {
        pageInfo{hasNextPage endCursor} nodes{... on ''' + kind + '{' + fields + '}}}}'
    cursor = None
    nodes = []
    while True:
        page = graphql(query, q=qualifiers, cursor=cursor)['search']
        nodes.extend(page['nodes'])
        if not page['pageInfo']['hasNextPage']:
            return nodes
        next_cursor = page['pageInfo']['endCursor']
        if not next_cursor or next_cursor == cursor:
            raise CommandError('GitHub search pagination did not advance')
        cursor = next_cursor


def issue_key(issue: dict[str, Any]) -> str:
    return f"{issue['repository']['nameWithOwner']}#{issue['number']}"


def branch_number(branch: str) -> int | None:
    name = branch.rsplit('/', 1)[-1]
    if branch.startswith('dependabot/'):
        return None
    # A trailing number after another number is a version (`…-v7-0-4`), not an issue.
    match = re.match(r'^([1-9][0-9]*)(?:-|$)', name) or re.search(r'(?<![0-9])-([1-9][0-9]*)$', name)
    return int(match[1]) if match else None


def operation_branches(path: Path) -> list[str]:
    """Branches a rebase or bisect holds while HEAD is detached, as `git_operation_branches` in clean-repos.sh."""
    gitdir = Path(run('git', '-C', path, 'rev-parse', '--absolute-git-dir').strip())
    branches = []
    for name in ('rebase-merge/head-name', 'rebase-merge/update-refs', 'rebase-apply/head-name', 'BISECT_START'):
        file = gitdir / name
        if file.is_file():
            for line in file.read_text().splitlines():
                if line.startswith('refs/heads/'):
                    branches.append(line.removeprefix('refs/heads/'))
                elif name == 'BISECT_START':
                    branches.append(line)
    return branches


def indexed_worktrees(repo: Path, local_branches: set[str]) -> Iterator[tuple[Path, str]]:
    """(path, branch) pairs, with an empty branch for a detached HEAD outside any operation."""
    raw = run('git', '-C', repo, 'worktree', 'list', '--porcelain', '-z')
    for record in raw.split('\0\0'):
        fields: dict[str, str] = {key: value for key, _, value in
                                  (line.partition(' ') for line in record.split('\0') if line)}
        # A deleted worktree cannot be in use. Git calls it prunable unless it is locked.
        if 'worktree' in fields and not {'bare', 'prunable'} & fields.keys():
            path = Path(fields['worktree']).resolve()
            if not path.is_dir():
                continue
            branch = fields.get('branch', '').removeprefix('refs/heads/')
            held_branches = [branch] if branch else []
            if not branch:
                # A bisect started from a detached HEAD records a commit, not a branch.
                held_branches = [b for b in operation_branches(path) if b in local_branches]
            for held in held_branches or ['']:
                yield path, held


def local_repos(root: Path, org: str) -> Repos:
    repos: Repos = {}
    for directory in sorted(root.iterdir()):
        # The same repositories as `clean-repos.sh`, whose glob skips hidden directories.
        if directory.name.startswith('.') or not (directory / '.git').is_dir():
            continue
        # Exit 1 is a repository without an origin remote.
        origin = (run('git', '-C', directory, 'config', '--get', 'remote.origin.url', none_on=1) or '').strip()
        match = ORIGIN.fullmatch(origin)
        if not match or match[1].casefold() != org.casefold():
            continue
        key = f'{match[1]}/{match[2].removesuffix(".git")}'.casefold()
        checkout = directory.resolve()
        if key in repos:
            if repos[key][0] != checkout:
                raise CommandError(f'multiple local clones of {key} under {root}')
            continue
        branches = run('git', '-C', checkout, 'for-each-ref', '--format=%(refname:strip=2)', 'refs/heads').splitlines()
        worktrees = tuple(indexed_worktrees(checkout, set(branches)))
        repos[key] = (checkout, worktrees, branches)
    return repos


def open_prs(org: str) -> list[dict[str, Any]]:
    return search(f'org:{org} is:pr is:open archived:false', 'PullRequest', PR_FIELDS)


def pr_identity(pr: dict[str, Any]) -> tuple[str, int]:
    return pr['repository']['nameWithOwner'], pr['number']


def related_prs(issue: dict[str, Any], prs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    references = issue['closedByPullRequestsReferences']
    if references['pageInfo']['hasNextPage']:
        raise CommandError(f'too many closing PRs for {issue_key(issue)}')
    repo = issue['repository']['nameWithOwner'].casefold()
    linked = {pr_identity(pr): pr for pr in references['nodes']}
    for pr in prs:
        head = pr['headRepository']
        if head and head['nameWithOwner'].casefold() == repo and branch_number(pr['headRefName']) == issue['number']:
            linked[pr_identity(pr)] = pr
    return list(linked.values())


def local_work(issue: dict[str, Any], prs: list[dict[str, Any]], repos: Repos) -> tuple[Path | None, Work]:
    repo = issue['repository']['nameWithOwner'].casefold()
    if repo not in repos:
        return None, []
    checkout, worktrees, branches = repos[repo]
    heads = {pr['headRefName'] for pr in prs if pr['headRepository']
             and pr['headRepository']['nameWithOwner'].casefold() == repo}
    matches = {b for b in branches if b in heads or branch_number(b) == issue['number']}
    found: Work = [(b, p) for p, b in worktrees if b in matches]
    found += [(None, p) for p, b in worktrees if not b and p != checkout
               and branch_number(p.name.partition('-')[2]) == issue['number']]
    checked_out = {b for b, _ in found}
    found = list(dict.fromkeys(found))
    found.extend((b, None) for b in matches - checked_out)
    return checkout, sorted(found, key=lambda pair: (pair[1] is None, pair[0] or '', str(pair[1])))


def session_states(root: Path, paths: Iterable[Path]) -> dict[Path, tuple[str, str]]:
    paths = sorted(set(paths))
    if not paths:
        return {}
    for path in paths:
        if any(c in str(path) for c in '\t\n\r'):
            raise CommandError(f'unsupported worktree path: {str(path)!r}')
    args = [arg for path in paths for arg in ('--only-path', str(path))]
    result = {}
    for line in run(SHELL, 'sessions', root, *args).splitlines():
        prefix, reported, state, detail = line.split('\t', 3)
        if prefix != 'session' or state not in SESSION_STATES:
            raise CommandError(f'invalid session report for {reported}')
        result[Path(reported)] = (state, detail.strip())
    if set(paths) != result.keys():
        raise CommandError(f"missing or unexpected session reports: {', '.join(map(str, set(paths) ^ result.keys()))}")
    return result


def caller_agent(root: Path) -> dict[str, Any] | None:
    output = run(SHELL, 'caller-agent', root, none_on=1)
    if output is None:
        return None
    pid, started, agent = output.rstrip('\n').split('\t')
    return {'pid': int(pid), 'started': started, 'agent': agent}


def process_starts() -> dict[int, str]:
    starts = {}
    # Same locale as `clean-repos.sh caller-agent`, whose start times these are compared with.
    for line in run('ps', '-axo', 'pid=,stat=,lstart=', env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC0'}).splitlines():
        pid, state, *started = line.split()
        if not state.startswith('Z'):
            starts[int(pid)] = ' '.join(started)
    return starts


def claim_store() -> Path:
    return Path.home() / '.local/share/agent-config/issue-claims'


def claim_path(key: str) -> Path:
    return claim_store() / f'{key.casefold().replace("/", "__").replace("#", "__")}.json'


@contextmanager
def claim_lock() -> Iterator[None]:
    store = claim_store()
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (store / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def same_agent(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    return bool(a and b and (a['pid'], a['started']) == (b['pid'], b['started']))


def read_claim(path: Path, starts: dict[int, str]) -> dict[str, Any] | None:
    try:
        record = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    if path != claim_path(record['issue']) or not record['started'] or not isinstance(record['pid'], int):
        raise CommandError(f'invalid reservation: {path}')
    return record if starts.get(record['pid']) == record['started'] else None


def live_claims() -> dict[Path, dict[str, Any]]:
    claims = {}
    with claim_lock():
        starts = process_starts()
        for path in sorted(claim_store().glob('*.json')):
            claim = read_claim(path, starts)
            if claim:
                claims[path] = claim
            else:
                path.unlink()
    return claims


def write_claim(path: Path, record: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(record, file)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def latest_branch_prs(branches: Iterable[tuple[str, str]]) -> dict[tuple[str, str | None], Any]:
    result: dict[tuple[str, str | None], Any] = {}
    keys = sorted(set(branches))
    for offset in range(0, len(keys), 40):
        batch = keys[offset:offset + 40]
        grouped: dict[str, list[tuple[int, str]]] = {}
        for number, (repo, branch) in enumerate(batch):
            grouped.setdefault(repo, []).append((number, branch))
        fields = []
        for i, (repo, branches_for_repo) in enumerate(grouped.items()):
            owner, name = map(json.dumps, repo.split('/'))
            lookups = ' '.join(
                f'b{n}:pullRequests(headRefName:{json.dumps(b)}, first:20, '
                'orderBy:{field:CREATED_AT,direction:DESC}){nodes{' + PR_FIELDS + '}}'
                for n, b in branches_for_repo
            )
            fields.append(f'r{i}:repository(owner:{owner}, name:{name}){{{lookups}}}')
        data = graphql('query{' + ' '.join(fields) + '}')
        for group in data.values():
            for alias, connection in group.items():
                repo, branch = batch[int(alias[1:])]
                result[repo, branch] = next((pr for pr in connection['nodes'] if pr['headRepository']
                                            and pr['headRepository']['nameWithOwner'].casefold() == repo.casefold()), None)
    return result


def policy_exclusions(issue: dict[str, Any], prs: list[dict[str, Any]]) -> list[str]:
    reasons = []
    if issue['issueDependenciesSummary']['blockedBy']:
        reasons.append('blocked')
    sub = issue['subIssuesSummary']
    if sub['total'] > sub['completed']:
        reasons.append('open-sub-issues')
    if any(pr['state'] == 'OPEN' and not pr['isDraft'] for pr in prs):
        reasons.append('open-pr')
    return reasons


def candidate(issue: dict[str, Any], priority: str | None, prs: list[dict[str, Any]], checkout: Path | None, work: Work, latest: dict[tuple[str, str | None], Any]) -> dict[str, Any]:
    repo = issue['repository']['nameWithOwner']
    branch, path = next(((b, p) for b, p in work if not b or not latest.get((repo, b))
                         or latest[repo, b]['state'] != 'MERGED'), (None, None))
    merged = [latest[repo, b] for b, _ in work if latest.get((repo, b)) and latest[repo, b]['state'] == 'MERGED']
    draft = next((pr for pr in prs if pr['state'] == 'OPEN' and pr['isDraft']), None)
    return {
        'issue': issue_key(issue), 'title': issue['title'], 'url': issue['url'],
        'type': issue['issueType']['name'] if issue['issueType'] else None,
        'priority': priority, 'blocking': issue['issueDependenciesSummary']['blocking'], 'created_at': issue['createdAt'],
        'checkout': str(checkout) if checkout else None, 'action': 'resume' if path or branch or draft else 'start',
        'branch': branch, 'worktree': str(path) if path else None,
        'draft_pr': draft, 'merged_pr': (merged + [pr for pr in prs if pr['state'] == 'MERGED'] + [None])[0],
    }


def reflog_times(repo: Path, ref: str) -> list[float]:
    # `@{<seconds>}`; empty without a reflog.
    entry = run('git', '-C', repo, 'log', '-g', '-1', '--date=unix', '--format=%gd', ref, '--').strip()
    return [int(entry.rsplit('@{', 1)[1].rstrip('}'))] if entry else []


def local_activity(checkout: Path | None, branch: str | None, worktree: Path | None) -> dict[str, Any]:
    """Whether unfinished work has uncommitted changes, and when anything local last recorded it."""
    if worktree:
        try:
            times = reflog_times(worktree, 'HEAD')
            changes = status_changes(worktree)
        except CommandError:
            # Another process may remove the worktree after the session scan.
            if worktree.is_dir():
                raise
        else:
            for change in changes:
                try:
                    times.append((worktree / change[3:]).lstat().st_mtime)
                except (FileNotFoundError, NotADirectoryError):
                    pass  # Deleted in the worktree.
            return activity(bool(changes), times)
    times = []
    if checkout and branch and checkout.is_dir():
        ref = f'refs/heads/{branch}'
        # The branch can be deleted together with its worktree.
        if run('git', '-C', checkout, 'rev-parse', '--verify', '--quiet', ref, none_on=1):
            times = reflog_times(checkout, ref)
    return activity(None, times)


def activity(dirty: bool | None, times: list[float]) -> dict[str, Any]:
    last = datetime.fromtimestamp(int(max(times)), timezone.utc).isoformat() if times else None
    return {'dirty': dirty, 'last_activity': last}


def require_repo(org: str, repo: str) -> None:
    # Next to org:, the search ignores a repo: or -repo: it cannot resolve, including a renamed one, and reports
    # no error. The lookup follows renames, so the returned name must match.
    query = 'query($owner:String!, $repo:String!){repository(owner:$owner, name:$repo){nameWithOwner}}'
    found = graphql(query, owner=org, repo=repo)['repository']['nameWithOwner']
    if found.casefold() != f'{org}/{repo}'.casefold():
        raise CommandError(f'repository {org}/{repo} is now {found}')


def list_issues(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    for repo in [*([args.repo] if args.repo else []), *args.exclude_repo]:
        require_repo(args.org, repo)
    repos = local_repos(args.git_root, args.org)
    prs = open_prs(args.org)
    candidates, unfinished, excluded = [], [], []
    caller = caller_agent(args.git_root)
    claims = live_claims()
    own = [claim['issue'] for claim in claims.values() if same_agent(claim, caller)]
    filters = ' '.join([*(f'-label:{json.dumps(label)}' for label in args.exclude_label),
                        *(f'-repo:{args.org}/{repo}' for repo in args.exclude_repo),
                        *([f'repo:{args.org}/{args.repo}'] if args.repo else [])])
    seen = set()
    for priority in args.priority:
        query = f'org:{args.org} is:issue is:open archived:false field.priority:{json.dumps(priority)} {filters}'
        eligible = []
        for issue in search(query, 'Issue', ISSUE_FIELDS):
            key = issue_key(issue)
            if key in seen:
                continue
            seen.add(key)
            related = related_prs(issue, prs)
            reasons = policy_exclusions(issue, related)
            reservation = claims.get(claim_path(key))
            if reasons:
                excluded.append({'issue': key, 'priority': priority, 'reason': reasons[0]})
            elif reservation:
                excluded.append({'issue': key, 'priority': priority, 'reason': 'claimed', 'detail': reservation['pid']})
            else:
                checkout, work = local_work(issue, related, repos)
                eligible.append((issue, related, checkout, work))
        sessions = session_states(args.git_root, (p for _, _, _, work in eligible for _, p in work if p))
        free = []
        for issue, related, checkout, work in eligible:
            match = next((sessions[p] for _, p in work if p and sessions[p][0] in OCCUPIED), None)
            if match:
                excluded.append({'issue': issue_key(issue), 'priority': priority, 'reason': 'session',
                                 'detail': match[1] or match[0]})
            else:
                free.append((issue, related, checkout, work))
        latest = latest_branch_prs((issue['repository']['nameWithOwner'], b) for issue, _, _, work in free
                                  for b, _ in work if b)
        tier = [candidate(issue, priority, related, checkout, work, latest) for issue, related, checkout, work in free]
        tier.sort(key=lambda c: (-c['blocking'], c['created_at'], c['issue']))
        for entry in tier:
            if entry['action'] == 'start':
                candidates.append(entry)
                continue
            checkout, worktree = (Path(p) if p else None for p in (entry['checkout'], entry['worktree']))
            unfinished.append({**entry, **local_activity(checkout, entry['branch'], worktree)})
        if len(candidates) >= args.count:
            break
    return {'candidates': candidates[:args.count], 'unfinished': unfinished, 'excluded': excluded,
            'own_claims': own}, 0


def required_caller(root: Path) -> dict[str, Any]:
    caller = caller_agent(root)
    if not caller:
        raise CommandError('no agent session above this process: nothing to reserve for')
    return caller


def refuse(reason: str) -> tuple[dict[str, Any], int]:
    return {'status': 'refused', 'reason': reason}, 3


def claim_issue(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    match = ISSUE_KEY.fullmatch(args.issue)
    if match is None:
        raise CommandError(f'expected OWNER/REPO#N, got {args.issue!r}')
    owner, repo, number = match.groups()
    caller = required_caller(args.git_root)
    query = '''query($owner:String!, $repo:String!, $number:Int!){
      repository(owner:$owner, name:$repo){issue(number:$number){''' + ISSUE_FIELDS + '}}}'
    issue = graphql(query, owner=owner, repo=repo, number=int(number))['repository']['issue']
    if not issue or issue['state'] != 'OPEN' or issue['repository']['isArchived']:
        return refuse('not-open')
    related = related_prs(issue, open_prs(owner))
    warnings = policy_exclusions(issue, related)
    path = claim_path(issue_key(issue))
    checkout, work = local_work(issue, related, local_repos(args.git_root, owner))
    sessions = session_states(args.git_root, (p for _, p in work if p))
    occupied = any(state in OCCUPIED - {'caller'} for state, _ in sessions.values())
    latest = latest_branch_prs((issue['repository']['nameWithOwner'], b) for b, _ in work if b)
    data = candidate(issue, None, related, checkout, work, latest)
    # No GitHub call under the lock: it would block every other list, claim and release.
    with claim_lock():
        existing = read_claim(path, process_starts())
        if existing and not same_agent(existing, caller):
            return refuse('claimed')
        if occupied:
            return refuse('session')
        if not existing:
            write_claim(path, {'issue': issue_key(issue), **caller, 'claimed_at': datetime.now(timezone.utc).isoformat()})
    return {'status': 'claimed', **data, 'warnings': warnings}, 0


def release_issue(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    caller = required_caller(args.git_root)
    path = claim_path(args.issue)
    with claim_lock():
        existing = read_claim(path, process_starts())
        if existing and not same_agent(existing, caller):
            return refuse('claimed')
        path.unlink(missing_ok=True)
    return {'status': 'released'}, 0


def slug(value: str) -> str:
    if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9._-]*', value) or value in {'.', '..'}:
        raise argparse.ArgumentTypeError('expected a GitHub organization or repository name')
    return value


def issue_arg(value: str) -> str:
    if not ISSUE_KEY.fullmatch(value):
        raise argparse.ArgumentTypeError('expected OWNER/REPO#N')
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description='Find and locally reserve an available GitHub issue')
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('list')
    listing.add_argument('--org', required=True, type=slug)
    listing.add_argument('--priority', action='append', required=True)
    listing.add_argument('--count', type=int, required=True)
    listing.add_argument('--exclude-label', action='append', default=[])
    repositories = listing.add_mutually_exclusive_group()
    repositories.add_argument('--repo', type=slug)
    repositories.add_argument('--exclude-repo', action='append', type=slug, default=[])
    for name in ('claim', 'release'):
        commands.add_parser(name).add_argument('issue', type=issue_arg)
    for command in commands.choices.values():
        command.add_argument('--git-root', type=Path, default=Path.home() / 'git')
    args = parser.parse_args()
    args.git_root = args.git_root.resolve()
    if args.command == 'list' and (args.count < 1 or len(args.priority) != len(set(args.priority))):
        parser.error('list needs a positive --count and distinct priorities')
    try:
        data, status = {'list': list_issues, 'claim': claim_issue, 'release': release_issue}[args.command](args)
    except (CommandError, OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        sys.stderr.write(f'next-issue: {exc}\n')
        return 1
    sys.stdout.write(json.dumps(data, ensure_ascii=False) + '\n')
    return status


if __name__ == '__main__':
    sys.exit(main())
