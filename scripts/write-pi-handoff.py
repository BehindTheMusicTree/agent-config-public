#!/usr/bin/env python3
"""Write a Pi handoff recap with launch metadata, then print its resume command.

The metadata line after the header is the machine input: the Pi extension reads it and never runs
a command found in the prose. Repository, branch, integration ref and store come from --dir, not the caller's cwd.
"""
import argparse
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Literal, overload

META_PREFIX = 'agent-config-launch-v1: '
# The reader refuses a whole recap with any line under this prefix, so the writer refuses the same lines.
LAUNCH_PREFIX = 'agent-config-launch-'
PLACEHOLDER = '__RECAP_PATH__'
THINKING = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
PHASES = ('plan', 'plan-complex', 'diag', 'review-deep', 'implement', 'pr-bump-release')
INTEGRATION_BRANCHES = ('main', 'master', 'develop')
TASK = re.compile(r'[0-9]+|[a-z0-9](?:[a-z0-9-]{0,28}[a-z0-9])?')
UNSAFE = re.compile(r'[^A-Za-z0-9._-]')


class Fail(Exception):
    pass


@overload
def git(cwd: str | Path, *args: str, check: Literal[True] = True, stdin: str | None = None) -> str: ...
@overload
def git(cwd: str | Path, *args: str, check: bool, stdin: str | None = None) -> str | None: ...
def git(cwd: str | Path, *args: str, check: bool = True, stdin: str | None = None) -> str | None:
    result = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, input=stdin)
    if result.returncode:
        if check:
            raise Fail(f"git {' '.join(args)} failed in {cwd}: {result.stderr.strip() or 'no output'}")
        return None
    return result.stdout


def single_line(name: str, value: str) -> str:
    if not value or not value.strip():
        raise Fail(f'--{name} must not be empty')
    if '\n' in value or '\r' in value:
        raise Fail(f'--{name} must be a single line')
    return value


def task_line(task: str) -> re.Pattern[str]:
    return re.compile(r'(?:^|\s)task: ' + re.escape(task) + r'\s*$')


def owns(path: Path, task: str) -> bool:
    """True when the recap at path belongs to this task: its first line ends with `task: <task>`."""
    first = path.read_text(encoding='utf-8').split('\n', 1)[0]
    return task_line(task).search(first) is not None


