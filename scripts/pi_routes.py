"""Load and validate the Pi quota routes (settings/pi-routes.json).

At most one source ships the file. It maps each routed Pi phase to a preferred and a fallback cell, written
`<provider>/<model-id>:<effort>`. Validation runs when instructions are rendered: an invalid file fails the
installation instead of routing at session time. Without the file, Pi keeps the phase defaults of the Handoff
models table.

`boostRoutes` optionally maps a provider and a mode (`max` or `medium`) to routes that prefer the provider while its
limits are boosted, and `activeBoost` (`{"provider", "mode", "until"}`) applies one of these profiles until a date;
the extension ends it on its own.
"""
import importlib.util
import json
import re
from datetime import datetime
from collections.abc import Iterable
from typing import Any
from pathlib import Path

_SETTINGS_SPEC = importlib.util.spec_from_file_location('local_settings', Path(__file__).resolve().parent / 'local_settings.py')
if _SETTINGS_SPEC is None or _SETTINGS_SPEC.loader is None:
    raise ImportError('Cannot load local_settings.py')
local_settings = importlib.util.module_from_spec(_SETTINGS_SPEC)
_SETTINGS_SPEC.loader.exec_module(local_settings)

_CAP_SPEC = importlib.util.spec_from_file_location('effort_cap', Path(__file__).resolve().parent / 'effort_cap.py')
if _CAP_SPEC is None or _CAP_SPEC.loader is None:
    raise ImportError('Cannot load effort_cap.py')
effort_cap = importlib.util.module_from_spec(_CAP_SPEC)
_CAP_SPEC.loader.exec_module(effort_cap)

ROUTES_PATH = 'settings/pi-routes.json'
BOOST_MODES = ('max', 'medium')
LOCAL_LABEL = 'local settings'
PHASES = ('plan', 'plan-complex', 'diag', 'review-deep', 'implement', 'pr-bump-release')
PROVIDER_EFFORTS = {
    'anthropic': ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'),
    'openai-codex': ('minimal', 'low', 'medium', 'high', 'xhigh'),
}
CELL = re.compile(r'(?P<provider>[a-z-]+)/(?P<id>[A-Za-z0-9][A-Za-z0-9._-]*):(?P<effort>[a-z]+)')


def parse_cell(text: str, path: Path | str, label: str) -> dict[str, Any]:
    match = CELL.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise ValueError(f'{path}: {label} must be "<provider>/<model-id>:<effort>", got {text!r}')
    provider, effort = match['provider'], match['effort']
    if provider not in PROVIDER_EFFORTS:
        raise ValueError(f'{path}: {label} has unknown provider {provider!r}; expected one of {", ".join(PROVIDER_EFFORTS)}')
    if effort not in PROVIDER_EFFORTS[provider]:
        raise ValueError(f'{path}: {label} effort {effort!r} is not available on {provider}')
    return {'provider': provider, 'id': match['id'], 'effort': effort}


def parse_routes(path: Path | str, routes: Any, label: str) -> dict[str, Any]:
    if not isinstance(routes, dict) or not routes:
        raise ValueError(f'{path}: "{label}" must map phases to [preferred, fallback]')
    prefix = '' if label == 'routes' else f'{label}.'
    unknown = sorted(set(routes) - set(PHASES))
    if unknown:
        raise ValueError(f'{path}: unknown phase {prefix + unknown[0]!r}; expected one of {", ".join(PHASES)}')
    parsed = {}
    for phase, cells in routes.items():
        name = prefix + phase
        if not isinstance(cells, list) or len(cells) != 2:
            raise ValueError(f'{path}: {name} must list exactly a preferred and a fallback cell')
        preferred, fallback = (parse_cell(cell, path, f'{name}[{index}]') for index, cell in enumerate(cells))
        if preferred['provider'] == fallback['provider']:
            raise ValueError(f'{path}: {name} needs a fallback on another provider')
        parsed[phase] = (preferred, fallback)
    return parsed


