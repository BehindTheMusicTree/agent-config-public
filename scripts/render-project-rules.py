#!/usr/bin/env python3
"""Generate project Claude rules from scoped sources."""
import argparse
import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location('project_rules', Path(__file__).resolve().parent / 'project_rules.py')
project_rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(project_rules)


def render(root, apply):
    directory = root / '.claude' / 'rules'
    if any(path.is_symlink() for path in (root / '.agents', root / '.claude', directory)):
        raise ValueError('Project adapter directories must not be symlinks')
    scopes = project_rules.load_scopes(root)
    orphans = project_rules.orphan_adapters(root, scopes)
    if orphans:
        raise ValueError('\n'.join(
            f'{path}: Claude scoped rule has no source; remove it or add its scope' for path in orphans))
    outputs = {}
    changed = []
    for name, entry in scopes.items():
        path = project_rules.adapter_path(root, name)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f'Invalid output: {path}')
        content = project_rules.expected_rule(root, entry).encode()
        outputs[path] = content
        if not path.exists() or path.read_bytes() != content:
            changed.append(path)
    if apply:
        originals = {path: path.read_bytes() if path.exists() else None for path in changed}
        written = []
        try:
            for path in changed:
                path.parent.mkdir(parents=True, exist_ok=True)
                written.append(path)
                path.write_bytes(outputs[path])
        except OSError as exc:
            failures = []
            for path in reversed(written):
                try:
                    if originals[path] is None:
                        path.unlink(missing_ok=True)
                    elif path.read_bytes() != originals[path]:
                        path.write_bytes(originals[path])
                except OSError as error:
                    failures.append(f'{path}: {error}')
            if failures:
                raise OSError(f'{exc}; rollback failed: {"; ".join(failures)}') from exc
            raise
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        changed = render(args.project.resolve(strict=True), args.apply)
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if changed:
        print('\n'.join(str(path) for path in changed))
    return int(bool(changed) and not args.apply)


if __name__ == '__main__':
    raise SystemExit(main())
