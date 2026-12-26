#!/usr/bin/env python3
"""Render shared workflow blocks into Pi and Kiro skills."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def retired_commands(root: Path, previous: dict[str, Any]) -> list[Path]:
    # Former Claude command files are removed only when they are exactly the files
    # this manifest recorded; anything else under commands/ is left for a human.
    commands = root / 'commands'
    if commands.is_symlink() or (commands.exists() and not commands.is_dir()):
        raise ValueError(f'Invalid commands directory: {commands}')
    if not commands.is_dir():
        return []
    removals = []
    for path in sorted(commands.iterdir()):
        key = str(path.relative_to(root))
        if path.is_symlink() or not path.is_file() or path.suffix != '.md':
            raise ValueError(f'Unknown command entry: {path}')
        if key not in previous:
            raise ValueError(f'Unmanaged command file: {path}')
        if sha256(path) != previous[key]:
            raise ValueError(f'Modified command file: {path}')
        removals.append(path)
    return removals


def render(root: Path, apply: bool) -> list[str]:
    sources = root / 'workflows'
    if not sources.is_dir():
        raise ValueError('Missing workflows directory')
    files = sorted(sources.glob('*.json'))
    if not files:
        raise ValueError('No workflow sources')
    names = {file.stem for file in files}
    skills = {file.parent.name for file in (root / 'skills').glob('*/SKILL.md')}
    if skills - names:
        raise ValueError('Skills have no workflow source')
    manifest = root / '.workflow-generated.json'
    previous = json.loads(manifest.read_text()) if manifest.exists() else {}
    if not isinstance(previous, dict):
        raise ValueError('Invalid workflow manifest')
    removals = retired_commands(root, previous)
    errors = []
    outputs = {}
    for file in files:
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', file.stem):
            raise ValueError(f'Invalid workflow name: {file.name}')
        data = json.loads(file.read_text())
        if set(data) != {'blocks'} or not isinstance(data['blocks'], list) or not data['blocks']:
            raise ValueError(f'Invalid workflow source: {file}')
        parts = []
        for block in data['blocks']:
            if not isinstance(block, dict) or set(block) != {'shared'} or not isinstance(block['shared'], str):
                raise ValueError(f'Invalid block: {file}')
            parts.append(block['shared'])
        outputs[root / 'skills' / file.stem / 'SKILL.md'] = ''.join(parts)
    for path, content in outputs.items():
        if (path.is_symlink() or (path.exists() and not path.is_file())
                or any(parent.is_symlink() for parent in path.parents if parent != root.parent)):
            raise ValueError(f'Invalid output: {path}')
        if not path.is_file() or path.read_text() != content:
            errors.append(str(path))
    for path in removals:
        errors.append(str(path))
    hashes = {str(path.relative_to(root)): hashlib.sha256(content.encode()).hexdigest()
              for path, content in outputs.items()}
    manifest_content = json.dumps(hashes, indent=2, sort_keys=True) + '\n'
    if manifest.is_symlink():
        raise ValueError(f'Invalid manifest: {manifest}')
    if not manifest.is_file() or manifest.read_text() != manifest_content:
        errors.append(str(manifest))
    if apply:
        for path in outputs:
            if str(path) in errors and path.exists():
                if previous.get(str(path.relative_to(root))) != sha256(path):
                    raise ValueError(f'Unmanaged or modified output: {path}')
        changes: dict[Path, str | None] = dict(outputs)
        changes.update({path: None for path in removals})
        changes[manifest] = manifest_content
        originals = {path: path.read_bytes() if path.exists() else None for path in changes if str(path) in errors}
        written = []
        try:
            for path in originals:
                written.append(path)
                planned = changes[path]
                if planned is None:
                    path.unlink(missing_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(planned)
        except OSError as exc:
            failures = []
            for path in reversed(written):
                try:
                    original = originals[path]
                    if original is None:
                        path.unlink(missing_ok=True)
                    elif not path.is_file() or path.read_bytes() != original:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(original)
                except OSError as rollback_error:
                    failures.append(f'{path}: {rollback_error}')
            if failures:
                raise OSError(f'{exc}; rollback failed: {"; ".join(failures)}') from exc
            raise
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        changed = render(args.root.resolve(), args.apply)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if changed:
        print('\n'.join(changed))
    if changed and not args.apply:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