def shq(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def locate(directory: str | Path) -> tuple[Path, str, str, str | None, set[str]]:
    """Return the store directory, the repo and branch names, and the integration branches, all from --dir."""
    listing = git(directory, 'worktree', 'list', '--porcelain')
    main = next((line[len('worktree '):] for line in listing.splitlines() if line.startswith('worktree ')), None)
    if main is None:
        raise Fail(f'no worktree is listed for {directory}')
    common = git(directory, 'rev-parse', '--path-format=absolute', '--git-common-dir').rstrip('\n')
    digest = git(directory, 'hash-object', '--stdin', stdin=common).strip()[:12]
    store = Path(os.environ['HOME']) / '.local/share/agent-config/repos' / digest
    repo = UNSAFE.sub('-', Path(main).name)
    branch = git(directory, 'branch', '--show-current').strip()
    integration = set(INTEGRATION_BRANCHES)
    default = git(directory, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD', check=False)
    if default and default.strip().startswith('origin/'):
        integration.add(default.strip()[len('origin/'):])
    if branch:
        name = branch
    else:
        name = 'detached-' + git(directory, 'rev-parse', '--short', 'HEAD').strip()
    return store, repo, UNSAFE.sub('-', name), (branch or None), integration


def choose_destination(directory: str | Path, task: str) -> tuple[Path, Path]:
    """Return (store, path). The branch path holds the recap unless another task owns it or the branch is shared."""
    store, repo, name, branch, integration = locate(directory)
    task_path = store / f'agent-handoff-{repo}-{name}.task-{task}.md'
    branch_path = store / f'agent-handoff-{repo}-{name}.md'
    if branch is None or branch in integration:
        return store, task_path
    if branch_path.exists() and not owns(branch_path, task):
        return store, task_path
    return store, branch_path


def read_input(args: argparse.Namespace) -> tuple[Path, str, str, str | None, str | None, str, str, str]:
    directory = Path(single_line('dir', args.dir))
    if not directory.is_absolute() or not directory.is_dir():
        raise Fail(f'--dir must be an existing absolute directory: {args.dir}')
    provider = single_line('provider', args.provider)
    model = single_line('model', args.model)
    instruction = single_line('instruction', args.instruction)
    task = single_line('task', args.task)
    if not TASK.fullmatch(task):
        raise Fail(f'--task must be an issue number or a kebab-case slug of at most 30 characters: {task}')
    if args.thinking is not None and args.thinking not in THINKING:
        raise Fail(f'--thinking must be one of {", ".join(THINKING)}: {args.thinking}')
    if args.phase is not None and args.phase not in PHASES:
        raise Fail(f'--phase must be one of {", ".join(PHASES)}: {args.phase}')
    body = sys.stdin.read()
    if not body.strip():
        raise Fail('the recap on stdin is empty')
    first = body.split('\n', 1)[0]
    if task_line(task).search(first) is None:
        raise Fail(f'the first line of the recap must end with `task: {task}`')
    if any(line.startswith(LAUNCH_PREFIX) for line in body.split('\n')):
        raise Fail(f'the recap must not contain a line starting with {LAUNCH_PREFIX}')
    return directory, provider, model, args.thinking, args.phase, instruction, task, body


def command_line(directory: str | Path, provider: str, model: str, thinking: str | None, phase: str | None, instruction: str, path: str) -> str:
    parts = [f'cd {shq(str(directory))} && pi --provider {shlex.quote(provider)} --model {shlex.quote(model)}']
    if thinking:
        parts.append(f'--thinking {thinking}')
    if phase:
        parts.append(f'--agent-config-phase {phase}')
    parts.append(f'{shq("@" + path)} {shq(instruction)}')
    return ' '.join(parts)


def write_atomic(store: Path, dest: Path, content: str) -> None:
    fd, temp = tempfile.mkstemp(dir=store, prefix='.' + dest.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.chmod(temp, 0o644)
        os.replace(temp, dest)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('--dir', required=True)
    parser.add_argument('--task', required=True)
    parser.add_argument('--provider', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--thinking')
    parser.add_argument('--phase')
    parser.add_argument('--instruction', required=True)
    args = parser.parse_args(argv)
    try:
        directory, provider, model, thinking, phase, instruction, task, body = read_input(args)
        store = locate(directory)[0]
        store.mkdir(parents=True, exist_ok=True)
        lock = os.open(store, os.O_RDONLY)
        try:
            # Selection and replacement happen under one lock, so two writers cannot pick the same file.
            fcntl.flock(lock, fcntl.LOCK_EX)
            store, dest = choose_destination(directory, task)
            if dest.exists() and not owns(dest, task):
                raise Fail(f'refusing to overwrite {dest}: it belongs to another task')
            path = str(dest)
            metadata = {'client': 'pi', 'dir': str(directory), 'provider': provider, 'model': model,
                        'thinking': thinking, 'recapPath': path, 'instruction': instruction}
            # Only a routed launch carries a phase, so the record of any other launch keeps its fields.
            if phase:
                metadata['phase'] = phase
            header, _, rest = body.partition('\n')
            # The placeholder is replaced in the recap text only, so the record and the printed command agree.
            content = (f'{header.replace(PLACEHOLDER, path)}\n{META_PREFIX}{json.dumps(metadata, ensure_ascii=False)}\n'
                       f'{rest.replace(PLACEHOLDER, path)}')
            command = command_line(directory, provider, model, thinking, phase, instruction, path)
            write_atomic(store, dest, content)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)
    except Fail as error:
        print(f'write-pi-handoff: {error}', file=sys.stderr)
        return 1
    print(f'written: {path}')
    print(command)
    return 0


if __name__ == '__main__':
    sys.exit(main())
