#!/usr/bin/env python3
"""Manage the macOS launchd job that removes finished agent worktrees."""
import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, cast

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('launchd_job', Path(__file__).resolve().parent / 'launchd-job.py')
if spec is None or spec.loader is None:
    raise ImportError('Cannot load launchd-job.py')
launchd_job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launchd_job)

LABEL = 'org.behindthemusictree.agent-config.worktree-reaper'
MARKER = 'launchd-worktree-reaper.plist'


def bash_major(bash: str) -> int:
    result = subprocess.run([bash, '-c', 'echo ${BASH_VERSINFO[0]}'], capture_output=True, text=True, check=True)
    return int(result.stdout.strip())


def build_plist(active: Path, state: Path, git_root: Path, interval: int, min_idle_minutes: int, path: str) -> dict[str, Any]:
    if interval < 300:
        raise ValueError('Sweep interval must be at least 300 seconds')
    if min_idle_minutes < 0:
        raise ValueError('Minimum idle time cannot be negative')
    sweep = active / 'scripts/worktree-sweep.sh'
    if not sweep.is_file():
        raise ValueError(f'No active worktree sweep: {sweep}')
    if not git_root.is_dir():
        raise ValueError(f'Git root not found: {git_root}')
    # clean-repos needs Bash 4+; macOS ships 3.2 as /bin/bash.
    bash = shutil.which('bash', path=path)
    if not bash or bash_major(bash) < 4:
        raise ValueError('Bash 4 or newer is required first on PATH')
    for tool in ('git', 'gh', 'lsof'):
        if not shutil.which(tool, path=path):
            raise ValueError(f'{tool} is required on PATH')
    log = str(state / 'worktree-reaper.log')
    return {
        'Label': LABEL,
        'ProgramArguments': [
            str(Path(bash).resolve()), str(sweep), '--git-root', str(git_root),
            '--min-idle-minutes', str(min_idle_minutes), '--log', log,
        ],
        'StartInterval': interval,
        'RunAtLoad': True,
        'EnvironmentVariables': launchd_job.environment(path),
        'StandardOutPath': log,
        'StandardErrorPath': log,
    }


def install(active: Path, state: Path, agents: Path, git_root: Path, interval: int, min_idle_minutes: int, path: str) -> Path:
    config = build_plist(active, state, git_root, interval, min_idle_minutes, path)
    return cast(Path, launchd_job.install(config, agents, state / MARKER))


def uninstall(state: Path, agents: Path) -> None:
    launchd_job.uninstall(LABEL, agents, state / MARKER)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install', 'uninstall'])
    parser.add_argument('--state', type=Path, default=Path.home() / '.local/share/agent-config')
    parser.add_argument('--agents', type=Path, default=Path.home() / 'Library/LaunchAgents')
    parser.add_argument('--active', type=Path, help='release link the job runs from (default: <state>/current-profile)')
    parser.add_argument('--git-root', type=Path, default=Path.home() / 'git')
    parser.add_argument('--interval', type=int, default=900)
    parser.add_argument('--min-idle-minutes', type=int, default=60)
    args = parser.parse_args()
    try:
        if args.action == 'install':
            # absolute(), not resolve(): the job must keep following the release link.
            state = args.state.absolute()
            active = (args.active or state / 'current-profile').absolute()
            if not active.exists():
                raise ValueError(f'No active release: {active}')
            target = install(active, state, args.agents, args.git_root.absolute(),
                             args.interval, args.min_idle_minutes, os.environ.get('PATH', ''))
            sys.stdout.write(f'Installed {target}\n')
        else:
            uninstall(args.state, args.agents)
            sys.stdout.write('Worktree reaper removed\n')
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.stderr.write(f'Scheduler error: {error}\n')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