def parse_profiles(path: Path, profiles: Any, routes: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError(f'{path}: "boostRoutes" must map providers to routes')
    parsed: dict[str, dict[str, Any]] = {}
    for provider, modes in profiles.items():
        if provider not in PROVIDER_EFFORTS:
            raise ValueError(f'{path}: "boostRoutes" has unknown provider {provider!r}; expected one of {", ".join(PROVIDER_EFFORTS)}')
        if not isinstance(modes, dict) or not modes:
            raise ValueError(f'{path}: "boostRoutes.{provider}" must map modes to routes')
        parsed[provider] = {}
        for mode, profile in modes.items():
            if mode not in BOOST_MODES:
                raise ValueError(f'{path}: "boostRoutes.{provider}" has unknown mode {mode!r}; expected one of {", ".join(BOOST_MODES)}')
            label = f'boostRoutes.{provider}.{mode}'
            parsed[provider][mode] = parse_routes(path, profile, label)
            for phase, (preferred, _) in parsed[provider][mode].items():
                if phase not in routes:
                    raise ValueError(f'{path}: {label}.{phase} boosts a phase that is not routed')
                if preferred['provider'] != provider:
                    raise ValueError(f'{path}: {label}.{phase} must prefer a {provider} cell')
    return parsed


def parse_active_boost(path: Path | str, active: Any, profiles: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(active, dict) or set(active) != {'provider', 'mode', 'until'}:
        raise ValueError(f'{path}: "activeBoost" must have exactly "provider", "mode" and "until"')
    provider, mode, until = active['provider'], active['mode'], active['until']
    if not isinstance(provider, str) or not isinstance(mode, str) or mode not in profiles.get(provider, {}):
        raise ValueError(f'{path}: "activeBoost" has no boostRoutes profile for provider {provider!r} in mode {mode!r}')
    try:
        end = datetime.fromisoformat(until)
    except (TypeError, ValueError):
        end = None
    if end is None or end.tzinfo is None:
        raise ValueError(f'{path}: "activeBoost.until" must be an ISO 8601 date with a UTC offset, got {until!r}')
    return {'provider': provider, 'mode': mode, 'until': int(end.timestamp() * 1000),
            'routes': profiles[provider][mode]}


def parse(path: Path, data: Any) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Return (routes, active boost or None)."""
    if not isinstance(data, dict) or 'routes' not in data or set(data) - {'routes', 'boostRoutes', 'activeBoost'}:
        raise ValueError(f'{path}: expected a "routes" object, optionally with "boostRoutes" and "activeBoost"')
    routes = parse_routes(path, data['routes'], 'routes')
    profiles = parse_profiles(path, data['boostRoutes'], routes) if 'boostRoutes' in data else {}
    boost = parse_active_boost(path, data['activeBoost'], profiles) if 'activeBoost' in data else None
    released = [('routes', routes)] + [(f'boostRoutes.{provider}.{mode}', profile)
                                       for provider, modes in profiles.items() for mode, profile in modes.items()]
    for label, phases in released:
        for phase, cells in phases.items():
            for cell in cells:
                effort_cap.check(cell['id'], cell['effort'], f'{path}: {label}.{phase}')
    return routes, boost


def parse_local(path: Path, data: Any, local: Any) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    """Return (released routes, released boost, local boost) of a valid released file and the machine's settings.

    Both boosts are kept: the released one applies again once the local one expires.
    """
    routes, boost = parse(path, data)
    if local is None:
        return routes, boost, None
    local_settings.validate(local, LOCAL_LABEL)
    if 'boost' not in local:
        return routes, boost, None
    try:
        profiles = parse_profiles(path, data['boostRoutes'], routes) if 'boostRoutes' in data else {}
        return routes, boost, parse_active_boost(LOCAL_LABEL, local['boost'], profiles)
    except ValueError as error:
        raise ValueError(f'{error}; change or reset it with scripts/local-settings.py') from error


def _read(roots: Iterable[Path], local: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None] | None:
    found = [root / ROUTES_PATH for root in roots if (root / ROUTES_PATH).is_file()]
    if len(found) > 1:
        raise ValueError(f'Exactly one source may provide {ROUTES_PATH}, found {len(found)}')
    if not found:
        if local is not None and 'boost' in local_settings.validate(local, LOCAL_LABEL):
            raise ValueError(f'{LOCAL_LABEL}: no source provides {ROUTES_PATH}; reset them with scripts/local-settings.py')
        return None
    path = found[0]
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    return parse_local(path, data, local)


def load_profiles(roots: Iterable[Path]) -> dict[str, list[str]]:
    """Return {provider: [mode]} of the boost profiles of the single source shipping the file."""
    found = [root / ROUTES_PATH for root in roots if (root / ROUTES_PATH).is_file()]
    if _read(roots) is None:
        return {}
    data = json.loads(found[0].read_text(encoding='utf-8'))
    return {provider: sorted(modes) for provider, modes in data.get('boostRoutes', {}).items()}


def load(roots: Iterable[Path], local: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return {phase: (preferred, fallback)} from the single source shipping the file, or None when none does."""
    parsed = _read(roots, local)
    return parsed[0] if parsed else None


def load_boost(roots: Iterable[Path]) -> dict[str, Any] | None:
    """Return {provider, mode, until (epoch ms), routes} for the released active boost, expired or not, or None."""
    parsed = _read(roots)
    return parsed[1] if parsed else None


def load_local_boost(roots: Iterable[Path], local: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the machine's local boost in load_boost's shape, expired or not, or None."""
    parsed = _read(roots, local)
    return parsed[2] if parsed else None
