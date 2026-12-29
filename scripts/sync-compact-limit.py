#!/usr/bin/env python3
"""Translate one canonical compaction policy into Pi and Kiro settings.

settings/compaction-policy.json (shipped by one source) declares the target in tokens. Pi compacts
when contextTokens > contextWindow - reserveTokens, so each managed model gets
reserveTokens = reference window - target. Every Pi model named by the Handoff models table or by the
review matrix must have a piContextWindows entry, otherwise it would compact at Pi's default reserve.
Kiro only has a percentage, and its PreCompact hook (sync-kiro-hooks.py) hands off instead of compacting, so with
the optional kiroContextWindow the threshold is 100 * handoffKiroContextTokens (references/handoff-offer.json) /
window (two decimals, as Kiro accepts). Without the policy file nothing is touched.
"""
import argparse
from decimal import Decimal, ROUND_HALF_EVEN
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from collections.abc import Iterable
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
POLICY_PATH = 'settings/compaction-policy.json'
POLICY_KEYS = {'targetTokens', 'piContextWindows', 'alignPiWindows'}
OPTIONAL_POLICY_KEYS = {'kiroContextWindow'}
KIRO_THRESHOLD_KEY = 'compaction.autoCompactionThreshold'
KIRO_DISABLE_KEY = 'chat.disableAutoCompaction'
DISABLE_KEYS = ('DISABLE_COMPACT', 'DISABLE_AUTO_COMPACT')
GLOBAL_PATH = 'instructions/global.md'
HANDOFF_HEADING = '## Handoff models'
CLAUDE_TIERS = ('opus', 'sonnet', 'haiku')
CODEX_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
# Set before the local imports below: the snapshot must not gain bytecode caches.
sys.dont_write_bytecode = True
_ROUTES_SPEC = importlib.util.spec_from_file_location('pi_routes', Path(__file__).resolve().parent / 'pi_routes.py')
if _ROUTES_SPEC is None or _ROUTES_SPEC.loader is None:
    raise ImportError('Cannot load pi_routes.py')
pi_routes = importlib.util.module_from_spec(_ROUTES_SPEC)
_ROUTES_SPEC.loader.exec_module(pi_routes)
_REVIEW_SPEC = importlib.util.spec_from_file_location('review_models', Path(__file__).resolve().parent / 'review_models.py')
if _REVIEW_SPEC is None or _REVIEW_SPEC.loader is None:
    raise ImportError('Cannot load review_models.py')
review_models = importlib.util.module_from_spec(_REVIEW_SPEC)
_REVIEW_SPEC.loader.exec_module(review_models)
_CONTEXT_SPEC = importlib.util.spec_from_file_location('context_size', Path(__file__).resolve().parent / 'context-size.py')
if _CONTEXT_SPEC is None or _CONTEXT_SPEC.loader is None:
    raise ImportError('Cannot load context-size.py')
context_size = importlib.util.module_from_spec(_CONTEXT_SPEC)
_CONTEXT_SPEC.loader.exec_module(context_size)
OFFER_PATH = 'references/handoff-offer.json'
_HANDOFF_SPEC = importlib.util.spec_from_file_location('handoff_models', Path(__file__).resolve().parent / 'handoff_models.py')
if _HANDOFF_SPEC is None or _HANDOFF_SPEC.loader is None:
    raise ImportError('Cannot load handoff_models.py')
handoff_models = importlib.util.module_from_spec(_HANDOFF_SPEC)
_HANDOFF_SPEC.loader.exec_module(handoff_models)
_PACKAGES_SPEC = importlib.util.spec_from_file_location('pi_packages', Path(__file__).resolve().parent / 'pi_packages.py')
if _PACKAGES_SPEC is None or _PACKAGES_SPEC.loader is None:
    raise ImportError('Cannot load pi_packages.py')
pi_packages = importlib.util.module_from_spec(_PACKAGES_SPEC)
_PACKAGES_SPEC.loader.exec_module(pi_packages)




