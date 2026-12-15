#!/usr/bin/env python3
"""Translate one canonical compaction policy into Codex, Claude Code, Pi and Kiro settings.

settings/compaction-policy.json (shipped by one source) declares the target in tokens. Codex
compacts when the context reaches model_auto_compact_token_limit, so it gets the target. Claude
Code compacts at CLAUDE_CODE_AUTO_COMPACT_WINDOW minus an internal reserve that is undocumented,
so the window is target + claudeCompactReserveTokens (settings/compact.json); re-measure that
reserve with Claude's /context ("Autocompact buffer") after a Claude Code upgrade. Pi compacts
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

ROOT = Path(__file__).resolve().parent.parent
CLAUDE_KEY = 'CLAUDE_CODE_AUTO_COMPACT_WINDOW'
CODEX_KEY = 'model_auto_compact_token_limit'
CODEX_WINDOW_KEY = 'model_context_window'
POLICY_PATH = 'settings/compaction-policy.json'
POLICY_KEYS = {'targetTokens', 'piContextWindows', 'codexWindowMode', 'alignPiWindows'}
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
_REVIEW_SPEC = importlib.util.spec_from_file_location('review_models', Path(__file__).resolve().parent / 'review_models.py')
review_models = importlib.util.module_from_spec(_REVIEW_SPEC)
_REVIEW_SPEC.loader.exec_module(review_models)
_CONTEXT_SPEC = importlib.util.spec_from_file_location('context_size', Path(__file__).resolve().parent / 'context-size.py')
context_size = importlib.util.module_from_spec(_CONTEXT_SPEC)
_CONTEXT_SPEC.loader.exec_module(context_size)
OFFER_PATH = 'references/handoff-offer.json'
_HANDOFF_SPEC = importlib.util.spec_from_file_location('handoff_models', Path(__file__).resolve().parent / 'handoff_models.py')
handoff_models = importlib.util.module_from_spec(_HANDOFF_SPEC)
_HANDOFF_SPEC.loader.exec_module(handoff_models)
_PACKAGES_SPEC = importlib.util.spec_from_file_location('pi_packages', Path(__file__).resolve().parent / 'pi_packages.py')
pi_packages = importlib.util.module_from_spec(_PACKAGES_SPEC)
_PACKAGES_SPEC.loader.exec_module(pi_packages)


def key_line(key):
    return re.compile(rf'^[ \t]*"?{key}"?[ \t]*=[ \t]*([^#\n]*?)[ \t]*(#.*)?$', re.MULTILINE)


CODEX_LINE = key_line(CODEX_KEY)


def load_reserve(root=ROOT):
    path = root / 'settings/compact.json'
    if not path.is_file():
        raise ValueError(f'Missing Claude compaction reserve: {path}')
    data = json.loads(path.read_text())
    reserve = data.get('claudeCompactReserveTokens')
    if not isinstance(reserve, int) or isinstance(reserve, bool) or reserve <= 0:
        raise ValueError('settings/compact.json: claudeCompactReserveTokens must be a positive integer')
    return reserve


def is_positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def add_requirement(requirements, label, pattern, kind, origin):
    entry = requirements.setdefault(label, {'pattern': pattern, 'origins': {}})
    entry['origins'].setdefault(kind, set()).add(origin)


def handoff_requirements(root, requirements):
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


def uncovered_pi_models(roots, windows):
    """Describe each Pi model used by the sources whose piContextWindows key is missing."""
    requirements = {}
    for root in roots:
        handoff_requirements(root, requirements)
    matrix = review_models.load(roots)
    for provider, depths in (matrix['models'] if matrix else {}).items():
        for depth, (model, _) in depths.items():
            label = f'{provider}/{model}'
            add_requirement(requirements, label, re.compile(re.escape(label)), 'review-models', f'{provider}.{depth}')
    missing = []
    for label, entry in sorted(requirements.items()):
        if any(entry['pattern'].fullmatch(model) for model in windows):
            continue
        origins = '; '.join(f'{kind} {", ".join(sorted(items))}' for kind, items in sorted(entry['origins'].items()))
        missing.append(f'{label} ({origins})')
    return missing


def load_policy(roots):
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
    if data['codexWindowMode'] != 'model-default':
        raise ValueError(f'{path}: codexWindowMode must be "model-default"')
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
    missing = uncovered_pi_models(roots, windows)
    if missing:
        raise ValueError(f'{path}: piContextWindows misses models used in Pi: {", ".join(missing)}')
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
    reserve_roots = [root for root in roots if (root / 'settings/compact.json').is_file()]
    if len(reserve_roots) != 1:
        raise ValueError(f'Exactly one source must provide settings/compact.json, found {len(reserve_roots)}')
    return {'target': target, 'claude_window': target + load_reserve(reserve_roots[0]),
            'pi_windows': dict(windows), 'align': list(align),
            'kiro_window': kiro_window, 'kiro_tokens': kiro_tokens, 'kiro_threshold': kiro_threshold}


def render_codex(text, limit, remove=None):
    """Set the top-level Codex key (and drop a top-level key), accepting an edit only if it changes nothing else once parsed."""
    try:
        import tomllib
    except ModuleNotFoundError as error:
        raise ValueError('Deriving the Codex compaction threshold requires Python 3.11+ (tomllib)') from error
    original = tomllib.loads(text)
    if remove and remove in original:
        wanted = {key: value for key, value in original.items() if key != remove}
        for match in key_line(remove).finditer(text):
            end = match.end() + 1 if text[match.end():match.end() + 1] == '\n' else match.end()
            candidate = text[:match.start()] + text[end:]
            try:
                if tomllib.loads(candidate) == wanted:
                    text, original = candidate, wanted
                    break
            except tomllib.TOMLDecodeError:
                continue
        else:
            raise ValueError(f'Cannot safely remove top-level {remove}; delete it by hand')
    expected = {**original, CODEX_KEY: limit}
    line = f'{CODEX_KEY} = {limit}'
    candidates = [text[:m.start()] + line + (f' {m.group(2)}' if m.group(2) else '') + text[m.end():]
                  for m in CODEX_LINE.finditer(text)] if CODEX_KEY in original else [line + '\n' + text]
    for candidate in candidates:
        try:
            if tomllib.loads(candidate) == expected:
                return candidate
        except tomllib.TOMLDecodeError:
            continue
    raise ValueError(f'Cannot safely set top-level {CODEX_KEY}; set it to {limit} by hand')


def refuse_unsafe(path, home):
    if path.is_symlink() or not path.resolve().is_relative_to(home.resolve()):
        raise ValueError(f'Refusing to edit symlinked or external file: {path}')


def prepare_codex(policy, codex_home):
    """Return (path, before, after) snapshots compatible with install-instructions.apply()."""
    path = codex_home / 'config.toml'
    refuse_unsafe(path, codex_home)
    before = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777} if path.exists() else None
    after = {'text': render_codex(before['text'] if before else '', policy['target'], CODEX_WINDOW_KEY),
             'mode': before['mode'] if before else 0o600}
    return [] if before == after else [(path, before, after)]


def dump(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'


def read_json_object(path, home):
    """Return (snapshot, parsed object) of an optional JSON file, refusing links and non-objects."""
    refuse_unsafe(path, home)
    if not path.exists():
        return None, {}
    snapshot = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777}
    try:
        data = json.loads(snapshot['text'])
    except json.JSONDecodeError as error:
        raise ValueError(f'{path}: invalid JSON: {error}') from error
    if not isinstance(data, dict):
        raise ValueError(f'{path}: expected a JSON object')
    return snapshot, data


def child_object(parent, key, path, label):
    value = parent.setdefault(key, {})
    if not isinstance(value, dict):
        raise ValueError(f'{path}: {label} must be an object')
    return value


def json_change(path, before, data):
    if before is not None and json.loads(before['text']) == data:
        return []
    return [(path, before, {'text': dump(data), 'mode': before['mode'] if before else 0o600})]


def prepare_pi(policy, pi_home, required=()):
    """Return the Pi changes of the compaction policy (None when absent) and the required packages, one settings write."""
    changes = []
    path = pi_home / 'settings.json'
    if policy is None and not required:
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


def kiro_threshold_value(threshold):
    """Return the threshold as a JSON number: an integer when whole, else a float with at most two decimals."""
    return int(threshold) if threshold == threshold.to_integral_value() else float(threshold)


def prepare_kiro(policy, kiro_home):
    """Manage Kiro's global threshold and keep automatic compaction on; no-op without kiroContextWindow."""
    if policy['kiro_threshold'] is None:
        return []
    path = kiro_home / 'settings/cli.json'
    before, data = read_json_object(path, kiro_home)
    data[KIRO_THRESHOLD_KEY] = kiro_threshold_value(policy['kiro_threshold'])
    data[KIRO_DISABLE_KEY] = False
    return json_change(path, before, data)


