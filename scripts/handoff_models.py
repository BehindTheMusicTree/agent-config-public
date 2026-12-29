"""Read the global Handoff models table (instructions/global.md).

The table maps each phase (plan, diag, implement, ...) to a `model/effort` cell per client column. Pi runs a
Claude model under the `claude` column and a Codex model under the `codex` column. At most one source ships the
table; without it, nothing depends on it at installation time.
"""
import importlib.util
import re
from collections.abc import Iterable
from typing import Any
from pathlib import Path

_CAP_SPEC = importlib.util.spec_from_file_location('effort_cap', Path(__file__).resolve().parent / 'effort_cap.py')
if _CAP_SPEC is None or _CAP_SPEC.loader is None:
    raise ImportError('Cannot load effort_cap.py')
effort_cap = importlib.util.module_from_spec(_CAP_SPEC)
_CAP_SPEC.loader.exec_module(effort_cap)

GLOBAL_PATH = 'instructions/global.md'
HEADING = '## Handoff models'
COLUMNS = ('claude', 'codex')
CLAUDE_TIERS = ('opus', 'sonnet', 'haiku')
# A Claude cell names a tier or a full ID; a Codex cell names a model ID.
MODELS = {
    'claude': re.compile(r'(opus|sonnet|haiku)|claude-(haiku|sonnet|opus)-[0-9][A-Za-z0-9._-]*'),
    'codex': re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*'),
}
EFFORTS = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
# Phases that run a settled plan, and phases that reason about one: a model used only by the former is an
# execution model, which a mid-run handoff offer should not interrupt.
EXECUTION_PHASES = ('implement', 'pr-bump-release')
REASONING_PHASES = ('plan', 'plan-complex', 'diag')


def read_table(root: Path) -> dict[str, dict[str, str]] | None:
    """Return {phase: {column: cell}} from the root's table, or None when the root has no such table."""
    path = root / GLOBAL_PATH
    if not path.is_file():
        return None
    lines = path.read_text(encoding='utf-8').splitlines()
    start = next((index for index, line in enumerate(lines) if line.strip() == HEADING), None)
    if start is None:
        return None
    rows: list[list[str]] = []
    for line in lines[start + 1:]:
        if line.startswith('## ') or (rows and not line.lstrip().startswith('|')):
            break
        if line.lstrip().startswith('|'):
            rows.append([cell.strip() for cell in line.strip().strip('|').split('|')])
    header = rows[0] if rows else []
    if not {'phase', *COLUMNS} <= set(header):
        raise ValueError(f'{path}: {HEADING} needs a table with phase, claude and codex columns')
    if len(rows) < 2 or not all(re.fullmatch(r':?-+:?', cell) for cell in rows[1]):
        raise ValueError(f'{path}: {HEADING} table needs a separator row')
    table = {}
    for row in rows[2:]:
        if len(row) != len(header):
            raise ValueError(f'{path}: {HEADING} row {row[0]!r} has {len(row)} cells, expected {len(header)}')
        phase = row[header.index('phase')]
        if 'kiro' in header:
            # Kiro cells are never run by Pi, so only the released effort cap applies to them.
            model, effort = split_cell(row[header.index('kiro')])
            if effort is not None and effort not in EFFORTS:
                raise ValueError(f'{path}: {HEADING} {phase} kiro: unknown effort {effort!r}')
            effort_cap.check(model, effort, f'{path}: {HEADING} {phase} kiro')
        table[phase] = {column: row[header.index(column)] for column in COLUMNS}
    return table


def load(roots: Iterable[Path]) -> dict[str, dict[str, str]] | None:
    """Return the table of the single source providing it, or None when none does."""
    tables = [table for table in (read_table(root) for root in roots) if table is not None]
    if len(tables) > 1:
        raise ValueError(f'Exactly one source may define {HEADING} in {GLOBAL_PATH}, found {len(tables)}')
    return tables[0] if tables else None


def split_cell(cell: str) -> tuple[str, str | None]:
    """Return (model, effort or None) for a `model/effort` cell; model is '' for an empty cell."""
    model, _, effort = cell.partition('/')
    return model.strip(), (effort.strip() or None)


def phase_models(table: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Return {column: {phase: {"model", "effort"}}} for the Pi-runnable cells (not empty, not `auto`)."""
    result: dict[str, dict[str, dict[str, str | None]]] = {column: {} for column in COLUMNS}
    for phase, cells in table.items():
        for column in COLUMNS:
            model, effort = split_cell(cells[column])
            if model in ('', 'auto'):
                continue
            if not MODELS[column].fullmatch(model):
                raise ValueError(f'{HEADING} {phase} {column} cell {cells[column]!r} is not a {column} model')
            if effort is not None and effort not in EFFORTS:
                raise ValueError(f'{HEADING} {phase} {column} cell {cells[column]!r}: unknown effort {effort!r}')
            effort_cap.check(model, effort, f'{HEADING} {phase} {column}')
            result[column][phase] = {'model': model, 'effort': effort}
    return result


def execution_models(table: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Return {column: [model]}: models of execution phases that no reasoning phase of the same column uses."""
    models = phase_models(table)
    result = {}
    for column, phases in models.items():
        reasoning = {cell['model'] for phase, cell in phases.items() if phase in REASONING_PHASES}
        result[column] = sorted({cell['model'] for phase, cell in phases.items()
                                 if phase in EXECUTION_PHASES and cell['model'] not in reasoning})
    return result
