"""Load, validate and render the review model matrix (settings/review-models.json).

At most one source ships the matrix. It maps each provider and review depth to a
`model/effort` cell and caps the effort with maxEffort, so a reviewer never runs above
the owner's chosen level. Validation runs when instructions are rendered: an invalid
matrix fails the installation instead of degrading at review time. Without the file,
reviewers keep each client's documented default.
"""
import json
import re

MATRIX_PATH = 'settings/review-models.json'
DEPTHS = ('standard', 'deep')
# Shared vocabulary of Pi thinking levels and Codex reasoning efforts, lowest first.
EFFORTS = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
# A cell must run on every client using its row: Pi accepts all levels, Codex only minimal..xhigh.
PROVIDER_EFFORTS = {'anthropic': EFFORTS, 'openai-codex': ('minimal', 'low', 'medium', 'high', 'xhigh')}
PROVIDERS = tuple(PROVIDER_EFFORTS)
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
CLAUDE_FAMILY = re.compile(r'claude-(haiku|sonnet|opus)-([0-9][A-Za-z0-9._-]*)')


def load(roots):
    """Return the validated matrix of the single source providing it, or None when none does."""
    roots = list(roots)
    providers = [root for root in roots if (root / MATRIX_PATH).exists() or (root / MATRIX_PATH).is_symlink()]
    if len(providers) > 1:
        raise ValueError(f'Exactly one source may provide {MATRIX_PATH}, found {len(providers)}')
    if not providers:
        return None
    path = providers[0] / MATRIX_PATH
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'{path}: must be a regular file')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    if not isinstance(data, dict) or set(data) != {'maxEffort', 'models'}:
        raise ValueError(f'{path}: expected exactly the keys maxEffort and models')
    cap = data['maxEffort']
    if cap not in EFFORTS:
        raise ValueError(f'{path}: maxEffort must be one of {", ".join(EFFORTS)}')
    models = data['models']
    if not isinstance(models, dict) or not models:
        raise ValueError(f'{path}: models must be a non-empty object')
    matrix = {}
    for provider, cells in models.items():
        if provider not in PROVIDERS:
            raise ValueError(f'{path}: unknown provider {provider!r}; expected one of {", ".join(PROVIDERS)}')
        if not isinstance(cells, dict) or set(cells) != set(DEPTHS):
            raise ValueError(f'{path}: {provider} must define exactly the depths {", ".join(DEPTHS)}')
        matrix[provider] = {}
        for depth in DEPTHS:
            cell = cells[depth]
            model, _, effort = cell.partition('/') if isinstance(cell, str) else ('', '', '')
            allowed = PROVIDER_EFFORTS[provider]
            if not MODEL.fullmatch(model) or effort not in allowed:
                raise ValueError(f'{path}: {provider}.{depth} must be "<model>/<effort>" with an effort among {", ".join(allowed)}')
            if EFFORTS.index(effort) > EFFORTS.index(cap):
                raise ValueError(f'{path}: {provider}.{depth} effort {effort} exceeds maxEffort {cap}')
            if provider == 'anthropic' and not CLAUDE_FAMILY.fullmatch(model):
                raise ValueError(f'{path}: {provider}.{depth} must be a claude-<haiku|sonnet|opus>-<version> model ID')
            matrix[provider][depth] = (model, effort)
    return {'maxEffort': cap, 'models': matrix}


def claude_alias(model):
    return CLAUDE_FAMILY.fullmatch(model).group(1)


def kiro_model(model):
    """Kiro catalog ID of a Claude model: the version separator is a dot (claude-sonnet-5-5 -> claude-sonnet-5.5)."""
    match = CLAUDE_FAMILY.fullmatch(model)
    return f'claude-{match.group(1)}-' + re.sub(r'(?<=\d)-(?=\d)', '.', match.group(2))


def render(matrix):
    """Return the instruction section describing the matrix, or None without one."""
    if matrix is None:
        return None
    lines = [
        '## Review models',
        '',
        'The fresh reviewer for a standard or deep review uses the cell of the calling session\'s provider '
        'and the PR\'s depth (delta re-reviews use the PR\'s depth). Never raise the effort above '
        f'`{matrix["maxEffort"]}`. A provider without a row keeps the client\'s documented default; say so '
        'in the review report.',
        '',
        '| provider | ' + ' | '.join(DEPTHS) + ' |',
        '| --- | ' + ' | '.join('---' for _ in DEPTHS) + ' |',
    ]
    for provider, cells in matrix['models'].items():
        lines.append(f'| {provider} | ' + ' | '.join(f'{model}/{effort}' for model, effort in cells.values()) + ' |')
    if 'anthropic' in matrix['models']:
        anthropic = matrix['models']['anthropic'].items()
        aliases = ', '.join(f'{depth} `{claude_alias(model)}`' for depth, (model, _) in anthropic)
        kiro_ids = ', '.join(f'{depth} `{kiro_model(model)}`' for depth, (model, _) in anthropic)
        lines += ['', f'Claude Code agent aliases for the anthropic row: {aliases}.',
                  f'Kiro model IDs for the anthropic row: {kiro_ids}.']
    return '\n'.join(lines)
