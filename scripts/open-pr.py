#!/usr/bin/env python3
"""Open the pull request of the current branch after checking its description against the PR template.

The create-pr skill runs this instead of `gh pr create`, which the Pi command guard refuses. The body is always the
per-worktree pr-description.md (create-pr step 8), passed to gh unchanged. Every check runs before gh creates anything,
so a refusal never leaves a half-made pull request behind; a failure after creation names the URL and stops.
"""

import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent
BUILTIN_SECTIONS = ('Summary', 'Issues', 'Changes', 'Test plan', 'Screenshots', 'Risk', 'How to revert',
                    'Deployment notes', 'Post-deploy verification')
HEADING = re.compile(r'^## (.+?)\s*$')
FENCE = re.compile(r'^\s*(```|~~~)')
INLINE_OR_COMMENT = re.compile(r'(?<!`)(`+)(?!`)|<!--')
BLOCK_START = re.compile(r'^\s*$|^ {0,3}(?:#{1,6} |```|~~~|<!--)|^(?: {4}|\t)')
PULL_URL = re.compile(r'https://\S+/pull/(\d+)')


class OpenPRError(Exception):
    pass


def load_pr_context() -> Any:
    spec = importlib.util.spec_from_file_location('pr_context', ROOT / 'pr-context.py')
    if spec is None or spec.loader is None:
        raise OpenPRError(f'cannot load {ROOT / "pr-context.py"}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sections(text: str) -> list[tuple[str, str]]:
    """Return (title, content) for each visible `## ` heading outside a fenced code block."""
    found: list[tuple[str, list[str]]] = []
    fence: str | None = None
    in_comment = False
    inline_lines = 0
    inline_end = 0
    lines = text.split('\n')
    for index, line in enumerate(lines):
        can_head = not in_comment and not inline_lines and HEADING.match(line) is not None
        indented = line.startswith(('    ', '\t'))
        opening = None if in_comment or inline_lines or indented else FENCE.match(line)
        if opening:
            marker = opening.group(1)
            fence = None if fence == marker else (fence or marker)
        if fence is None and not opening and (not indented or in_comment):
            visible = []
            if inline_lines:
                inline_lines -= 1
                end = len(line) if inline_lines else inline_end
                visible.append(line[:end])
                line = line[end:]
            while line:
                if in_comment:
                    _, comment_end, line = line.partition('-->')
                    in_comment = not comment_end
                    continue
                token = INLINE_OR_COMMENT.search(line)
                if token is None:
                    visible.append(line)
                    break
                visible.append(line[:token.start()])
                line = line[token.end():]
                marker = token.group()
                if marker == '<!--':
                    in_comment = True
                    continue
                visible.append(marker)
                closing = re.compile(rf'(?<!`){marker}(?!`)')
                match = closing.search(line)
                if match:
                    visible.append(line[:match.end()])
                    line = line[match.end():]
                    continue
                for next_index in range(index + 1, len(lines)):
                    candidate = lines[next_index]
                    if BLOCK_START.match(candidate):
                        break
                    match = closing.search(candidate)
                    if match:
                        inline_lines = next_index - index
                        inline_end = match.end()
                        visible.append(line)
                        line = ''
                        break
            line = ''.join(visible)
        heading = HEADING.match(line) if can_head and fence is None else None
        if heading:
            found.append((heading.group(1), []))
        elif found:
            found[-1][1].append(line)
    return [(title, '\n'.join(lines)) for title, lines in found]


def template_for(pr_context: Any, root: Path) -> tuple[str, list[str]]:
    """Return (name for messages, required section titles) of the template this repository uses."""
    template = pr_context.pr_template(root, True)
    if template['source'] == 'local':
        return template['path'], [t for t, _ in sections((root / template['path']).read_text(encoding='utf-8'))]
    if template['source'] == 'org':
        owner, _ = pr_context.owner_repo(root)
        path = template['path'].split(':', 1)[1]
        _, text = pr_context.gh_api('-H', 'Accept: application/vnd.github.raw+json', f'repos/{owner}/.github/contents/{path}')
        return template['path'], [t for t, _ in sections(text)]
    return 'the built-in template', list(BUILTIN_SECTIONS)


def section_errors(body: str, required: list[str]) -> list[str]:
    errors = []
    for title in required:
        contents = [content for found, content in sections(body) if found == title]
        if not contents:
            errors.append(f'  missing section: ## {title}')
        elif not any(content.strip() for content in contents):
            errors.append(f'  empty section: ## {title}')
    return errors


def git_output(root: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, check=True,
                          timeout=60).stdout.strip()


def pushed_head(root: Path, branch: str) -> str:
    head = git_output(root, 'rev-parse', 'HEAD')
    result = subprocess.run(['git', '-C', str(root), 'ls-remote', '--exit-code', 'origin', f'refs/heads/{branch}'],
                            capture_output=True, text=True, check=False, timeout=60)
    if result.returncode == 2:
        raise OpenPRError(f'Push {branch} first: origin has no such branch, HEAD is {head}')
    if result.returncode != 0:
        raise OpenPRError(f'git ls-remote origin failed: {result.stderr.strip()}')
    remote = result.stdout.split()[0]
    if remote != head:
        raise OpenPRError(f'Push {branch} first: origin has {remote}, HEAD is {head}')
    return head


def open_pull_request(args: argparse.Namespace) -> str:
    pr_context = load_pr_context()
    root = Path(git_output(Path.cwd(), 'rev-parse', '--show-toplevel'))
    try:
        branch = git_output(root, 'symbolic-ref', '--short', 'HEAD')
    except subprocess.CalledProcessError as error:
        raise OpenPRError('HEAD is detached; check out the branch to open') from error
    if branch == args.base:
        raise OpenPRError(f'the current branch is the base {args.base}; open the PR from a feature branch')
    head = pushed_head(root, branch)

    body_path = Path(git_output(root, 'rev-parse', '--path-format=absolute', '--git-path', 'pr-description.md'))
    if not body_path.is_file():
        raise OpenPRError(f'{body_path} is missing; write the PR body there first (create-pr step 8)')
    body = body_path.read_text(encoding='utf-8')
    if not body.strip():
        raise OpenPRError(f'{body_path} is empty')

    name, required = template_for(pr_context, root)
    errors = section_errors(body, required)
    if errors:
        raise OpenPRError('\n'.join([f'{body_path} does not follow the PR template {name}', *errors]))

    command = ['gh', 'pr', 'create', '--head', branch, '--base', args.base, '--title', args.title,
               '--body-file', str(body_path)]
    if args.draft:
        command.append('--draft')
    try:
        created = subprocess.run(command, capture_output=True, text=True, check=False, timeout=300, cwd=root)
    except subprocess.TimeoutExpired as error:
        raise OpenPRError(f'gh pr create timed out; check with gh pr list --head {branch} before retrying') from error
    if created.returncode != 0:
        raise OpenPRError(f'gh pr create failed: {created.stderr.strip()}')
    link = PULL_URL.search(created.stdout)
    if not link:
        raise OpenPRError(f'gh pr create printed no pull request URL: {created.stdout.strip()}; '
                          f'look it up with gh pr list --head {branch} before retrying')
    url = link.group(0)

    try:
        viewed = subprocess.run(['gh', 'pr', 'view', link.group(1), '--json', 'number,url,headRefOid,baseRefName,isDraft'],
                                capture_output=True, text=True, check=False, timeout=60, cwd=root)
    except subprocess.TimeoutExpired as error:
        raise OpenPRError(f'{url} was created but read-back timed out; do not run gh pr create again') from error
    if viewed.returncode != 0:
        raise OpenPRError(f'{url} was created but could not be read back: {viewed.stderr.strip()}; '
                          'do not run gh pr create again')
    try:
        info = json.loads(viewed.stdout)
        actual_head = info['headRefOid']
    except (ValueError, KeyError, TypeError) as error:
        raise OpenPRError(f'{url} was created but read-back was invalid; do not run gh pr create again') from error
    if actual_head != head:
        raise OpenPRError(f'{url} has head {info["headRefOid"]}, HEAD is {head}; check it before any other action')
    return json.dumps(info, indent=2)


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Open the PR of the current branch from pr-description.md.')
    parser.add_argument('--base', required=True, help='base branch of the pull request')
    parser.add_argument('--title', required=True, help='pull request title (Conventional Commits)')
    parser.add_argument('--draft', action='store_true', help='open as a draft')
    parser.add_argument('--dry-run', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.dry_run:
        parser.error('--dry-run is refused: gh may push commits for it; run the checks by opening the PR')
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    try:
        print(open_pull_request(args))
    except (OpenPRError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'open-pr: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
