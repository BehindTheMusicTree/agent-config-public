#!/usr/bin/env python3
"""Install the managed Kiro CLI V3 handoff hooks into the Kiro global hooks directory.

Kiro hooks see no context size, and nothing in a Kiro session can open a new session or change the model, so the
handoff harness is reduced to two global hooks in <kiro_home>/hooks/agent-config-handoff.json, both running
scripts/kiro-handoff-hook.py: PreCompact (matcher ^auto$) cancels automatic compactions until the session hands off, and
Stop makes the agent apply the handoff skill; the user starts the new session with the command the skill prints.
sync-compact-limit.py sets the compaction threshold to handoffKiroContextTokens. Only that file is managed, and only
while every hook in it carries MARKER as its description.

A synchronization also removes an agent-config-*.json hooks file that the release no longer ships, only while every hook
in it has a description matching RETIRED_MARKER; any other file is left in place.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import shlex
import sys
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT = 'scripts/kiro-handoff-hook.py'
NAME = 'agent-config-handoff.json'
MARKER = 'Managed by agent-config: automatic handoff. Do not edit.'
# Every managed hooks file, current or future, keeps this name prefix and marker shape so it can be retired.
RETIRED_MARKER = re.compile(r'^Managed by agent-config: [^.\n]+\. Do not edit\.$')
TIMEOUT = 10


def render(root: Path, *, runtime_root: Path | None = None) -> str:
    command = shlex.quote(str((runtime_root if runtime_root is not None else root.absolute()) / SCRIPT))
    hooks = [
        {'name': 'agent-config handoff: cancel compaction', 'description': MARKER, 'trigger': 'PreCompact',
         'matcher': '^auto$', 'action': {'type': 'command', 'command': f'{command} precompact'}, 'timeout': TIMEOUT},
        {'name': 'agent-config handoff: run handoff', 'description': MARKER, 'trigger': 'Stop',
         'action': {'type': 'command', 'command': f'{command} stop'}, 'timeout': TIMEOUT},
    ]
    return json.dumps({'version': 'v1', 'hooks': hooks}, indent=2) + '\n'


def is_managed(text: str, marker: re.Pattern[str] | None = None) -> bool:
    try:
        data = json.loads(text)
    except ValueError:
        return False
    hooks = data.get('hooks') if isinstance(data, dict) else None
    return (isinstance(hooks, list) and bool(hooks)
            and all(isinstance(hook, dict) and _marked(hook.get('description'), marker) for hook in hooks))


def _marked(description: Any, marker: re.Pattern[str] | None) -> bool:
    if marker is None:
        return bool(description == MARKER)
    return isinstance(description, str) and bool(marker.match(description))


def _retired(kiro_home: Path) -> list[tuple[Path, dict[str, Any], None]]:
    """Return the removals of the managed hooks files that are no longer shipped."""
    changes: list[tuple[Path, dict[str, Any], None]] = []
    for path in sorted((kiro_home / 'hooks').glob('agent-config-*.json')):
        if path.name == NAME or path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
        if is_managed(text, RETIRED_MARKER):
            changes.append((path, {'text': text, 'mode': path.stat().st_mode & 0o777}, None))
    return changes


def prepare(kiro_home: Path, root: Path = ROOT, *, runtime_root: Path | None = None) -> list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]:
    """Return (path, before, after) snapshots compatible with install-instructions.apply()."""
    if not (root / SCRIPT).is_file():
        raise ValueError(f'Missing Kiro handoff hook: {root / SCRIPT}')
    path = kiro_home / 'hooks' / NAME
    if path.is_symlink() or not path.resolve().is_relative_to(kiro_home.resolve()):
        raise ValueError(f'Refusing to edit symlinked or external Kiro hooks file: {path}')
    text = render(root, runtime_root=runtime_root)
    before: dict[str, Any] | None = None
    if path.exists():
        before = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777}
        if not is_managed(before['text']):
            raise ValueError(f'{path}: not managed by agent-config (hook descriptions differ), move it away first')
    changes: list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]] = []
    if before is None or before['text'] != text:
        changes.append((path, before, {'text': text, 'mode': before['mode'] if before else 0o644}))
    return changes + _retired(kiro_home)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kiro-home', type=Path, default=Path.home() / '.kiro')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='write the managed hooks file')
    mode.add_argument('--check', action='store_true', help='exit nonzero if the managed hooks file is missing or stale')
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('global_instructions', ROOT / 'scripts/install-instructions.py')
    if spec is None or spec.loader is None:
        raise ImportError('Cannot load install-instructions.py')
    instructions = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(instructions)
    changes = prepare(args.kiro_home.expanduser().resolve(), runtime_root=instructions.installed_runtime_root(ROOT))
    if not changes:
        print('Up to date: Kiro handoff hooks are installed')
        return 0
    if args.apply:
        instructions.apply(changes)
        for path, _, after in changes:
            print(f'{"Removed" if after is None else "Updated"} {path}')
        print('Start a new Kiro session to load the changes.')
        return 0
    for path, _, _ in changes:
        print(f'Out of date: {path}')
    return 1 if args.check else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