def is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def add_requirement(requirements: dict[str, dict[str, Any]], label: str, pattern: re.Pattern[str], kind: str, origin: str) -> None:
    entry = requirements.setdefault(label, {'pattern': pattern, 'origins': {}})
    entry['origins'].setdefault(kind, set()).add(origin)


def handoff_requirements(root: Path, requirements: dict[str, dict[str, Any]]) -> None:
    """Add the Pi models that the root's Handoff models table names in its claude and codex columns."""
    table = handoff_models.read_table(root)
    path = root / GLOBAL_PATH
    for phase, cells in (table or {}).items():
        for column in ('claude', 'codex'):
            cell = cells[column]
            model = cell.split('/', 1)[0].strip()
            if model in ('', 'auto'):
                continue
            if column == 'claude' and model in CLAUDE_TIERS:
                label = f'anthropic/claude-{model}-*'
                pattern = re.compile(rf'anthropic/claude-{model}-[0-9][A-Za-z0-9._-]*')
            elif column == 'claude' and review_models.CLAUDE_FAMILY.fullmatch(model):
                label = f'anthropic/{model}'
                pattern = re.compile(re.escape(label))
            elif column == 'codex' and CODEX_MODEL.fullmatch(model):
                label = f'openai-codex/{model}'
                pattern = re.compile(re.escape(label))
            else:
                raise ValueError(f'{path}: {HANDOFF_HEADING} {phase} {column} cell {cell!r} is not a Claude tier, a Claude model ID or a Codex model ID')
            add_requirement(requirements, label, pattern, 'Handoff models', phase)


def uncovered_pi_models(roots: Iterable[Path], windows: dict[str, Any], local: dict[str, Any] | None = None) -> list[str]:
    """Describe each Pi model used by the sources whose piContextWindows key is missing."""
    requirements: dict[str, dict[str, Any]] = {}
    for root in roots:
        handoff_requirements(root, requirements)
    for phase, cells in (local or {}).get('routes', {}).items():
        for cell in cells:
            pi_routes.parse_cell(cell, 'local settings', phase)
            label = cell.rsplit(':', 1)[0]
            add_requirement(requirements, label, re.compile(re.escape(label)), 'local settings', phase)
    matrix = review_models.load(roots, local)
    for provider, depths in (matrix['models'] if matrix else {}).items():
        for depth, (model, _) in depths.items():
            label = f'{provider}/{model}'
            origin = f'{provider}.{depth}'
            kind = 'local settings' if origin in matrix.get('local', ()) else 'review-models'
            add_requirement(requirements, label, re.compile(re.escape(label)), kind, origin)
    missing = []
    for label, entry in sorted(requirements.items()):
        if any(entry['pattern'].fullmatch(model) for model in windows):
            continue
        origins = '; '.join(f'{kind} {", ".join(sorted(items))}' for kind, items in sorted(entry['origins'].items()))
        missing.append(f'{label} ({origins})')
    return missing


