#!/usr/bin/env python3
"""Check the portable project adapter without changing project files."""
import argparse
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

# Set before the local import below: the snapshot must not gain bytecode caches.
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location('project_rules', Path(__file__).resolve().parent / 'project_rules.py')
project_rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(project_rules)


FORBIDDEN_FILES = {'.cursorrules', '.windsurfrules', '.clinerules', 'GEMINI.md'}
FORBIDDEN_DIRS = (('.github', 'instructions'), ('.cursor', 'rules'), ('.windsurf', 'rules'))
SKIPPED = {'.git', 'node_modules'}


def project_files(root):
    """Tracked files when root is a git repository, otherwise every file outside .git and node_modules."""
    if (root / '.git').exists():
        result = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                                capture_output=True, text=True)
        if result.returncode == 0:
            return sorted(Path(name) for name in result.stdout.split('\0') if name and os.path.lexists(root / name))
    return sorted(p.relative_to(root) for p in root.rglob('*')
                  if not SKIPPED.intersection(p.relative_to(root).parts) and (p.is_file() or p.is_symlink()))


def check_nested(root):
    errors = []
    files = project_files(root)
    for relative in files:
        parent = relative.parent
        if parent == Path('.'):
            continue
        if relative.name == 'CLAUDE.md':
            claude, agents = root / relative, root / parent / 'AGENTS.md'
            if claude.is_symlink() or not claude.is_file() or claude.read_bytes().decode(errors='replace').strip() != '@AGENTS.md':
                errors.append(f'{relative}: CLAUDE.md must contain only @AGENTS.md')
            if not agents.is_file() or agents.is_symlink():
                errors.append(f'{parent / "AGENTS.md"}: AGENTS.md must be a regular file next to {relative}')
        elif relative.name == 'AGENTS.md':
            claude = root / parent / 'CLAUDE.md'
            if not claude.is_file() or claude.is_symlink():
                errors.append(f'{parent / "CLAUDE.md"}: CLAUDE.md must import {relative}')
    for relative in files:
        parts = relative.parts
        if relative.name in FORBIDDEN_FILES or relative.parts[-2:] == ('.github', 'copilot-instructions.md') or any(
                parts[i:i + len(d)] == d and len(parts) > i + len(d) for d in FORBIDDEN_DIRS for i in range(len(parts))):
            errors.append(f'{relative}: client-specific instruction files are forbidden; use AGENTS.md and .agents/')
    return errors


def check(root):
    errors = check_nested(root)
    agents = root / 'AGENTS.md'
    claude = root / 'CLAUDE.md'
    if not agents.is_file() or agents.is_symlink():
        errors.append('AGENTS.md must be a regular file')
    if not claude.is_file() or claude.is_symlink():
        errors.append('CLAUDE.md must be a regular file importing AGENTS.md')
    elif claude.read_text().strip() != '@AGENTS.md':
        errors.append('CLAUDE.md must contain only @AGENTS.md')

    try:
        project_rules.reject_symlinked_directories(root)
    except ValueError as exc:
        errors.append(str(exc))
        return errors
    scopes = root / '.agents' / 'scopes.json'
    # exists() is false for a dangling symlink, which must still be refused
    if scopes.is_symlink() or scopes.exists():
        try:
            entries = project_rules.load_scopes(root)
            routing = agents.read_text() if agents.is_file() else ''
            for name, entry in entries.items():
                if not any(entry['source'] in line and all(
                        re.search(r'(?<![\w./*?\[\]-])' + re.escape(path) + r'(?![\w./*?\[\]-])', line)
                        for path in entry['paths'])
                           for line in routing.splitlines()):
                    errors.append(f'{name}: AGENTS.md must reference source and scope paths')
                adapter = project_rules.adapter_path(root, name)
                if adapter.is_symlink():
                    errors.append(f'{name}: Claude scoped rule must be a regular file')
                elif not adapter.is_file() or adapter.read_text() != project_rules.expected_rule(root, entry):
                    errors.append(f'{name}: Claude scoped rule differs from source')
            for adapter in project_rules.orphan_adapters(root, entries):
                errors.append(f'{adapter.name}: Claude scoped rule has no source')
        except (OSError, ValueError, TypeError) as exc:
            errors.append(f'invalid scopes: {exc}')
    elif any((root / '.claude' / 'rules').glob('*.md')):
        errors.append('Claude scoped rules exist without .agents/scopes.json')

    source = root / '.agents' / 'skills'
    target = root / '.claude' / 'skills'
    if source.is_symlink() or target.is_symlink():
        errors.append('Skill roots must not be symlinks')
        return errors
    for directory in (source, target):
        if directory.exists() and not directory.is_dir():
            errors.append(f'{directory}: skill root must be a directory')
    skills = {p.name for p in source.iterdir() if p.is_dir()} if source.is_dir() else set()
    links = {p.name for p in target.iterdir()} if target.is_dir() else set()
    for name in sorted(skills | links):
        skill = source / name
        link = target / name
        if name not in skills or skill.is_symlink() or not (skill / 'SKILL.md').is_file():
            errors.append(f'{name}: missing regular skill source')
        if not link.is_symlink() or link.readlink() != Path('../../.agents/skills') / name:
            errors.append(f'{name}: expected relative Claude skill link')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    if not root.is_dir():
        parser.error('project must be a directory')
    errors = check(root)
    if errors:
        print('\n'.join(errors), file=sys.stderr)
        return 1
    print('Project agent adapters match their sources')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
