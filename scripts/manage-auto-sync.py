#!/usr/bin/env python3
"""Manage the optional macOS launchd job for release synchronization."""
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

LABEL = 'org.behindthemusictree.agent-config.sync'


def build_plist(active: Path, state: Path, interval: int, path: str, profile: Path | None, kiro_home: Path | None = None, pi_home: Path | None = None) -> dict[str, Any]:
    if interval < 300:
        raise ValueError('Sync interval must be at least 300 seconds')
    if profile is None:
        raise ValueError('A release profile is required: pass --profile <file>')
    profile = profile.expanduser().resolve()
    if not profile.is_file():
        raise ValueError(f'Profile not found: {profile}')
    runner = active / 'scripts/prepare-remote-release.py'
    if not runner.is_file():
        raise ValueError(f'No active release updater: {runner}')
    python = shutil.which('python3')
    if not python:
        raise ValueError('python3 is required')
    arguments = [str(Path(python).resolve()), str(runner), '--sync-local', '--releases', str(state / 'releases')]
    arguments.extend(['--profile', str(profile)])
    for flag, name, home in (('--kiro-home', 'Kiro', kiro_home), ('--pi-home', 'Pi', pi_home)):
        if home is not None:
            if flag not in runner.read_text(encoding='utf-8'):
                raise ValueError(f'The active release predates {name} support; synchronize a newer release first')
            arguments.extend([flag, str(home.expanduser().resolve())])
    if sys.platform == 'darwin':
        if '--alert' not in runner.read_text(encoding='utf-8'):
            raise ValueError('The active release predates alert support; synchronize a newer release first')
        arguments.extend(['--alert', 'macos'])
    return {
        'Label': LABEL,
        'ProgramArguments': arguments,
        'StartInterval': interval,
        'RunAtLoad': True,
        'EnvironmentVariables': launchd_job.environment(path),
        'StandardOutPath': str(state / 'auto-sync.log'),
        'StandardErrorPath': str(state / 'auto-sync.log'),
    }


def install(active: Path, state: Path, agents: Path, interval: int, path: str, profile: Path | None, kiro_home: Path | None = None, pi_home: Path | None = None) -> Path:
    config = build_plist(active, state, interval, path, profile, kiro_home, pi_home)
    return cast(Path, launchd_job.install(config, agents, state / 'launchd-installed.plist'))


def uninstall(state: Path, agents: Path) -> None:
    launchd_job.uninstall(LABEL, agents, state / 'launchd-installed.plist')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install', 'uninstall'])
    parser.add_argument('--state', type=Path, default=Path.home() / '.local/share/agent-config')
    parser.add_argument('--agents', type=Path, default=Path.home() / 'Library/LaunchAgents')
    parser.add_argument('--interval', type=int, default=3600)
    parser.add_argument('--profile', type=Path, help='public/private profile to synchronize (required to install)')
    parser.add_argument('--kiro-home', type=Path, help='also synchronize Kiro skills and steering there')
    parser.add_argument('--pi-home', type=Path, help='also synchronize Pi skills and AGENTS.md there')
    args = parser.parse_args()
    try:
        if args.action == 'install':
            active = args.state / 'current-profile'
            target = install(active, args.state, args.agents, args.interval, os.environ.get('PATH', ''), args.profile,
                             args.kiro_home, args.pi_home)
            sys.stdout.write(f'Installed {target}\n')
        else:
            uninstall(args.state, args.agents)
            sys.stdout.write('Automatic synchronization removed\n')
    except (OSError, ValueError, RuntimeError) as error:
        sys.stderr.write(f'Scheduler error: {error}\n')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