def load_policy(roots: Iterable[Path], local: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return the validated compaction policy of the single source providing it, or None when none does."""
    roots = list(roots)
    providers = [root for root in roots if (root / POLICY_PATH).exists() or (root / POLICY_PATH).is_symlink()]
    if len(providers) > 1:
        raise ValueError(f'Exactly one source may provide {POLICY_PATH}, found {len(providers)}')
    if not providers:
        return None
    path = providers[0] / POLICY_PATH
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'{path}: must be a regular file')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    if not isinstance(data, dict) or not POLICY_KEYS <= set(data) <= POLICY_KEYS | OPTIONAL_POLICY_KEYS:
        raise ValueError(f'{path}: expected the keys {sorted(POLICY_KEYS)} and optionally {sorted(OPTIONAL_POLICY_KEYS)}')
    target = data['targetTokens']
    if not is_positive_int(target):
        raise ValueError(f'{path}: targetTokens must be a positive integer')
    windows = data['piContextWindows']
    if not isinstance(windows, dict) or not windows:
        raise ValueError(f'{path}: piContextWindows must be a non-empty object')
    for model, window in windows.items():
        provider, _, name = model.partition('/')
        if not provider or not name:
            raise ValueError(f'{path}: piContextWindows key {model!r} must be "provider/modelId"')
        if not is_positive_int(window) or window <= target:
            raise ValueError(f'{path}: piContextWindows[{model!r}] must be an integer larger than targetTokens')
    align = data['alignPiWindows']
    if (not isinstance(align, list) or not all(isinstance(model, str) for model in align)
            or len(set(align)) != len(align)):
        raise ValueError(f'{path}: alignPiWindows must be a list of distinct model IDs')
    unknown = [model for model in align if model not in windows]
    if unknown:
        raise ValueError(f'{path}: alignPiWindows entries missing from piContextWindows: {unknown}')
    missing = uncovered_pi_models(roots, windows, local)
    if missing:
        hint = ('; change or reset the local settings with scripts/local-settings.py'
                if any('local settings' in item for item in missing) else '')
        raise ValueError(f'{path}: piContextWindows misses models used in Pi: {", ".join(missing)}{hint}')
    kiro_window = data.get('kiroContextWindow')
    kiro_tokens = kiro_threshold = None
    if 'kiroContextWindow' in data:
        if not is_positive_int(kiro_window) or kiro_window <= target:
            raise ValueError(f'{path}: kiroContextWindow must be an integer larger than targetTokens')
        offer_roots = [root for root in roots if (root / OFFER_PATH).is_file()]
        if len(offer_roots) != 1:
            raise ValueError(f'Exactly one source must provide {OFFER_PATH}, found {len(offer_roots)}')
        kiro_tokens = context_size.load_kiro_settings(offer_roots[0])
        kiro_threshold = (Decimal(100) * kiro_tokens / kiro_window).quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN)
        if not 0 < kiro_threshold < 100:
            raise ValueError(f'{path}: kiroContextWindow gives a threshold outside (0, 100): {kiro_threshold}')
    return {'target': target, 'pi_windows': dict(windows), 'align': list(align),
            'kiro_window': kiro_window, 'kiro_tokens': kiro_tokens, 'kiro_threshold': kiro_threshold}


def refuse_unsafe(path: Path, home: Path) -> None:
    if path.is_symlink() or not path.resolve().is_relative_to(home.resolve()):
        raise ValueError(f'Refusing to edit symlinked or external file: {path}')


def dump(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'


def read_json_object(path: Path, home: Path) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Return (snapshot, parsed object) of an optional JSON file, refusing links and non-objects."""
    refuse_unsafe(path, home)
    if not path.exists():
        return None, {}
    snapshot: dict[str, Any] = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777}
    try:
        data = json.loads(snapshot['text'])
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    if not isinstance(data, dict):
        raise ValueError(f'{path}: expected a JSON object')
    return snapshot, data


def child_object(parent: dict[str, Any], key: str, path: Path, label: str) -> dict[str, Any]:
    value = parent.setdefault(key, {})
    if not isinstance(value, dict):
        raise ValueError(f'{path}: {label} must be an object')
    return value


def json_change(path: Path, before: dict[str, Any] | None, data: dict[str, Any]) -> list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]:
    if before is not None and json.loads(before['text']) == data:
        return []
    return [(path, before, {'text': dump(data), 'mode': before['mode'] if before else 0o600})]


