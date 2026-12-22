"""Load and validate the Pi quota routes (settings/pi-routes.json).

At most one source ships the file. It maps each routed Pi phase to a preferred and a fallback cell, written
`<provider>/<model-id>:<effort>`. Validation runs when instructions are rendered: an invalid file fails the
installation instead of routing at session time. Without the file, Pi keeps the phase defaults of the Handoff
models table.

`boostRoutes` optionally maps a provider to routes that prefer it while its limits are boosted, and `activeBoost`
(`{"provider", "until"}`) applies one of these profiles until a date; the extension ends it on its own.
"""
import json
import re
from datetime import datetime

ROUTES_PATH = 'settings/pi-routes.json'
PHASES = ('plan', 'plan-complex', 'diag', 'review-deep', 'implement', 'pr-bump-release')
PROVIDER_EFFORTS = {
    'anthropic': ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'),
    'openai-codex': ('minimal', 'low', 'medium', 'high', 'xhigh'),
}
CELL = re.compile(r'(?P<provider>[a-z-]+)/(?P<id>[A-Za-z0-9][A-Za-z0-9._-]*):(?P<effort>[a-z]+)')


def parse_cell(text, path, label):
    match = CELL.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise ValueError(f'{path}: {label} must be "<provider>/<model-id>:<effort>", got {text!r}')
    provider, effort = match['provider'], match['effort']
    if provider not in PROVIDER_EFFORTS:
        raise ValueError(f'{path}: {label} has unknown provider {provider!r}; expected one of {", ".join(PROVIDER_EFFORTS)}')
    if effort not in PROVIDER_EFFORTS[provider]:
        raise ValueError(f'{path}: {label} effort {effort!r} is not available on {provider}')
    return {'provider': provider, 'id': match['id'], 'effort': effort}


def parse_routes(path, routes, label):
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


def parse_profiles(path, profiles, routes):
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError(f'{path}: "boostRoutes" must map providers to routes')
    parsed = {}
    for provider, profile in profiles.items():
        label = f'boostRoutes.{provider}'
        if provider not in PROVIDER_EFFORTS:
            raise ValueError(f'{path}: "boostRoutes" has unknown provider {provider!r}; expected one of {", ".join(PROVIDER_EFFORTS)}')
        parsed[provider] = parse_routes(path, profile, label)
        for phase, (preferred, _) in parsed[provider].items():
            if phase not in routes:
                raise ValueError(f'{path}: {label}.{phase} boosts a phase that is not routed')
            if preferred['provider'] != provider:
                raise ValueError(f'{path}: {label}.{phase} must prefer a {provider} cell')
    return parsed


def parse_active_boost(path, active, profiles):
    if not isinstance(active, dict) or set(active) != {'provider', 'until'}:
        raise ValueError(f'{path}: "activeBoost" must have exactly "provider" and "until"')
    provider, until = active['provider'], active['until']
    if not isinstance(provider, str) or provider not in profiles:
        raise ValueError(f'{path}: "activeBoost" has no boostRoutes profile for provider {provider!r}')
    try:
        end = datetime.fromisoformat(until)
    except (TypeError, ValueError):
        end = None
    if end is None or end.tzinfo is None:
        raise ValueError(f'{path}: "activeBoost.until" must be an ISO 8601 date with a UTC offset, got {until!r}')
    return {'provider': provider, 'until': int(end.timestamp() * 1000), 'routes': profiles[provider]}


def parse(path, data):
    """Return (routes, active boost or None)."""
    if not isinstance(data, dict) or 'routes' not in data or set(data) - {'routes', 'boostRoutes', 'activeBoost'}:
        raise ValueError(f'{path}: expected a "routes" object, optionally with "boostRoutes" and "activeBoost"')
    routes = parse_routes(path, data['routes'], 'routes')
    profiles = parse_profiles(path, data['boostRoutes'], routes) if 'boostRoutes' in data else {}
    boost = parse_active_boost(path, data['activeBoost'], profiles) if 'activeBoost' in data else None
    return routes, boost


def _read(roots):
    found = [root / ROUTES_PATH for root in roots if (root / ROUTES_PATH).is_file()]
    if len(found) > 1:
        raise ValueError(f'Exactly one source may provide {ROUTES_PATH}, found {len(found)}')
    if not found:
        return None
    path = found[0]
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    return parse(path, data)


def load(roots):
    """Return {phase: (preferred, fallback)} from the single source shipping the file, or None when none does."""
    parsed = _read(roots)
    return parsed[0] if parsed else None


def load_boost(roots):
    """Return {provider, until (epoch ms), routes} for the file's activeBoost, expired or not, or None."""
    parsed = _read(roots)
    return parsed[1] if parsed else None
