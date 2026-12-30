#!/usr/bin/env python3
"""Validate the release version, shared skills, and their local dependencies."""
import importlib.util
import json
import re
import sys
from pathlib import Path

import yaml

# The validator can run from an immutable release snapshot.
sys.dont_write_bytecode = True

root = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else Path(__file__).resolve().parent.parent
errors = []
try:
    version = json.loads((root / 'version.json').read_text())['version']
except (OSError, ValueError, KeyError, TypeError) as exc:
    errors.append(f'version.json: {exc}')
    version = ''
if not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', str(version)):
    errors.append('Version must be a stable semantic version')
if (root / 'commands').exists():
    errors.append(f'{root / "commands"}: command files are retired; workflows render to skills only')
skills = {file.parent.name for file in (root / 'skills').glob('*/SKILL.md')}
for file in (root / 'skills').glob('*/SKILL.md'):
    content = file.read_text()
    match = re.match(r'^---\n(.*?)\n---\n', content, re.S)
    if not match:
        errors.append(f'{file}: missing frontmatter')
        continue
    try:
        meta = yaml.safe_load(match.group(1))
        name = meta.get('name') if isinstance(meta, dict) else None
        description = meta.get('description') if isinstance(meta, dict) else None
        if not isinstance(name, str) or name != file.parent.name or len(name) > 64 or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name):
            errors.append(f'{file}: invalid skill name')
        if not isinstance(description, str) or not description.strip() or len(description) > 1024:
            errors.append(f'{file}: invalid description')
        if isinstance(meta, dict) and set(meta) - {'name', 'description', 'license', 'allowed-tools', 'metadata'}:
            errors.append(f'{file}: unsupported frontmatter fields')
    except yaml.YAMLError as exc:
        errors.append(f'{file}: {exc}')
    for script in re.findall(r'\$SKILL_REPO_ROOT/scripts/([\w.-]+)', content):
        if not (root / 'scripts' / script).is_file():
            errors.append(f'{file}: missing script {script}')
    for target in re.findall(r'`\$([a-z][a-z0-9-]*)(?=[ `])', content):
        if target not in skills:
            errors.append(f'{file}: missing skill {target}')
for file in (root / 'skills').glob('*/SKILL.md'):
    for reference in re.findall(r'\$SKILL_REPO_ROOT/references/([\w./-]+)', file.read_text()):
        target = root / 'references' / reference
        if not target.is_relative_to(root / 'references') or '..' in Path(reference).parts or not target.is_file():
            errors.append(f'{file}: missing or invalid reference {reference}')
if (root / 'instructions/workflows').exists():
    errors.append(f'{root / "instructions/workflows"}: workflow policies are no longer supported; merge them into the workflow sources')
engine = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('compact_limit', engine / 'scripts/sync-compact-limit.py')
if _spec is None or _spec.loader is None:
    raise ImportError('Cannot load sync-compact-limit.py')
compact = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compact)
try:
    compact.load_policy([engine] if root == engine else [engine, root])
except (OSError, ValueError) as exc:
    errors.append(str(exc))
_spec = importlib.util.spec_from_file_location('pi_packages', engine / 'scripts/pi_packages.py')
if _spec is None or _spec.loader is None:
    raise ImportError('Cannot load pi_packages.py')
pi_packages = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pi_packages)
try:
    pi_packages.load_required([engine] if root == engine else [engine, root])
    pi_packages.load_thinking_levels([engine] if root == engine else [engine, root])
    pi_packages.load_enabled_models([engine] if root == engine else [engine, root])
    pi_packages.load_retry([engine] if root == engine else [engine, root])
except (OSError, ValueError) as exc:
    errors.append(str(exc))
if errors:
    raise SystemExit('\n'.join(errors))
print('Version, skills, and local references validated')