def compose_claude(policy, claude_home, base=()):
    """Set the Claude window on top of pending changes to settings.json, so the file is written once."""
    path = claude_home / 'settings.json'
    refuse_unsafe(path, claude_home)
    base = list(base)
    index = next((i for i, change in enumerate(base) if change[0] == path), None)
    if index is None:
        before, data = read_json_object(path, claude_home)
        pending = None
    else:
        _, before, pending = base[index]
        data = json.loads(pending['text'])
        if not isinstance(data, dict):
            raise ValueError(f'{path}: expected a JSON object')
    env = child_object(data, 'env', path, 'env')
    for key in DISABLE_KEYS:
        if str(env.get(key, '')).lower() in ('1', 'true'):
            raise ValueError(f'{path}: env.{key} disables compaction, so {CLAUDE_KEY} cannot take effect; remove it')
    env[CLAUDE_KEY] = str(policy['claude_window'])
    if index is None:
        return base + json_change(path, before, data)
    if json.loads(pending['text']) != data:
        base[index] = (path, before, {'text': dump(data), 'mode': pending['mode']})
    return base


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--claude-home', type=Path, default=Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home() / '.claude')))
    parser.add_argument('--codex-home', type=Path, default=Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')))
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
    claude_home = args.claude_home.expanduser().resolve()
    codex_home = args.codex_home.expanduser().resolve()
    changes = compose_claude(policy, claude_home) + prepare_codex(policy, codex_home)
    if args.pi_home:
        changes += prepare_pi(policy, args.pi_home.expanduser().resolve())
    if args.kiro_home:
        changes += prepare_kiro(policy, args.kiro_home.expanduser().resolve())
    summary = (f'target {policy["target"]}: Codex {CODEX_KEY} {policy["target"]}, '
               f'Claude {CLAUDE_KEY} {policy["claude_window"]}, Pi reserves = window - target'
               + (f', Kiro {KIRO_THRESHOLD_KEY} {kiro_threshold_value(policy["kiro_threshold"])} '
                  f'(% of {policy["kiro_window"]}, handoff at {policy["kiro_tokens"]})'
                  if policy['kiro_threshold'] is not None else ''))
    if not changes:
        print(f'Up to date: {summary}')
        return 0
    if args.apply:
        spec = importlib.util.spec_from_file_location('global_instructions', ROOT / 'scripts/install-instructions.py')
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
