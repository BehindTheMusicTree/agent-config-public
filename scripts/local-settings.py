#!/usr/bin/env python3
"""Apply a released Pi boost profile on this machine until a date, without a pull request or release.

The boost is stored outside the repositories and reinstalled at once; open Pi sessions reload themselves. Routes
and review models are only changed in the released sources. `reset` removes the local settings.
"""
import argparse
from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from collections.abc import Callable
from types import ModuleType
from typing import Any, cast

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent


def load(name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load {filename}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


remote = load('remote_release', 'prepare-remote-release.py')
local_settings = load('local_settings', 'local_settings.py')
pi_routes = load('pi_routes', 'pi_routes.py')
review_models = load('review_models', 'review_models.py')


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--releases', type=Path, default=Path.home() / '.local/share/agent-config/releases')
    parser.add_argument('--kiro-home', type=Path, default=Path.home() / '.kiro')
    parser.add_argument('--pi-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.pi/agent')))
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('show', help='show the effective values')
    boost = commands.add_parser('boost', help='apply a boost mode until a date, or remove the local boost')
    boost.add_argument('mode', choices=(*pi_routes.BOOST_MODES, 'off'))
    boost.add_argument('--provider', choices=tuple(pi_routes.PROVIDER_EFFORTS),
                       help='required when more than one provider defines the mode')
    boost.add_argument('--until', help='ISO 8601 end date with a UTC offset; required with a mode')
    reset = commands.add_parser('reset', help='return to the released values')
    reset.add_argument('target', nargs='?', choices=('boost',))
    args = parser.parse_args(argv)
    if args.command == 'boost' and (args.mode == 'off') == bool(args.until):
        parser.error('a boost mode needs --until, and "off" takes none')
    if args.command == 'boost' and args.mode == 'off' and args.provider:
        parser.error('"boost off" takes no --provider')
    return args


def boost_provider(releases: Path, mode: str, provider: str | None) -> str:
    if provider:
        return provider
    profiles = pi_routes.load_profiles(remote.active_sources(releases).values())
    providers = sorted(name for name, modes in profiles.items() if mode in modes)
    if len(providers) != 1:
        raise ValueError(f'--provider is required: mode {mode!r} is defined by {", ".join(providers) or "no provider"}')
    return cast(str, providers[0])


def change_for(args: argparse.Namespace, releases: Path) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Return the function that turns the current settings into the requested ones."""
    def change(current: dict[str, Any]) -> dict[str, Any]:
        data = dict(current)
        if args.command == 'boost' and args.mode != 'off':
            data['boost'] = {'provider': boost_provider(releases, args.mode, args.provider), 'mode': args.mode,
                             'until': args.until}
        else:
            data.pop('boost', None)
        return data
    return change


def show(releases: Path) -> list[str]:
    """Return the lines describing the effective boost, routes and review models."""
    roots = list(remote.active_sources(releases).values())
    local = local_settings.read(remote.settings_path(releases)) or {}
    now = datetime.now(timezone.utc).timestamp() * 1000
    active = None
    lines = []
    # In precedence order: the first boost still running is the one in effect.
    for source, boost in (('local', pi_routes.load_local_boost(roots, local or None)),
                          ('repository', pi_routes.load_boost(roots))):
        if boost is None:
            continue
        if boost['until'] <= now:
            state = ', expired'
        elif active is None:
            active, state = boost, ''
        else:
            state = ', replaced by the local boost'
        until = datetime.fromtimestamp(boost['until'] / 1000, timezone.utc)
        lines.append(f'boost: {boost["provider"]} {boost["mode"]} until {until.isoformat()}{state} ({source})')
    lines = lines or ['boost: none']

    def cell(c: dict[str, Any]) -> str:
        return f'{c["provider"]}/{c["id"]}:{c["effort"]}'

    for phase, (preferred, fallback) in (pi_routes.load(roots) or {}).items():
        boosted = active and active['routes'].get(phase)
        note = f'; boosted: {cell(boosted[0])}, {cell(boosted[1])}' if boosted else ''
        lines.append(f'route {phase}: {cell(preferred)}, {cell(fallback)}{note}')
    matrix = review_models.load(roots)
    for provider, depths in (matrix['models'] if matrix else {}).items():
        for depth, (model, effort) in depths.items():
            lines.append(f'review {provider} {depth}: {model}/{effort}')
    return lines


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    releases = args.releases.expanduser().resolve()
    homes = {'kiro': args.kiro_home.expanduser().resolve(), 'pi': args.pi_home.expanduser().resolve()}
    try:
        if args.command != 'show':
            remote.apply_local_settings(releases, homes, change_for(args, releases),
                                        replace=args.command == 'reset' and args.target is None)
        print('\n'.join(show(releases)))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
