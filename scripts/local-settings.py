#!/usr/bin/env python3
"""Change the Pi boost mode, phase routes or review models on this machine, without a pull request or release.

The values are stored outside the repositories, applied over the released ones and reinstalled at once; open Pi
sessions reload themselves. `reset` returns to the released values.
"""
import argparse
from datetime import datetime, timezone
import importlib.util
import json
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
    commands.add_parser('show', help='show the effective values and where each comes from')
    boost = commands.add_parser('boost', help='apply a boost mode until a date, or no boost')
    boost.add_argument('mode', choices=(*pi_routes.BOOST_MODES, 'off'))
    boost.add_argument('--provider', choices=tuple(pi_routes.PROVIDER_EFFORTS),
                       help='required when more than one provider defines the mode')
    boost.add_argument('--until', help='ISO 8601 end date with a UTC offset; required with a mode')
    route = commands.add_parser('route', help='set the preferred and fallback cells of a routed phase')
    route.add_argument('phase', choices=pi_routes.PHASES)
    route.add_argument('preferred', help='<provider>/<model-id>:<effort>')
    route.add_argument('fallback', help='<provider>/<model-id>:<effort>')
    review = commands.add_parser('review', help='set one review model cell')
    review.add_argument('provider', choices=review_models.PROVIDERS)
    review.add_argument('depth', choices=review_models.DEPTHS)
    review.add_argument('cell', help='<model>/<effort>')
    reset = commands.add_parser('reset', help='return to the released values')
    reset.add_argument('target', nargs='*', metavar='boost | route [PHASE] | review [PROVIDER [DEPTH]]')
    args = parser.parse_args(argv)
    if args.command == 'boost' and (args.mode == 'off') == bool(args.until):
        parser.error('a boost mode needs --until, and "off" takes none')
    if args.command == 'boost' and args.mode == 'off' and args.provider:
        parser.error('"boost off" takes no --provider')
    if args.command == 'reset' and args.target:
        limit = {'boost': 1, 'route': 2, 'review': 3}.get(args.target[0])
        if limit is None or len(args.target) > limit:
            parser.error('reset takes nothing, "boost", "route [PHASE]" or "review [PROVIDER [DEPTH]]"')
    return args


def boost_provider(releases: Path, mode: str, provider: str | None) -> str:
    if provider:
        return provider
    profiles = pi_routes.load_profiles(remote.active_sources(releases).values())
    providers = sorted(name for name, modes in profiles.items() if mode in modes)
    if len(providers) != 1:
        raise ValueError(f'--provider is required: mode {mode!r} is defined by {", ".join(providers) or "no provider"}')
    return cast(str, providers[0])


def drop(data: dict[str, Any], key: str, names: list[str]) -> None:
    """Remove data[key], or the entry that names lead to, with the objects left empty."""
    if key not in data:
        raise ValueError(f'No local setting to reset for {key}')
    if names:
        if names[0] not in data[key]:
            raise ValueError(f'No local setting to reset for {".".join(names)}')
        if len(names) > 1:
            drop(data[key], names[0], names[1:])
        else:
            del data[key][names[0]]
        if data[key]:
            return
    del data[key]


def change_for(args: argparse.Namespace, releases: Path) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Return the function that turns the current settings into the requested ones."""
    def change(current: dict[str, Any]) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(json.dumps(current))
        if args.command == 'boost':
            data['boost'] = None if args.mode == 'off' else {
                'provider': boost_provider(releases, args.mode, args.provider), 'mode': args.mode, 'until': args.until}
        elif args.command == 'route':
            data.setdefault('routes', {})[args.phase] = [args.preferred, args.fallback]
        elif args.command == 'review':
            data.setdefault('reviewModels', {}).setdefault(args.provider, {})[args.depth] = args.cell
        elif args.target:
            key = {'boost': 'boost', 'route': 'routes', 'review': 'reviewModels'}[args.target[0]]
            drop(data, key, args.target[1:])
        else:
            data = {'version': 1}
        return data
    return change


def show(releases: Path) -> list[str]:
    """Return the lines describing the effective boost, routes and review models."""
    roots = list(remote.active_sources(releases).values())
    local = local_settings.read(remote.settings_path(releases)) or {}

    def origin(is_local: bool) -> str:
        return 'local' if is_local else 'repository'

    boost = pi_routes.load_boost(roots, local)
    now = datetime.now(timezone.utc)

    def describe(provider: str, mode: str, until: datetime, source: str) -> str:
        state = ', expired' if until <= now else ''
        return f'boost: {provider} {mode} until {until.isoformat()}{state} ({source})'

    if boost is not None:
        until = datetime.fromtimestamp(boost['until'] / 1000, timezone.utc)
        lines = [describe(boost['provider'], boost['mode'], until, origin('boost' in local))]
    elif local.get('boost'):
        # Local routes replaced every phase the boost covers, so it has no effect.
        stored = local['boost']
        lines = [describe(stored['provider'], stored['mode'], datetime.fromisoformat(stored['until']),
                          'local, overridden by local routes')]
    elif 'boost' in local:
        lines = ['boost: none (local)']
    elif 'routes' in local and (released := pi_routes.load_boost(roots)) is not None:
        until = datetime.fromtimestamp(released['until'] / 1000, timezone.utc)
        lines = [describe(released['provider'], released['mode'], until, 'repository, overridden by local routes')]
    else:
        lines = ['boost: none (repository)']
    active = boost if boost and boost['until'] > now.timestamp() * 1000 else None

    def cell(c: dict[str, Any]) -> str:
        return f'{c["provider"]}/{c["id"]}:{c["effort"]}'

    for phase, (preferred, fallback) in (pi_routes.load(roots, local) or {}).items():
        boosted = active and active['routes'].get(phase)
        note = f'; boosted: {cell(boosted[0])}, {cell(boosted[1])}' if boosted else ''
        lines.append(f'route {phase}: {cell(preferred)}, {cell(fallback)} ({origin(phase in local.get("routes", {}))}){note}')
    matrix = review_models.load(roots, local)
    for provider, depths in (matrix['models'] if matrix else {}).items():
        for depth, (model, effort) in depths.items():
            lines.append(f'review {provider} {depth}: {model}/{effort} '
                         f'({origin(f"{provider}.{depth}" in matrix.get("local", ()))})')
    return lines


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    releases = args.releases.expanduser().resolve()
    homes = {'kiro': args.kiro_home.expanduser().resolve(), 'pi': args.pi_home.expanduser().resolve()}
    try:
        if args.command != 'show':
            remote.apply_local_settings(releases, homes, change_for(args, releases),
                                        replace=args.command == 'reset' and not args.target)
        print('\n'.join(show(releases)))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