def prepare_pi(policy: dict[str, Any] | None, pi_home: Path, required: Iterable[str] = (),
               levels: dict[str, str] | None = None, enabled: list[str] | None = None) -> list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]:
    """Return the Pi changes of the compaction policy (None when absent), the required packages, the thinking levels and the enabled models, one settings write."""
    changes: list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]] = []
    path = pi_home / 'settings.json'
    if policy is None and not required and not levels and not enabled:
        return changes
    before, data = read_json_object(path, pi_home)
    if policy is not None:
        compaction = child_object(data, 'compaction', path, 'compaction')
        compaction['enabled'] = True
        overrides = child_object(compaction, 'modelOverrides', path, 'compaction.modelOverrides')
        for model, window in policy['pi_windows'].items():
            entry = child_object(overrides, model, path, f'compaction.modelOverrides[{model!r}]')
            entry['reserveTokens'] = window - policy['target']
    pi_packages.merge_required(data, required, path)
    pi_packages.merge_thinking_levels(data, levels or {}, path)
    if enabled:
        data['enabledModels'] = list(enabled)
    changes.extend(json_change(path, before, data))
    if policy is not None and policy['align']:
        path = pi_home / 'models.json'
        before, data = read_json_object(path, pi_home)
        providers = child_object(data, 'providers', path, 'providers')
        for model in policy['align']:
            provider, _, name = model.partition('/')
            entry = child_object(child_object(child_object(providers, provider, path, f'providers.{provider}'),
                                              'modelOverrides', path, f'providers.{provider}.modelOverrides'),
                                 name, path, f'providers.{provider}.modelOverrides[{name!r}]')
            entry['contextWindow'] = policy['pi_windows'][model]
        changes.extend(json_change(path, before, data))
    return changes


def kiro_threshold_value(threshold: Decimal) -> int | float:
    """Return the threshold as a JSON number: an integer when whole, else a float with at most two decimals."""
    return int(threshold) if threshold == threshold.to_integral_value() else float(threshold)


def prepare_kiro(policy: dict[str, Any], kiro_home: Path) -> list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]:
    """Manage Kiro's global threshold and keep automatic compaction on; no-op without kiroContextWindow."""
    if policy['kiro_threshold'] is None:
        return []
    path = kiro_home / 'settings/cli.json'
    before, data = read_json_object(path, kiro_home)
    data[KIRO_THRESHOLD_KEY] = kiro_threshold_value(policy['kiro_threshold'])
    data[KIRO_DISABLE_KEY] = False
    return json_change(path, before, data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pi-home', type=Path, help='also manage Pi compaction and declared windows there')
    parser.add_argument('--kiro-home', type=Path, help='also manage the Kiro compaction threshold there')
    parser.add_argument('--source', type=Path, action='append', help='source root providing the policy (repeatable); defaults to this repository')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='write the managed compaction settings')
    mode.add_argument('--check', action='store_true', help='exit nonzero if a managed setting differs')
    args = parser.parse_args()
    roots = [path.expanduser().resolve() for path in args.source] if args.source else [ROOT]
    policy = load_policy(roots)
    if policy is None:
        print(f'No {POLICY_PATH} in the given sources; compaction settings are left unchanged')
        return 0
    changes = []
    if args.pi_home:
        changes += prepare_pi(policy, args.pi_home.expanduser().resolve())
    if args.kiro_home:
        changes += prepare_kiro(policy, args.kiro_home.expanduser().resolve())
    summary = (f'target {policy["target"]}, Pi reserves = window - target'
               + (f', Kiro {KIRO_THRESHOLD_KEY} {kiro_threshold_value(policy["kiro_threshold"])} '
                  f'(% of {policy["kiro_window"]}, handoff at {policy["kiro_tokens"]})'
                  if policy['kiro_threshold'] is not None else ''))
    if not changes:
        print(f'Up to date: {summary}')
        return 0
    if args.apply:
        spec = importlib.util.spec_from_file_location('global_instructions', ROOT / 'scripts/install-instructions.py')
        if spec is None or spec.loader is None:
            raise ImportError('Cannot load install-instructions.py')
        instructions = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(instructions)
        instructions.apply(changes)
        print(f'Updated {", ".join(str(path) for path, _, _ in changes)}: {summary}. Restart the agents to apply.')
        return 0
    print(f'Out of date: {", ".join(str(path) for path, _, _ in changes)} ({summary})')
    return 1 if args.check else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
