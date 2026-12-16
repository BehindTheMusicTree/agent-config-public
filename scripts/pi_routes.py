"""Load and validate the Pi quota routes (settings/pi-routes.json).

At most one source ships the file. It maps each routed Pi phase to a preferred and a fallback cell, written
`<provider>/<model-id>:<effort>`. Validation runs when instructions are rendered: an invalid file fails the
installation instead of routing at session time. Without the file, Pi keeps the phase defaults of the Handoff
models table.
"""
import json
import re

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


def parse(path, data):
    if not isinstance(data, dict) or set(data) != {'routes'}:
        raise ValueError(f'{path}: expected a single "routes" object')
    routes = data['routes']
    if not isinstance(routes, dict) or not routes:
        raise ValueError(f'{path}: "routes" must map phases to [preferred, fallback]')
    unknown = sorted(set(routes) - set(PHASES))
    if unknown:
        raise ValueError(f'{path}: unknown phase {unknown[0]!r}; expected one of {", ".join(PHASES)}')
    parsed = {}
    for phase, cells in routes.items():
        if not isinstance(cells, list) or len(cells) != 2:
            raise ValueError(f'{path}: {phase} must list exactly a preferred and a fallback cell')
        preferred, fallback = (parse_cell(cell, path, f'{phase}[{index}]') for index, cell in enumerate(cells))
        if preferred['provider'] == fallback['provider']:
            raise ValueError(f'{path}: {phase} needs a fallback on another provider')
        parsed[phase] = (preferred, fallback)
    return parsed


def load(roots):
    """Return {phase: (preferred, fallback)} from the single source shipping the file, or None when none does."""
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
