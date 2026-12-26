#!/usr/bin/env python3
"""Install the managed Kiro CLI V3 handoff hooks into the Kiro global hooks directory.

Kiro hooks see no context size, and nothing in a Kiro session can open a new session or change the model, so the
handoff harness is reduced to two global hooks in <kiro_home>/hooks/agent-config-handoff.json, both running
scripts/kiro-handoff-hook.py: PreCompact (matcher ^auto$) cancels automatic compactions until the session hands off, and
Stop makes the agent apply the handoff skill; the user starts the new session with the command the skill prints.
sync-compact-limit.py sets the compaction threshold to handoffKiroContextTokens. Only that file is managed, and only
while every hook in it carries MARKER as its description.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import shlex
import sys
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT = 'scripts/kiro-handoff-hook.py'
NAME = 'agent-config-handoff.json'
MARKER = 'Managed by agent-config: automatic handoff. Do not edit.'
TIMEOUT = 10


def render(root: Path) -> str:
    command = shlex.quote(str((root / SCRIPT).resolve()))
    hooks = [
        {'name': 'agent-config handoff: cancel compaction', 'description': MARKER, 'trigger': 'PreCompact',
         'matcher': '^auto$', 'action': {'type': 'command', 'command': f'{command} precompact'}, 'timeout': TIMEOUT},
        {'name': 'agent-config handoff: run handoff', 'description': MARKER, 'trigger': 'Stop',
         'action': {'type': 'command', 'command': f'{command} stop'}, 'timeout': TIMEOUT},
    ]
    return json.dumps({'version': 'v1', 'hooks': hooks}, indent=2) + '\n'


def is_managed(text: str) -> bool:
    try:
        data = json.loads(text)
    except ValueError:
        return False
    hooks = data.get('hooks') if isinstance(data, dict) else None
    return (isinstance(hooks, list) and bool(hooks)
            and all(isinstance(hook, dict) and hook.get('description') == MARKER for hook in hooks))


def prepare(kiro_home: Path, root: Path = ROOT) -> list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]:
    """Return (path, before, after) snapshots compatible with install-instructions.apply()."""
    if not (root / SCRIPT).is_file():
        raise ValueError(f'Missing Kiro handoff hook: {root / SCRIPT}')
    path = kiro_home / 'hooks' / NAME
    if path.is_symlink() or not path.resolve().is_relative_to(kiro_home.resolve()):
        raise ValueError(f'Refusing to edit symlinked or external Kiro hooks file: {path}')
    text = render(root)
    before: dict[str, Any] | None = None
    if path.exists():
        before = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777}
        if not is_managed(before['text']):
            raise ValueError(f'{path}: not managed by agent-config (hook descriptions differ), move it away first')
        if before['text'] == text:
            return []
    return [(path, before, {'text': text, 'mode': before['mode'] if before else 0o644})]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kiro-home', type=Path, default=Path.home() / '.kiro')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='write the managed hooks file')
    mode.add_argument('--check', action='store_true', help='exit nonzero if the managed hooks file is missing or stale')
    args = parser.parse_args()
    changes = prepare(args.kiro_home.expanduser().resolve())
    if not changes:
        print('Up to date: Kiro handoff hooks are installed')
        return 0
    path = changes[0][0]
    if args.apply:
        spec = importlib.util.spec_from_file_location('global_instructions', ROOT / 'scripts/install-instructions.py')
        if spec is None or spec.loader is None:
            raise ImportError('Cannot load install-instructions.py')
        instructions = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(instructions)
        instructions.apply(changes)
        print(f'Updated {path}. Start a new Kiro session to load it.')
        return 0
    print(f'Out of date: {path}')
    return 1 if args.check else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
