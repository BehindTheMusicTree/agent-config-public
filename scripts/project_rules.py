"""Scope validation and adapter rendering shared by render-project-rules.py and check-project-agents.py."""
import json
import re
from pathlib import Path

SCOPE_NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')


def load_scopes(root):
    """Return the validated `.agents/scopes.json` entries; raise ValueError on any invalid scope."""
    scope_file = root / '.agents' / 'scopes.json'
    if scope_file.is_symlink():
        raise ValueError('Scope file must be a regular file')
    entries = json.loads(scope_file.read_text())
    if not isinstance(entries, dict):
        raise ValueError('Scopes must be an object')
    for name, entry in entries.items():
        if (not SCOPE_NAME.fullmatch(name)
                or not isinstance(entry, dict) or set(entry) != {'source', 'paths'}
                or not isinstance(entry['source'], str) or not isinstance(entry['paths'], list)
                or not entry['paths'] or not all(isinstance(p, str) and p for p in entry['paths'])):
            raise ValueError(f'Invalid scope: {name}')
        relative = Path(entry['source'])
        source = root / relative
        if relative.is_absolute() or '..' in relative.parts or not source.resolve().is_relative_to(root) or not source.is_file():
            raise ValueError(f'Invalid source: {name}')
    return entries


def expected_rule(root, entry):
    """Expected content of the Claude adapter for a validated scope entry."""
    paths = ''.join(f'  - {json.dumps(p)}\n' for p in entry['paths'])
    return '---\npaths:\n' + paths + '---\n\n' + (root / entry['source']).read_text()


def adapter_path(root, name):
    return root / '.claude' / 'rules' / f'{name}.md'


def orphan_adapters(root, scopes):
    """Adapters in `.claude/rules` whose stem is not a scope."""
    return sorted(p for p in (root / '.claude' / 'rules').glob('*.md') if p.stem not in scopes)


def reject_symlinked_directories(root):
    """Raise ValueError when an adapter directory on the scoped-rule path is a symlink."""
    for directory in (root / '.agents', root / '.claude', root / '.claude' / 'rules'):
        if directory.is_symlink():
            raise ValueError(f'Project adapter directories must not be symlinks: {directory}')
